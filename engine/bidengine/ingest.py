from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
from html import escape
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

from .baseline import (
    BaselineBlocked,
    extract_facts_for_source,
    invalidate_active_baseline,
    retarget_baseline_facts,
)
from .db import event, transaction, utcnow
from .util import compact_ws, parse_clause, sha256_bytes


TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
UPLOAD_SUFFIXES = {".docx", ".doc", ".pdf", ".xlsx", ".xlsm", ".xls", *TEXT_SUFFIXES, *IMAGE_SUFFIXES}
SUPPORTED_SUFFIXES = set(UPLOAD_SUFFIXES)
VETO_RE = re.compile(
    r"废标|否决(?:其)?投标|无效投标|按无效(?:标|投标)|不予受理|不得偏离|不得负偏离|★|▲",
    re.I,
)
SCORE_RE = re.compile(r"评分|评审因素|得分|加分|分值|满分|扣分")
TECH_RE = re.compile(r"应|须|必须|不得|禁止|提供|完成|负责|保证|支持|满足|不少于|不低于|不超过|不低于")


def infer_source_kind(filename: str) -> str:
    """Classify a source from its filename.

    Change/correction announcements are procurement notices too: their names
    often insert “变更/更正/澄清/答疑/补遗/延期” between “采购” and “公告”.
    The server calls this again on upload/reparse so classification does not
    depend on the browser bundle being up to date.
    """
    name = Path(filename or "").stem
    if re.search(r"技术规范|技术规格|规范书|需求书", name):
        return "spec"
    if re.search(
        r"(?:采购|招标|磋商|谈判|询价|比选|竞价)(?:项目|文件)?(?:的)?"
        r"(?:变更|更正|澄清|答疑|补遗|修改|延期|补充|澄清修改)*(?:公告|通告)",
        name,
    ) or re.search(r"(?:变更|更正|澄清|答疑|补遗)公告", name):
        return "notice"
    if re.search(r"采购文件|招标文件|磋商文件|谈判文件|询价文件|比选文件", name):
        return "procurement"
    if re.search(r"模板|范本|格式|样式|封面", name):
        return "template"
    return "other"


def decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "big5"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _docx_heading_level(paragraph) -> int | None:
    style = paragraph.style
    name = (style.name if style is not None else "") or ""
    for prefix in ("Heading", "标题"):
        m = re.match(rf"^{prefix}\s*(\d)$", name.strip(), re.I)
        if m:
            return max(1, min(6, int(m.group(1))))
    p_pr = paragraph._p.pPr
    if p_pr is not None:
        node = p_pr.find(qn("w:outlineLvl"))
        if node is not None:
            try:
                return max(1, min(6, int(node.get(qn("w:val"))) + 1))
            except (TypeError, ValueError):
                pass
    return None


def _inferred_heading_level(parsed: tuple[str, str] | None) -> int | None:
    """Recover clause headings that rely on manual bold/numbering, not styles.

    Real specifications commonly write headings such as
    ``2.1.2.1人员管理要求`` with no space after the number and without a Word
    heading style.  Treating those short, punctuation-free numbered lines as
    requirements both adds a fake clause and makes the following substantive
    paragraphs lose their parent heading.  Heuristics reject punctuation,
    strong modal verbs and obligation-subject wording so ordinary numbered
    requirements stay requirements rather than being hidden as headings.
    """
    if not parsed:
        return None
    number, body = parsed
    if number.count(".") < 1 or len(body) > 30:
        return None
    if re.search(r"[。；;：:，,！？?!]", body):
        return None
    # "应"/"须" alone are not sentence signals: headings such as "数据应用"
    # and "应急响应" contain them.  Strong modal phrases and sentence
    # punctuation distinguish an obligation from a heading.
    if re.search(
        r"应当|应该|必须|不得|禁止|负责|保证|提供|完成|按照|根据|包括|"
        r"(?:^|[^适反响供对效])应(?!用|答|急|收|届|变|力|邀)|须(?!知|要)|需(?!求|要)",
        body,
    ):
        return None
    if re.match(
        r"^(?:供应商|投标人|应答人|中标人|成交供应商|服务商|我方|乙方|甲方|项目组|采购人)",
        body,
    ):
        return None
    return min(6, number.count(".") + 1)


def _data_uri(blob: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(blob).decode('ascii')}"


def _docx_rich_html(paragraph, doc) -> tuple[str, list[dict]]:
    """Rebuild one Word paragraph as safe rich text, including inline photos."""
    parts: list[str] = []
    media: list[dict] = []
    for run in paragraph.runs:
        text = escape(run.text or "").replace("\n", "<br>")
        if text:
            if run.bold:
                text = f"<strong>{text}</strong>"
            if run.italic:
                text = f"<em>{text}</em>"
            if run.underline:
                text = f"<u>{text}</u>"
            parts.append(text)
        for blip in run._r.findall(".//" + qn("a:blip")):
            rel_id = blip.get(qn("r:embed"))
            part = doc.part.related_parts.get(rel_id) if rel_id else None
            blob = getattr(part, "blob", None)
            if not blob:
                continue
            mime = getattr(part, "content_type", None) or "image/png"
            parts.append(f'<img src="{_data_uri(blob, mime)}" alt="原文配图">')
            media.append({"mime": mime, "bytes": len(blob)})
    if not parts and paragraph.text:
        parts.append(escape(paragraph.text).replace("\n", "<br>"))
    return ("<p>" + "".join(parts) + "</p>" if parts else ""), media


def _docx_table_html(table) -> str:
    rows = []
    for row in table.rows:
        rows.append("<tr>" + "".join(f"<td>{escape(compact_ws(cell.text))}</td>" for cell in row.cells) + "</tr>")
    return "<table>" + "".join(rows) + "</table>" if rows else ""


