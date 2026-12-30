from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from .config import ENGINE_DIR, settings
from .db import transaction, utcnow
from .util import sha256_file


def _now_db():
    return utcnow()


def find_word() -> Path | None:
    """Find an installed WINWORD.EXE without requiring Word on PATH."""
    for name in ("winword.exe", "winword"):
        candidate = shutil.which(name)
        if candidate:
            return Path(candidate)
    roots = {
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("ProgramW6432"),
    }
    patterns = (
        "Microsoft Office/root/Office*/WINWORD.EXE",
        "Microsoft Office/Office*/WINWORD.EXE",
    )
    for root in sorted(x for x in roots if x):
        for pattern in patterns:
            matches = sorted(Path(root).glob(pattern), reverse=True)
            if matches:
                return matches[0]
    try:
        import winreg
        for sm in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(
                    sm, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Winword.exe"
                ) as key:
                    value, _kind = winreg.QueryValueEx(key, None)
                    if value and Path(value).is_file():
                        return Path(value)
            except OSError:
                continue
    except Exception:
        pass
    return None


def _render_pdf_word(source: Path, output: Path) -> dict:
    env = dict(os.environ)
    env["BIDDOC_DOCX"] = str(source)
    env["BIDDOC_PDF"] = str(output)
    result = subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(ENGINE_DIR / "render_word.ps1"),
        ],
        capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=180,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    raw = (result.stdout or "").strip().splitlines()
    info = {}
    for line in reversed(raw):
        try:
            info = json.loads(line)
            break
        except Exception:
            continue
    if not info.get("ok"):
        raise RuntimeError("Word 渲染失败：" + str(info.get("error") or (result.stderr or raw[-1:] or "未知错误")))
    if not output.is_file() or not output.stat().st_size:
        raise RuntimeError("Word 没有产出有效 PDF")
    return {"renderer": "word", "version": str(info.get("version") or "Microsoft Word"), "reportedPages": int(info.get("pages") or 0)}


def _render_pdf_libreoffice(source: Path, output: Path) -> dict:
    candidates = [
        shutil.which("soffice.exe"), shutil.which("soffice"),
        r"C:\Program Files\LibreOffice\program\soffice.com",
        r"C:\Program Files\LibreOffice\program\soffice.exe",
    ]
    exe = next((x for x in candidates if x and Path(x).exists()), None)
    if not exe:
        raise RuntimeError("未找到 LibreOffice，无法执行 Word 文档回读渲染")
    with tempfile.TemporaryDirectory(prefix="bid-doc-lo-") as temp:
        profile = Path(temp) / "profile"
        profile.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            [
                exe, f"-env:UserInstallation=file:///{profile.as_posix().lstrip('/')}",
                "--headless", "--norestore", "--convert-to", "pdf", "--outdir", str(output.parent), str(source),
            ],
            capture_output=True, encoding="utf-8", errors="replace", timeout=180,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    produced = output.parent / (source.stem + ".pdf")
    if not produced.is_file() or not produced.stat().st_size:
        raise RuntimeError("LibreOffice 渲染失败：" + (result.stderr or result.stdout or "没有产出 PDF")[-800:])
    if produced.resolve() != output.resolve():
        shutil.move(str(produced), output)
    return {"renderer": "libreoffice", "version": "LibreOffice headless", "reportedPages": 0}


def _collect():
    return {}


def _export_sections(cur, export: dict) -> list[dict]:
    """Return the section labels that the immutable export is expected to contain."""
    leaf_filter = (
            "o.level BETWEEN 2 AND 5 AND NOT EXISTS "
        "(SELECT 1 FROM bp_outline_items c WHERE c.parent_id=o.id)"
    )
    if export["mode"] == "draft":
        # Drafts include every leaf body section, even candidate-only / missing.
        cur.execute(
            "SELECT o.code,o.title FROM bp_outline_items o "
            "WHERE o.project_id=%s AND " + leaf_filter + " ORDER BY o.order_index,o.id",
            (export["project_id"],),
        )
    else:
        # Accepted/signed exports contain only human-accepted sections.
        cur.execute(
            "SELECT o.code,o.title FROM bp_outline_items o "
            "WHERE o.project_id=%s AND " + leaf_filter
            + " AND o.accepted_content IS NOT NULL AND o.accepted_content<>'' "
            "ORDER BY o.order_index,o.id",
            (export["project_id"],),
        )
    return [{"code": row["code"], "title": row["title"]} for row in cur.fetchall()]