def _docx_blocks(path: Path):
    doc = Document(str(path))
    blocks = []
    for child in doc.element.body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            from docx.text.paragraph import Paragraph

            paragraph = Paragraph(child, doc)
            rich_html, media = _docx_rich_html(paragraph, doc)
            text = compact_ws(paragraph.text)
            if not text and not media:
                continue
            if not text:
                text = "【原文配图】"
            level = _docx_heading_level(paragraph)
            parsed = parse_clause(text)
            if level is None:
                level = _inferred_heading_level(parsed)
            blocks.append(
                {
                    "block_type": "paragraph",
                    "heading_level": level,
                    "heading_text": (parsed[1] if parsed else text[:200]) if level else None,
                    "clause_no": parsed[0] if parsed else None,
                    "content": text,
                    "rich_html": rich_html,
                    "media_json": json.dumps(media, ensure_ascii=False) if media else None,
                }
            )
        elif tag == "tbl":
            from docx.table import Table

            table = Table(child, doc)
            lines = []
            for row in table.rows:
                cells = [compact_ws(cell.text) for cell in row.cells]
                lines.append(" | ".join(cells))
            if lines:
                blocks.append(
                    {
                        "block_type": "table",
                        "heading_level": None,
                        "heading_text": None,
                        "clause_no": None,
                        "content": "\n".join(lines),
                        "rich_html": _docx_table_html(table),
                    }
                )
    return blocks


def _pdf_blocks(path: Path):
    """Extract text-layer blocks and OCR pages that have no usable text layer."""
    import pymupdf
    from .ocr import ocr_png_bytes

    blocks, ocr_pages, ocr_failures = [], [], []
    with pymupdf.open(str(path)) as doc:
        for page_no, page in enumerate(doc, 1):
            page_blocks = []
            for raw in page.get_text("blocks"):
                raw_text = str(raw[4]) if len(raw) > 4 else ""
                lines = [compact_ws(line) for line in raw_text.splitlines() if compact_ws(line)]
                text = compact_ws(raw[4]) if len(raw) > 4 else ""
                if not text and not lines:
                    continue
                parsed = parse_clause(text)
                page_blocks.append(
                    {
                        "block_type": "paragraph",
                        "heading_level": None,
                        "heading_text": parsed[1][:200] if parsed else None,
                        "clause_no": parsed[0] if parsed else None,
                        "content": text,
                        "page_no": page_no,
                        # A PDF text block is already a logical paragraph.  Keep
                        # its lines together instead of forcing hard line breaks
                        # (which also produced broken paragraphs in the reader).
                        "rich_html": "<p>" + escape(text) + "</p>",
                    }
                )
            compact_len = sum(len(compact_ws(x["content"])) for x in page_blocks)
            # Scanned pages often have a tiny watermark/footer text layer.  OCR
            # whenever the recognised text is too thin, not only when it is empty.
            if compact_len < 80:
                try:
                    pix = page.get_pixmap(dpi=180, alpha=False)
                    recognised = ocr_png_bytes(pix.tobytes("png"))
                    text = recognised.get("text", "").strip()
                    if len(compact_ws(text)) > compact_len:
                        ocr_blocks = _append_ocr_paragraphs(text)
                        if ocr_blocks:
                            for block in ocr_blocks:
                                block["page_no"] = page_no
                                block["ocr"] = True
                                block["ocr_confidence"] = recognised.get("confidence")
                            page_blocks = ocr_blocks
                            ocr_pages.append(page_no)
                except Exception as exc:  # expose OCR failure; do not fabricate text
                    ocr_failures.append({"page": page_no, "error": str(exc)[:160]})
            # Embedded photos/diagrams are exposed to the reader as rich blocks.
            # Keep large images only; tiny decorative bullets/logos are ignored.
            try:
                for image in page.get_images(full=True):
                    xref = int(image[0])
                    info = doc.extract_image(xref)
                    blob = info.get("image") or b""
                    if len(blob) < 1024 or int(info.get("width") or 0) < 60 or int(info.get("height") or 0) < 60:
                        continue
                    ext = (info.get("ext") or "png").lower()
                    mime = mimetypes.guess_type("x." + ext)[0] or "image/png"
                    page_blocks.append({
                        "block_type": "image", "heading_level": None, "heading_text": None,
                        "clause_no": None, "content": "【原文配图】", "page_no": page_no,
                        "rich_html": f'<p><img src="{_data_uri(blob, mime)}" alt="原文配图"></p>',
                        "media_json": json.dumps([{"mime": mime, "bytes": len(blob)}], ensure_ascii=False),
                    })
            except Exception:
                # Text/OCR is still useful if an exotic embedded image cannot be decoded.
                pass
            blocks.extend(page_blocks)
    return blocks, {"parser": "pymupdf" + ("+rapidocr" if ocr_pages else ""), "ocrPages": ocr_pages,
                    "ocrFailures": ocr_failures, "ocrEngine": "RapidOCR ONNXRuntime" if ocr_pages else None}


def _xlsx_blocks(path: Path):
    from openpyxl import load_workbook

    wb = load_workbook(str(path), read_only=True, data_only=True)
    blocks = []
    try:
        for sheet in wb.worksheets:
            lines = []
            table_rows = []
            for row in sheet.iter_rows(values_only=True):
                cells = [compact_ws(str(c)) if c is not None else "" for c in row]
                while cells and not cells[-1]:
                    cells.pop()
                if cells:
                    lines.append(" | ".join(cells))
                    table_rows.append(
                        "<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in cells) + "</tr>"
                    )
            if lines:
                blocks.append(
                    {
                        "block_type": "table",
                        "heading_level": None,
                        "heading_text": sheet.title,
                        "clause_no": None,
                        "content": f"【工作表：{sheet.title}】\n" + "\n".join(lines),
                        "rich_html": (
                            f"<h3>{escape(sheet.title)}</h3><table><tbody>"
                            + "".join(table_rows) + "</tbody></table>"
                        ),
                    }
                )
    finally:
        wb.close()
    return blocks


def _text_blocks(path: Path):
    text = decode_text(path.read_bytes())
    blocks = []
    buffer: list[str] = []
    for raw in text.splitlines():
        line = compact_ws(raw)
        if not line:
            if buffer:
                _append_text_block(blocks, "\n".join(buffer))
                buffer = []
            continue
        buffer.append(line)
    if buffer:
        _append_text_block(blocks, "\n".join(buffer))
    return blocks


def _append_text_block(blocks: list, text: str) -> None:
    parsed = parse_clause(text)
    blocks.append(
        {
            "block_type": "paragraph",
            "heading_level": None,
            "heading_text": parsed[1][:200] if parsed else None,
            "clause_no": parsed[0] if parsed else None,
            "content": text,
            "rich_html": "<p>" + escape(text).replace("\n", "<br>") + "</p>",
        }
    )


def _looks_like_ocr_heading(line: str) -> bool:
    """Short numbered lines that should not be glued to the following prose."""
    return bool(len(line) <= 32 and re.match(
        r"^(?:第[一二三四五六七八九十百]+[章节篇部分]|[（(]?[一二三四五六七八九十]+[）)、.]|"
        r"[0-9]+(?:[.．][0-9]+){0,4}[、.．\s）)])",
        line,
    ))


def _append_ocr_paragraphs(text: str) -> list[dict]:
    """Turn OCR visual lines back into paragraphs without rewriting characters.

    OCR engines usually return one block per visual line.  That fragments every
    sentence and makes the read-only source view nearly unusable.  Join wrapped
    lines until a blank line, short numbered heading, terminal punctuation or
    a generous length limit.  English word spaces are retained only at joins
    where both sides are ASCII word characters.
    """
    blocks: list[dict] = []
    buffer: list[str] = []

    def join_parts(parts: list[str]) -> str:
        result = ""
        for part in parts:
            if result and re.search(r"[A-Za-z0-9]$", result) and re.match(r"[A-Za-z0-9]", part):
                result += " "
            result += part
        return result

    def flush() -> None:
        if buffer:
            _append_text_block(blocks, join_parts(buffer))
            buffer.clear()

    for raw in str(text or "").splitlines():
        line = compact_ws(raw)
        if not line:
            flush()
            continue
        if len(line) < 4 and not _looks_like_ocr_heading(line):
            continue
        if buffer and (_looks_like_ocr_heading(buffer[-1]) or _looks_like_ocr_heading(line)):
            flush()
        buffer.append(line)
        if len("".join(buffer)) >= 260 or re.search(r"[。！？!?；;]$", line):
            flush()
    flush()
    return blocks


def _find_soffice() -> str | None:
    """Locate a LibreOffice headless entry point for legacy DOC conversion."""
    explicit = os.environ.get("BID_DOC_SOFFICE")
    candidates = [
        explicit,
        shutil.which("soffice.com"),
        shutil.which("soffice"),
        r"C:\Program Files\LibreOffice\program\soffice.com",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.com",
        "/usr/bin/soffice",
    ]
    return next((item for item in candidates if item and Path(item).exists()), None)