def render_export(export_id: int, preferred: str | None = None) -> dict:
    """Render the immutable DOCX to PDF and read back text/pages with PyMuPDF.

    Microsoft Word is the first choice on this Windows host; LibreOffice is the
    explicit second adapter when Word/COM is unavailable.  The persisted result
    names the actual engine and never claims Word fonts/layout from a
    LibreOffice render.  This produces a *candidate render for review*, not a
    printer-grade final proof.
    """
    preferred = preferred or os.environ.get("BIDDOC_RENDERER") or "word"
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT e.*,p.public_id FROM bp_exports e "
                "JOIN bp_projects p ON p.id=e.project_id WHERE e.id=%s",
                (export_id,),
            )
            export = cur.fetchone()
            if not export:
                raise LookupError("导出记录不存在")
            sections = _export_sections(cur, export)
            if not sections:
                raise LookupError("该导出没有可供回读的章节")
    project_id = export["project_id"]
    source_path = (settings.data_root / export["stored_rel"]).resolve()
    if not source_path.is_file():
        raise LookupError("导出 DOCX 不存在，无法回读")
    source_resolved = source_path.resolve()
    before_hash = sha256_file(source_path)
    if before_hash != export["sha256"]:
        raise RuntimeError("导出 DOCX 的哈希与导出台账不一致，已拒绝渲染")
    out_dir = source_path.parent / "renders"
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = out_dir / (source_path.stem + "_render.pdf")
    started = _now_db()
    result = {
        "renderer": None, "engineVersion": None, "status": "failed", "pageCount": 0,
        "textChars": 0, "exportId": export_id, "pdfSha256": None, "pdfDownload": None,
        "missingTitles": [], "error": None, "note": "渲染结果仅用于审阅；版式、分页以最终 Word/人工校对为准。",
    }
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO bp_render_runs(project_id,export_id,renderer,status,created_at) "
                "VALUES(%s,%s,'pending','running',%s)",
                (project_id, export_id, started),
            )
            run_id = cur.lastrowid
    try:
        attempts = ["word", "libreoffice"] if preferred == "word" else ["libreoffice", "word"]
        errors: list[str] = []
        info = None
        for engine in attempts:
            try:
                for old in (pdf_path,):
                    if old.exists():
                        old.unlink()
                if engine == "word":
                    info = _render_pdf_word(source_path, pdf_path)
                else:
                    info = _render_pdf_libreoffice(source_path, pdf_path)
                break
            except Exception as exc:
                errors.append(str(exc)[:500])
        if info is None:
            raise RuntimeError("；".join(errors)[:1900] or "未找到可用的文档渲染器")
        result["renderer"] = info["renderer"]
        result["engineVersion"] = info["version"]
        try:
            import pymupdf
        except Exception:
            import fitz as pymupdf
        pdf = pymupdf.open(str(pdf_path))
        try:
            pages = int(pdf.page_count)
            page_text: list[str] = []
            image_pages: list[int] = []
            image_occurrences = 0
            for page_index, page in enumerate(pdf, start=1):
                page_text.append(page.get_text())
                # LibreOffice can share one XObject resource dictionary across
                # pages: get_images() then reports the same image on pages
                # where it is not actually drawn.  Count *placed* images by
                # their page rectangles instead of by shared resources.
                images = page.get_image_info()
                if images:
                    image_pages.append(page_index)
                    image_occurrences += len(images)
            text = "\n".join(page_text)
        finally:
            pdf.close()
        compact = re.sub(r"\s+", "", text)
        missing = [
            f"{s['code']} {s['title']}"
            for s in sections
            if re.sub(r"\s+", "", s["code"]) not in compact
            or re.sub(r"\s+", "", s["title"]) not in compact
        ]
        # Readback is intentionally conservative: missing section labels are a
        # failed check, not hidden behind the PDF page count.
        if not pages or len(compact) < 100:
            raise RuntimeError("渲染回读未得到有效正文或页数")
        result.update({
            "status": "completed",
            "pageCount": pages,
            "textChars": len(text),
            "missingTitles": missing[:80],
            "pdfSha256": sha256_file(pdf_path),
            "pdfRel": (source_path.parent.relative_to(settings.data_root) / "renders" / pdf_path.name).as_posix(),
            "reportedPages": info.get("reportedPages", 0),
            "readback": {
                "pageCount": pages,
                "textChars": len(text),
                "checkedSections": len(sections),
                "missingTitles": missing[:80],
                "imagePages": len(image_pages),
                "imageOccurrences": image_occurrences,
                "imagePageNumbers": image_pages[:80],
                "docxHashUnchanged": sha256_file(source_path) == before_hash,
                "overall": "pass" if not missing else "review",
            },
        })
    except Exception as exc:
        result["error"] = str(exc)[:1900]
    finished = _now_db()
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE bp_render_runs SET renderer=%s,engine_version=%s,status=%s,page_count=%s,"
                "text_chars=%s,pdf_rel=%s,pdf_sha256=%s,readback_json=%s,error_text=%s,finished_at=%s WHERE id=%s",
                (
                    result["renderer"] or "unavailable", result["engineVersion"], result["status"],
                    result["pageCount"], result["textChars"], result.get("pdfRel"),
                    result["pdfSha256"], json.dumps(result.get("readback") or {}, ensure_ascii=False),
                    result["error"], finished, run_id,
                ),
            )
    result["id"] = run_id
    result["createdAt"] = started.isoformat(timespec="seconds") + "Z"
    result["finishedAt"] = finished.isoformat(timespec="seconds") + "Z"
    result.pop("pdfRel", None)
    return result


def latest_render(export_id: int):
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM bp_render_runs WHERE export_id=%s ORDER BY id DESC LIMIT 1",
                (export_id,),
            )
            row = cur.fetchone()
    if not row:
        return None
    result = {
        "id": row["id"], "exportId": row["export_id"], "renderer": row["renderer"],
        "engineVersion": row["engine_version"], "status": row["status"],
        "pageCount": int(row["page_count"] or 0), "textChars": int(row["text_chars"] or 0),
        "pdfSha256": row["pdf_sha256"], "error": row["error_text"],
        "createdAt": row["created_at"].isoformat(timespec="seconds") + "Z",
        "finishedAt": row["finished_at"].isoformat(timespec="seconds") + "Z" if row["finished_at"] else None,
        "pdfDownload": f"/api/exports/{export_id}/render.pdf" if row["pdf_rel"] and row["status"] == "completed" else None,
        "readback": json.loads(row["readback_json"] or "{}"),
    }
    return result