def _convert_legacy_doc(path: Path) -> tuple[Path, tempfile.TemporaryDirectory]:
    """Convert a read-only-copy of a legacy .doc into .docx in an isolated temp dir.

    The original upload is never opened for writing.  LibreOffice receives a
    private user profile so a running renderer cannot lock or reuse conversion
    state.  The caller owns the returned TemporaryDirectory and must clean it up.
    """
    soffice = _find_soffice()
    if not soffice:
        raise ValueError("解析旧版 DOC 需要本机安装 LibreOffice；也可另存为 DOCX 后再上传")
    temporary = tempfile.TemporaryDirectory(prefix="bid-doc-legacy-")
    try:
        root = Path(temporary.name)
        source = root / "source.doc"
        shutil.copyfile(path, source)
        out_dir = root / "out"
        out_dir.mkdir()
        profile = root / "lo-profile"
        profile.mkdir()
        command = [
            soffice,
            f"-env:UserInstallation={profile.as_uri()}",
            "--headless",
            "--norestore",
            "--convert-to",
            "docx",
            "--outdir",
            str(out_dir),
            str(source),
        ]
        try:
            result = subprocess.run(
                command,
                cwd=str(root),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=90,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("旧版 DOC 转换超时（90 秒），请确认文件未损坏并重试") from exc
        converted = out_dir / "source.docx"
        if result.returncode != 0 or not converted.exists() or converted.stat().st_size == 0:
            detail = (result.stderr or result.stdout or b"").decode("utf-8", errors="replace").strip()
            detail = compact_ws(detail)[-240:]
            raise ValueError(f"旧版 DOC 转换失败{('：' + detail) if detail else ''}")
        return converted, temporary
    except Exception:
        temporary.cleanup()
        raise


def _convert_legacy_xls(path: Path) -> tuple[Path, tempfile.TemporaryDirectory]:
    """Convert a read-only legacy XLS copy to XLSX in an isolated temp dir."""
    soffice = _find_soffice()
    if not soffice:
        raise ValueError("解析旧版 XLS 需要本机安装 LibreOffice；也可另存为 XLSX 后再上传")
    temporary = tempfile.TemporaryDirectory(prefix="bid-doc-legacy-")
    try:
        root = Path(temporary.name)
        source = root / "source.xls"
        shutil.copyfile(path, source)
        out_dir = root / "out"
        out_dir.mkdir()
        profile = root / "lo-profile"
        profile.mkdir()
        command = [
            soffice, f"-env:UserInstallation={profile.as_uri()}",
            "--headless", "--norestore", "--convert-to", "xlsx",
            "--outdir", str(out_dir), str(source),
        ]
        try:
            result = subprocess.run(
                command, cwd=str(root), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("旧版 XLS 转换超时（90 秒），请确认文件未损坏并重试") from exc
        converted = out_dir / "source.xlsx"
        if result.returncode != 0 or not converted.exists() or converted.stat().st_size == 0:
            detail = (result.stderr or result.stdout or b"").decode("utf-8", errors="replace").strip()
            detail = compact_ws(detail)[-240:]
            raise ValueError(f"旧版 XLS 转换失败{('：' + detail) if detail else ''}")
        return converted, temporary
    except Exception:
        temporary.cleanup()
        raise


def parse_file(path: Path):
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return _docx_blocks(path), {"parser": "python-docx"}
    if suffix == ".doc":
        converted, temporary = _convert_legacy_doc(path)
        try:
            return _docx_blocks(converted), {"parser": "libreoffice-docx", "sourceFormat": "doc"}
        finally:
            temporary.cleanup()
    if suffix == ".xls":
        converted, temporary = _convert_legacy_xls(path)
        try:
            return _xlsx_blocks(converted), {"parser": "libreoffice-xlsx", "sourceFormat": "xls"}
        finally:
            temporary.cleanup()
    if suffix == ".pdf":
        return _pdf_blocks(path)
    if suffix in IMAGE_SUFFIXES:
        from .ocr import ocr_image_file
        recognised = ocr_image_file(path)
        blocks = _append_ocr_paragraphs(recognised.get("text") or "")
        if not blocks:
            raise ValueError("图片 OCR 未识别出可核对文字；请检查清晰度、倾斜角度与分辨率，或作为企业影像证据登记")
        return blocks, {"parser": "rapidocr", "ocrPages": [1], "ocrFailures": [],
                        "ocrEngine": recognised.get("engine"), "ocrConfidence": recognised.get("confidence")}
    if suffix in {".xlsx", ".xlsm"}:
        return _xlsx_blocks(path), {"parser": "openpyxl"}
    if suffix in TEXT_SUFFIXES:
        return _text_blocks(path), {"parser": "text"}
    raise ValueError(f"暂不支持解析 {suffix or '无扩展名'}；可上传 DOCX / DOC / PDF / XLSX / TXT / MD / CSV / 图片")


def classify_requirement(block: dict, source_kind: str) -> str | None:
    text = block["content"]
    if source_kind in {"template"}:
        return None
    # Procurement/announcement tables usually enumerate every package in the
    # batch.  Only target-package rows are promoted deliberately by
    # baseline.retarget_baseline_facts, never a whole multi-package table.
    if source_kind != "spec" and block.get("block_type") == "table":
        return None
    if VETO_RE.search(text):
        return "veto"
    if SCORE_RE.search(text):
        return "scoring"
    # The technical specification is the authoritative source of response
    # items.  A clause number on a procurement/notice paragraph does NOT make
    # it a technical requirement: most of those paragraphs are submission,
    # evaluation or contract procedure.  Treating all numbered procurement
    # text as technical flooded real projects with non-technical chapters.
    if source_kind == "spec":
        if block.get("heading_level"):
            return None
        if block.get("is_front_matter"):
            return None
        # A bare short line without a clause number is usually a section
        # heading (for example "服务过程资料提交") rather than an answerable
        # requirement.  Unnumbered substantive paragraphs must carry prose.
        if not block.get("clause_no") and len(text.strip()) < 12:
            return None
        return "technical" if len(text.strip()) >= 8 else None
    if re.search(r"资格|资质|投标人|供应商|应答人|营业执照|不接受|必须提交", text):
        return "qualification"
    return None


_PREAMBLE_SECTION_RE = re.compile(r"^(?:概述|总则|前言|目录|附件|附录|附表|编制说明|使用说明)")
_ANNEX_SECTION_RE = re.compile(r"^(?:附件|附录|附表)")
_HEADING_TEXT_RE = re.compile(r"^(\d+(?:\.\d+)*)[\s　.．、)）]*(.+)$")


def _heading_label(block: dict) -> tuple[str | None, str]:
    """Return a display clause number and title for a source heading."""
    text = compact_ws(block.get("content") or "")
    match = _HEADING_TEXT_RE.match(text)
    if match:
        return match.group(1), compact_ws(match.group(2))
    return None, text


_TITLE_NUMBER_RE = re.compile(
    r"^(?:(?:第[一二三四五六七八九十百]+[条章节]|[（(][一二三四五六七八九十\d]+[）)])"
    r"|[一二三四五六七八九十]+[、.．]|[●•·▪◦]\s*[（(]?\d+[）)]?|\d+(?:\.\d+)*[、.．)）]?)\s*"
)
_TITLE_LEADIN_RE = re.compile(r"^(?:根据|依据|按照|参照)[^，,；;。]{1,180}[，,；;]\s*")
_TABLE_GENERIC_HEADERS = {"序号", "条款号", "编号", "项号", "目号", "项目", "内容", "编列内容", "评审内容", "备注", "说明"}
_TABLE_PREFERRED_HEADERS = ("事项", "评审要素", "条款名称", "否决事项", "评分项", "评分要素", "考核项", "指标名称", "工作内容", "名称")
_TABLE_TITLE_HINTS = (
    (r"否决情形\s*\|\s*否决事项|目号\s*\|\s*否决情形", "否决情形及否决事项表"),
    (r"异议人|异议事项|异议内容", "异议事项及依据表单"),
    (r"财务指标|资产负债率|营业收入净额|营业利润", "财务状况及经营指标表"),
    (r"统一社会信用代码|经营范围|注册资金|单位地址及邮编", "响应供应商基本情况表"),
    (r"偏差说明.*采购文件条款|采购文件条款.*响应文件条款", "采购文件偏差表"),
    (r"响应保证金|汇款流水号|保函编号|保单号", "响应保证金及退回信息表"),
    (r"评审要素\s*\|\s*评审内容", "评审要素与评分标准表"),
    (r"价格公式|参数选择|结算原则", "报价评分参数与结算规则表"),
    (r"响应文件编制注意事项", "响应文件编制注意事项表"),
)


def _brief_title_piece(value: str, limit: int = 26) -> str:
    """Trim table-cell values into a readable title fragment without rewriting facts."""
    text = compact_ws(value or "")
    text = _TITLE_NUMBER_RE.sub("", text).strip()
    # Scores and scoring bands belong in the body, not in a short title.
    text = re.sub(r"[（(][^（）()]{0,24}(?:分|¥|元)[）)]$", "", text).strip()
    text = re.split(r"[，,；;。\n]", text, 1)[0].strip()
    if len(text) > limit:
        text = text[:limit].rstrip("、，,：:；;") + "…"
    return text


def concise_requirement_title(content: str, category: str = "", block_type: str = "paragraph") -> str:
    """Create a short, reviewable heading while leaving the full source text intact.

    This is deliberately deterministic: titles may be edited by the user and are
    never treated as evidence.  Tables use their semantic columns; paragraphs
    drop lists/citation lead-ins and keep a short opening clause.
    """
    text = compact_ws(content or "")
    if not text:
        return "未命名要求"
    if block_type == "table" or " | " in text.splitlines()[0]:
        lines = [line.strip() for line in (content or "").splitlines() if line.strip()]
        # Hints must come from the table header / first rows.  A long table may
        # legitimately mention 保证金、异议 or 财务指标 far below its caption;
        # scanning the entire body would assign that later subject as its title.
        safe_head = "\n".join(lines[:3])[:700]
        for pattern, hint in _TABLE_TITLE_HINTS:
            if re.search(pattern, safe_head):
                return hint
        header = [compact_ws(cell).strip("|｜ ") for cell in lines[0].split(" | ")] if lines else []
        rows = []
        for line in lines[1:]:
            if " | " not in line:
                continue
            cells = [compact_ws(cell) for cell in line.split(" | ")]
            if len(cells) >= 2:
                rows.append(cells)
        chosen: list[str] = []
        for wanted in _TABLE_PREFERRED_HEADERS:
            if wanted not in header:
                continue
            index = header.index(wanted)
            for cells in rows:
                if index >= len(cells):
                    continue
                value = _brief_title_piece(cells[index])
                if len(value) >= 2 and value not in chosen and not re.fullmatch(r"[\d.、，,；;／/]+", value):
                    chosen.append(value)
                if len(chosen) >= 3:
                    break
            if chosen:
                break
        prefix = chosen[0] if len(chosen) == 1 else "、".join(chosen[:3]) + ("等" if len(chosen) >= 3 else "")
        if prefix:
            return prefix if len(prefix) <= 42 else prefix[:41] + "…"
        semantic_headers = []
        for name in header:
            if (
                len(name) >= 2
                and not re.fullmatch(r"[\W_]+", name)
                and name not in _TABLE_GENERIC_HEADERS
                and name not in semantic_headers
            ):
                semantic_headers.append(name)
        if semantic_headers:
            if sum(1 for h in header if h.endswith(("：", ":"))) >= 2:
                cleaned_headers = [h.rstrip("：:") for h in semantic_headers]
                return ("表单：" + "、".join(cleaned_headers[:3]) + "等")[:58]
            return ("、".join(semantic_headers[:3]) + "等相关表格")[:58]
        return f"{'评分' if category == 'scoring' else '要求'}明细表"
    candidate = _TITLE_NUMBER_RE.sub("", text).strip()
    if candidate.startswith("此处") or "粘帖" in candidate[:8] or "粘贴" in candidate[:8]:
        return "响应文件格式填报页（需人工填写）"
    # Remove multi-clause legal citations that commonly prefix qualification items.
    after = _TITLE_LEADIN_RE.sub("", candidate, count=1).strip()
    if len(after) >= 6:
        candidate = after
    # A colon often separates a short topic from its explanation.
    if "：" in candidate:
        lead = candidate.split("：", 1)[0].strip()
        if 3 <= len(lead) <= 20:
            return lead
    first_sentence = re.split(r"[。！？!?\n]", candidate, 1)[0].strip()
    clauses = [part.strip() for part in re.split(r"[，,；;]", first_sentence) if part.strip()]
    title = clauses[0] if clauses else first_sentence
    # Very short opening clauses ("在评审过程中") are weak headings; add just
    # enough of the same opening sentence to make the item recognisable.
    for extra in clauses[1:]:
        if len(title) >= 16 or len(title) + 1 + len(extra) > 42:
            break
        title += "，" + extra
    if len(title) > 32:
        # Keep a short parenthetical qualifier out of the heading when possible.
        base = re.split(r"[（(]", title, 1)[0].strip()
        title = base if len(base) >= 8 else title[:41] + "…"
    if len(title) > 42:
        title = title[:41] + "…"
    if len(title) < 8 and len(first_sentence) > len(title):
        title = first_sentence[:32].rstrip("，,；;：: ") + "…"
    title = title.strip("：:，,；; ")
    return title[:58] or "未命名要求"


def _is_legacy_requirement_title(title: str, body: str) -> bool:
    """Recognise only titles written by the old body-prefix extractor."""
    compact_body = compact_ws(body or "")
    expected = compact_body if len(compact_body) <= 240 else compact_body[:239] + "…"
    return bool(title) and title == expected and len(expected) > 0


def refresh_legacy_requirement_titles() -> int:
    """Idempotently shorten old auto-generated titles; never touch manual titles/body."""
    changed = 0
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT r.id,r.title,r.body,r.category,b.block_type FROM bp_requirements r "
                "JOIN bp_source_blocks b ON b.id=r.source_block_id ORDER BY r.id"
            )
            for row in cur.fetchall():
                if not _is_legacy_requirement_title(row.get("title") or "", row.get("body") or ""):
                    continue
                better = concise_requirement_title(row.get("body") or "", row.get("category") or "", row.get("block_type") or "paragraph")
                if better and better != row["title"]:
                    cur.execute("UPDATE bp_requirements SET title=%s WHERE id=%s", (better[:500], row["id"]))
                    changed += 1
    return changed


def requirement_review_guide(row: dict) -> dict:
    """Plain-language review instructions for one extracted requirement.

    The guide points the reviewer to the original text and gives a concrete
    next action; it never changes the requirement status by itself.
    """
    category = str(row.get("category") or "")
    code = str(row.get("code") or "").strip()
    title = str(row.get("title") or "").strip()
    page = row.get("page_no")
    clause = str(row.get("clause_no") or "").strip()
    where = "右侧原文引文"
    if row.get("original_name"):
        where += f"（{row['original_name']}" + (f"，第 {page} 页" if page else "") + "）"
    if category == "veto":
        what = "核对这条否决 / 资格红线：适用主体、禁止情形、时限、须提交的证明和例外条件是否与本项目一致。"
        how = f"把「{title}」和{where}逐字对照，重点看“不得 / 必须 / 应”等限定词、日期、金额、名单与例外条件，确认没有被截断或张冠李戴。"
        action = "原文完整且确实适用于本次采购：将核对状态改为「已核对」并点「保存修订」。若文字有漏字或重复：按原文修正后保存。若该条不适用于本项目或为重复项：改为「排除（不进入目录）」并保存。"
    elif category == "scoring":
        what = "核对评分 / 评审要素：分值、评分档位、计算公式、适用对象和所需证明材料是否完整准确。"
        how = f"对照{where}检查分值区间正负号、扣加分条件、公式符号和包段范围；本系统只把评分办法作为约束，不把它当作承诺写入技术方案。"
        action = "确认无误后改「已核对」并保存；若抽取混入其他段或用错了评分项，按原文修正标题和正文后再保存；确非本项目内容则选择「排除」。"
    elif category == "qualification":
        what = "核对资格条件：主体资格、许可 / 证书、人员、财务、信用、业绩门槛和证明材料要求。"
        how = f"按{where}逐项确认时间范围、数量门槛、资质等级和“且 / 或”关系；再对照企业素材是否有可核验凭证，不能凭印象判定满足。"
        action = "原文无误就改「已核对」并保存；如缺证据，请先在「素材与证据」补录并核对，切勿把未核实内容当作满足；不适用或重复条目选择「排除」。"
    elif category == "commercial":
        what = "核对商务 / 报价约束：是否影响技术方案的承诺边界、期限、价格或合同条款。"
        how = f"对照{where}确认金额、期限、结算方式与责任归属；商务报价和资格证明不在本系统生成范围。"
        action = "确认原文和分类无误后改「已核对」并保存；若需要转商务处理，先保留待核对并在人工流程核对；不进入技术响应的重复项可排除。"
    elif category == "technical":
        what = "核对本条技术要求的服务对象、范围、频次、期限、交付物、验收 / 考核标准是否完整，是否被错误拆成多段。"
        how = f"对照{where}逐项检查数字、时间、地点、责任边界和“必须 / 应 / 至少”等强度词；再看标题是否概括本条真实主题。"
        action = "完整且切题：改「已核对」并保存。若标题或正文被拆散、截断、缺字：可展开并修订本条，或回到上方对应来源文件点「重新解析」重新归并来源块；重复或非要求性段落选择「排除」。"
    else:
        what = "核对本条是否属于本次技术响应范围，以及抽取的主体、对象、时间和要求是否完整。"
        how = f"对照{where}确认是否被正确分类；无法判断时保留原文并与采购人或技术负责人确认。"
        action = "确认属于响应范围且文字完整：改「已核对」并保存；不属于技术响应或重复内容：选择「排除（不进入目录）」；确需改类时按原文修订后保存。"
    return {
        "what": what,
        "how": how,
        "action": action,
        "location": where + (f"；条款 {clause}" if clause else "") + (f"；编号 {code}" if code else ""),
    }


def _section_contexts(blocks: list[dict]) -> dict[int, dict]:
    """Track the top-level chapter and deepest heading for every source block.

    Specifications commonly place several obligation paragraphs below one
    numbered heading.  Keeping the nearest heading lets outline generation
    create one answerable section per clause group and lets the writer receive
    every paragraph in that group.  This is a deterministic parser aid, not a
    claim that the heading hierarchy itself is a complete response section.
    """
    current_top: dict | None = None
    current: dict | None = None
    annex = False
    contexts: dict[int, dict] = {}
    for block in blocks:
        if block.get("heading_level"):
            number, title = _heading_label(block)
            label = {
                "id": block["id"],
                "block_id": block["id"],
                "no": number,
                "title": title or compact_ws(block.get("content") or ""),
                "level": int(block.get("heading_level") or 1),
            }
            if label["level"] == 1:
                current_top = label
                current = label
                # "附件1" and the unnumbered template titles after it are each
                # exported as heading level 1 by real .doc specifications.  A
                # boolean carrying annex state prevents the second title (for
                # example "合同名称： 合同编号") from ending annex exclusion and
                # turning a blank application form into a technical obligation.
                if _ANNEX_SECTION_RE.match(label["title"]):
                    annex = True
                elif number and int(str(number).split(".", 1)[0]) >= 1:
                    annex = False
            else:
                if current_top is None:
                    current_top = label
                current = label
        contexts[block["id"]] = {
            "top": current_top,
            "section": current or current_top,
            "annex": annex,
        }
    return contexts


def extract_requirements_for_source(conn, project_id: int, source_id: int, source_kind: str) -> int:
    with conn.cursor() as cur:
        # A correction notice often embeds the complete original announcement.
        # Requiring the same obligation twice would inflate coverage and create
        # duplicate outline rows.  Deduplicate by classification + normalized
        # full text across all active sources, not only inside this document.
        cur.execute("SELECT category,body FROM bp_requirements WHERE project_id=%s", (project_id,))
        seen = {
            (row["category"], sha256_bytes(re.sub(r"\s+", " ", row["body"] or "").strip().encode("utf-8")))
            for row in cur.fetchall()
        }
        cur.execute(
            "SELECT id,ordinal,heading_level,clause_no,content FROM bp_source_blocks "
            "WHERE source_id=%s AND project_id=%s ORDER BY ordinal",
            (source_id, project_id),
        )
        blocks = cur.fetchall()
        first_structural = next(
            (
                block["ordinal"]
                for block in blocks
                if block.get("heading_level") or block.get("clause_no")
            ),
            None,
        )
        contexts = _section_contexts(blocks) if source_kind == "spec" else {}
        created = 0
        for block in blocks:
            block["is_front_matter"] = bool(
                source_kind == "spec"
                and first_structural is not None
                and block["ordinal"] < first_structural
            )
            context = contexts.get(block["id"]) or {}
            section = context.get("section")
            top = context.get("top")
            if source_kind == "spec" and top:
                # Front matter, tables of contents and annex templates are not
                # answerable technical obligations.  A narrative "范围" chapter
                # is deliberately not skipped: many specifications put real
                # deliverables there.
                top_title = (top.get("title") or "").strip()
                if (
                    context.get("annex")
                    or _PREAMBLE_SECTION_RE.match(top_title)
                    or _ANNEX_SECTION_RE.match(top_title)
                ):
                    continue
            category = classify_requirement(block, source_kind)
            if not category:
                continue
            content = block["content"]
            clause_no = block.get("clause_no")
            title = concise_requirement_title(content, category, block.get("block_type") or "paragraph")
            code = block.get("clause_no") or f"BLK-{block['id']}"
            text_key = (
                category,
                sha256_bytes(re.sub(r"\s+", " ", content or "").strip().encode("utf-8")),
            )
            if text_key in seen:
                continue
            cur.execute(
                "INSERT IGNORE INTO bp_requirements"
                "(project_id,source_block_id,code,category,title,body,source_quote,source_page,"
                "section_block_id,section_no,section_title,mandatory,status,created_at) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'draft',%s)",
                (
                    project_id,
                    block["id"],
                    code[:80],
                    category,
                    title or "未命名要求",
                    content,
                    content,
                    None,
                    section.get("id") if section else None,
                    section.get("no") if section else None,
                    ((section.get("title") or "")[:255]) if section else None,
                    1 if category == "veto" else 0,
                    utcnow(),
                ),
            )
            inserted = int(cur.rowcount or 0)
            created += inserted
            if inserted:
                seen.add(text_key)
        return created


def _restore_missing_requirements(conn, project_id: int) -> int:
    """Repair cross-source deduplication after one source becomes unavailable.

    A duplicate obligation is stored once with the first source that supplied
    it.  If that source is deleted or reparsed into a different classification,
    an equivalent clause may still exist in another parsed source.  Re-scan
    parsed sources; ``extract_requirements_for_source`` skips every obligation
    already present, so this only restores provenance that would otherwise be
    lost and does not touch manual review status on existing rows.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id,kind FROM bp_sources WHERE project_id=%s AND status='parsed' ORDER BY id",
            (project_id,),
        )
        sources = cur.fetchall()
    restored = 0
    for source in sources:
        restored += extract_requirements_for_source(conn, project_id, source["id"], source["kind"])
    return restored


def _dedupe_project_requirements(conn, project_id: int) -> int:
    """Collapse legacy duplicate obligations after an outline has been cleared.

    Older imports did not deduplicate across overlapping notices.  Reparse or
    delete has already removed the outline that referenced those rows, so one
    active copy can be kept safely (preferring a non-dismissed row, then the
    earliest provenance row).
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id,category,body,status FROM bp_requirements WHERE project_id=%s ORDER BY id",
            (project_id,),
        )
        keep: dict[tuple[str, str], dict] = {}
        losers: list[int] = []
        for row in cur.fetchall():
            key = (
                row["category"],
                sha256_bytes(re.sub(r"\s+", " ", row["body"] or "").strip().encode("utf-8")),
            )
            previous = keep.get(key)
            if previous is None:
                keep[key] = row
                continue
            previous_score = 0 if previous["status"] == "dismissed" else 1
            row_score = 0 if row["status"] == "dismissed" else 1
            if row_score > previous_score:
                losers.append(int(previous["id"]))
                keep[key] = row
            else:
                losers.append(int(row["id"]))
        for requirement_id in losers:
            cur.execute(
                "DELETE FROM bp_requirements WHERE id=%s AND project_id=%s",
                (requirement_id, project_id),
            )
    return len(losers)


def ingest_file(project_id: int, source_id: int, stored_path: Path, source_kind: str) -> tuple[int, dict]:
    """解析文件并写入只读来源块；底册条目由同事务的规则抽取产生。"""
    blocks, meta = parse_file(stored_path)
    now = utcnow()
    with transaction() as conn:
        with conn.cursor() as cur:
            _insert_source_blocks(cur, project_id, source_id, blocks)
            created = extract_requirements_for_source(conn, project_id, source_id, source_kind)
            facts = extract_facts_for_source(conn, project_id, source_id)
            retarget_baseline_facts(conn, project_id)
            meta = {**meta, "requirements": created, "facts": facts}
            cur.execute(
                "UPDATE bp_sources SET status='parsed',parse_error=NULL,block_count=%s,extract_meta=%s WHERE id=%s",
                (len(blocks), json.dumps(meta, ensure_ascii=False), source_id),
            )
    return len(blocks), meta


def _insert_source_blocks(cur, project_id: int, source_id: int, blocks: list[dict]) -> None:
    for ordinal, block in enumerate(blocks, 1):
        content = block["content"]
        cur.execute(
            "INSERT INTO bp_source_blocks"
            "(project_id,source_id,ordinal,block_type,heading_level,heading_text,clause_no,page_no,content,content_hash,rich_html,media_json) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                project_id,
                source_id,
                ordinal,
                block.get("block_type", "paragraph"),
                block.get("heading_level"),
                block.get("heading_text"),
                block.get("clause_no"),
                block.get("page_no"),
                content,
                sha256_bytes(content.encode("utf-8")),
                block.get("rich_html"),
                block.get("media_json"),
            ),
        )


def _assert_source_mutable(cur, project_id: int) -> None:
    cur.execute(
        "SELECT COUNT(*) n FROM bp_jobs WHERE project_id=%s AND status IN ('queued','running','paused')",
        (project_id,),
    )
    if int(cur.fetchone()["n"]):
        raise BaselineBlocked("该项目仍有后台任务在运行；请先等待完成或取消任务，再修改来源文件", 409)
    cur.execute(
        "SELECT COUNT(*) n FROM bp_outline_items WHERE project_id=%s "
        "AND accepted_content IS NOT NULL AND accepted_content<>''",
        (project_id,),
    )
    if int(cur.fetchone()["n"]):
        raise BaselineBlocked("已有采纳正文；来源文件已用于写作，不能删除或重新解析", 409)


def _purge_source_derivatives(cur, project_id: int, source_id: int) -> int:
    """Remove derived blocks/requirements/facts for one source.

    Only inside a caller-owned transaction after the project/source rows are
    locked and guards have passed. Outline/candidates are project-scoped and
    handled through the baseline invalidation right before this function.
    """
    cur.execute(
        "DELETE FROM bp_outline_items WHERE project_id=%s AND requirement_id IN "
        "(SELECT id FROM bp_requirements WHERE project_id=%s AND source_block_id IN "
        "(SELECT id FROM bp_source_blocks WHERE project_id=%s AND source_id=%s))",
        (project_id, project_id, project_id, source_id),
    )
    cur.execute(
        "DELETE FROM bp_facts WHERE project_id=%s AND source_block_id IN "
        "(SELECT id FROM bp_source_blocks WHERE project_id=%s AND source_id=%s)",
        (project_id, project_id, source_id),
    )
    cur.execute(
        "DELETE FROM bp_requirements WHERE project_id=%s AND source_block_id IN "
        "(SELECT id FROM bp_source_blocks WHERE project_id=%s AND source_id=%s)",
        (project_id, project_id, source_id),
    )
    cur.execute(
        "DELETE FROM bp_source_blocks WHERE project_id=%s AND source_id=%s",
        (project_id, source_id),
    )
    return int(cur.rowcount or 0)


def reparse_source(project_id: int, source_id: int, stored_path: Path, source_kind: str) -> tuple[int, dict]:
    """Re-extract a stored source; an error never overwrites a good old parse.

    ``parse_file`` runs before the transaction. If parsing, extraction or the
    idempotent fact retarget fails, the transaction rolls back and the previous
    blocks/facts remain. On success old derived rows and the new rows are
    swapped atomically.
    """
    blocks, meta = parse_file(stored_path)
    now = utcnow()
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_projects WHERE id=%s FOR UPDATE", (project_id,))
            project = cur.fetchone()
            if not project:
                raise LookupError("项目不存在")
            cur.execute(
                "SELECT * FROM bp_sources WHERE id=%s AND project_id=%s FOR UPDATE",
                (source_id, project_id),
            )
            source = cur.fetchone()
            if not source:
                raise LookupError("来源文件不存在")
            _assert_source_mutable(cur, project_id)
            old_parsed = source["status"] == "parsed"
            if old_parsed:
                invalidate_active_baseline(conn, project_id, f"重新解析来源 {source['original_name']}")
                # Even when no baseline was active, a source replacement
                # invalidates any draft outline built from the old blocks.
                cur.execute("DELETE FROM bp_outline_items WHERE project_id=%s", (project_id,))
            _purge_source_derivatives(cur, project_id, source_id)
            _insert_source_blocks(cur, project_id, source_id, blocks)
            created = extract_requirements_for_source(conn, project_id, source_id, source_kind)
            restored = _restore_missing_requirements(conn, project_id)
            removed = _dedupe_project_requirements(conn, project_id) if old_parsed else 0
            facts = extract_facts_for_source(conn, project_id, source_id)
            retarget_baseline_facts(conn, project_id)
            meta = {
                **meta,
                "requirements": created,
                "requirementsRestored": restored,
                "requirementsDeduplicated": removed,
                "facts": facts,
            }
            cur.execute(
                "UPDATE bp_sources SET kind=%s,status='parsed',parse_error=NULL,block_count=%s,extract_meta=%s WHERE id=%s",
                (source_kind, len(blocks), json.dumps(meta, ensure_ascii=False), source_id),
            )
            cur.execute(
                "UPDATE bp_projects SET stage='sources_ready',updated_at=%s WHERE id=%s",
                (now, project_id),
            )
            event(conn, project_id, "source_reparsed", f"已重新解析 {source['original_name']}：{len(blocks)} 个只读块")
    return len(blocks), meta


def delete_source(project_id: int, source_id: int) -> dict:
    """Delete a stored source plus its derived rows inside one transaction.

    The caller unlinks ``stored_rel`` only after this transaction commits.
    Failed uploads have no blocks and therefore do not invalidate a healthy
    baseline or confirmed outline.
    """
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_projects WHERE id=%s FOR UPDATE", (project_id,))
            project = cur.fetchone()
            if not project:
                raise LookupError("项目不存在")
            cur.execute(
                "SELECT * FROM bp_sources WHERE id=%s AND project_id=%s FOR UPDATE",
                (source_id, project_id),
            )
            source = cur.fetchone()
            if not source:
                raise LookupError("来源文件不存在")
            cur.execute(
                "SELECT COUNT(*) n FROM bp_source_blocks WHERE project_id=%s AND source_id=%s",
                (project_id, source_id),
            )
            had_blocks = bool(int(cur.fetchone()["n"]))
            _assert_source_mutable(cur, project_id)
            if had_blocks:
                invalidate_active_baseline(conn, project_id, f"删除来源 {source['original_name']}")
                cur.execute("DELETE FROM bp_outline_items WHERE project_id=%s", (project_id,))
            _purge_source_derivatives(cur, project_id, source_id)
            cur.execute("DELETE FROM bp_sources WHERE id=%s AND project_id=%s", (source_id, project_id))
            restored = _restore_missing_requirements(conn, project_id)
            removed = _dedupe_project_requirements(conn, project_id) if had_blocks else 0
            if restored:
                event(conn, project_id, "requirements_restored", f"从其他剩余来源补回 {restored} 条去重条款")
            if removed:
                event(conn, project_id, "requirements_deduplicated", f"已合并 {removed} 条历史重复条款")
            cur.execute("SELECT COUNT(*) n FROM bp_sources WHERE project_id=%s", (project_id,))
            remaining = int(cur.fetchone()["n"])
            if had_blocks or not remaining:
                cur.execute(
                    "UPDATE bp_projects SET stage=%s,updated_at=%s WHERE id=%s",
                    ("sources_ready" if remaining else "created", utcnow(), project_id),
                )
            event(conn, project_id, "source_deleted", f"已删除来源 {source['original_name']} 及其派生块、条款与事实")
    return {"id": source_id, "original_name": source["original_name"], "stored_rel": source["stored_rel"]}


def mark_source_failed(source_id: int, error: str) -> None:
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE bp_sources SET status='failed',parse_error=%s WHERE id=%s",
                (error[:2000], source_id),
            )


def backfill_source_rich_blocks(source_id: int, stored_path: Path) -> int:
    """Upgrade previews of an already-ingested source without changing block ids.

    Match by ordinal and content; only fill preview columns. Clauses, evidence
    references and baseline fingerprints stay untouched.
    """
    parsed, _meta = parse_file(stored_path)
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id,content,rich_html,media_json FROM bp_source_blocks "
                "WHERE source_id=%s ORDER BY ordinal",
                (source_id,),
            )
            rows = cur.fetchall()
            if len(rows) != len(parsed):
                return 0
            updated = 0
            for row, fresh in zip(rows, parsed):
                if compact_ws(str(row.get("content") or "")) != compact_ws(str(fresh.get("content") or "")):
                    continue
                rich = fresh.get("rich_html")
                media = fresh.get("media_json")
                if (row.get("rich_html") or "") == (rich or "") and (row.get("media_json") or "") == (media or ""):
                    continue
                cur.execute(
                    "UPDATE bp_source_blocks SET rich_html=%s,media_json=%s WHERE id=%s",
                    (rich, media, row["id"]),
                )
                updated += 1
            return updated
