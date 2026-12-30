"""Image / whole-page evidence registry with local OCR and export metadata."""
from __future__ import annotations

import mimetypes
import hashlib
import re
import shutil
import tempfile
import uuid
from pathlib import Path

from .config import settings
from .db import event, iso, transaction, utcnow
from .ocr import ocr_image_file, ocr_png_bytes
from .util import safe_filename, sha256_file

MEDIA_KINDS = {
    "qualification": "企业资质", "credential": "资格/证照", "performance": "业绩证明",
    "invoice": "发票", "acceptance": "验收证明", "personnel": "人员证明",
    "award": "获奖/知识产权", "patent": "专利", "case": "项目案例", "diagram": "方案图示",
    "other": "其他图片",
}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
EVIDENCE_KINDS = set(MEDIA_KINDS) - {"diagram"}


def _guess_kind(name: str) -> str:
    low = Path(name).name.lower()
    if any(x in low for x in ("资质", "营业执照", "许可证", "认证证书", "证照")): return "qualification"
    if any(x in low for x in ("发票",)): return "invoice"
    if any(x in low for x in ("验收", "竣工", "收据")): return "acceptance"
    if any(x in low for x in ("业绩", "合同", "中标", "履约")): return "performance"
    if any(x in low for x in ("人员", "项目经理", "工程师", "社保证明")): return "personnel"
    if "专利" in low: return "patent"
    if any(x in low for x in ("软著", "获奖", "荣誉", "著作权")): return "award"
    if any(x in low for x in ("案例", "实景", "现场", "照片")): return "case"
    if any(x in low for x in ("架构", "流程", "拓扑", "示意", "方案图", "平面图", "图")): return "diagram"
    return "credential"


def media_json(row: dict) -> dict:
    r = dict(row)
    kind = r.get("kind") or "credential"
    owner = r.pop("project_id", None)
    r["projectId"] = owner or None
    r["isGlobal"] = not bool(owner)
    r["scope"] = "global" if not owner else "project"
    r["sha256"] = r.get("sha256")
    r["originalName"] = r.get("original_name")
    r["sizeBytes"] = int(r.get("size_bytes") or 0)
    r["width"] = int(r.get("width") or 0); r["height"] = int(r.get("height") or 0)
    r["pageNo"] = r.get("page_no")
    r["mimeType"] = r.get("mime_type")
    r["ocrText"] = r.get("ocr_text") or ""
    r["ocrChars"] = len((r.get("ocr_text") or "").strip())
    r["ocrStatus"] = r.get("ocr_status") or "skipped"
    r["ocrEngine"] = r.get("ocr_engine")
    r["ocrConfidence"] = float(r["ocr_confidence"]) if r.get("ocr_confidence") is not None else None
    r["sourceType"] = r.get("source_type") or "upload"
    r["fullPage"] = bool(r.get("full_page")); r["includeInExport"] = bool(r.get("include_in_export"))
    r["darkAllowed"] = bool(r.get("dark_allowed"))
    r["groupKey"] = r.get("group_key") or ""
    r["groupTitle"] = r.get("group_title") or ""
    r["groupOrder"] = int(r.get("group_order") or 0)
    r["createdAt"] = iso(r.get("created_at")); r["updatedAt"] = iso(r.get("updated_at"))
    r["kindLabel"] = MEDIA_KINDS.get(kind, "其他图片")
    r["isEvidence"] = kind in EVIDENCE_KINDS
    r.pop("stored_rel", None); r.pop("origin_sha", None)
    r.pop("original_name", None); r.pop("size_bytes", None); r.pop("mime_type", None)
    r.pop("ocr_text", None); r.pop("ocr_status", None); r.pop("ocr_engine", None)
    r.pop("ocr_confidence", None); r.pop("source_type", None); r.pop("full_page", None)
    r.pop("include_in_export", None); r.pop("dark_allowed", None); r.pop("created_at", None); r.pop("updated_at", None)
    r.pop("group_key", None); r.pop("group_title", None); r.pop("group_order", None)
    return r


def _docx_media_heading(text: str, style_name: str) -> bool:
    """Whether a Word paragraph is a section caption for grouped evidence.

    Many bid evidence compilations are pasted screenshots with plain (non
    Heading) captions such as ``近年完成的类似项目情况表`` or a person's name.
    A short, unpunctuated line is therefore treated as a caption while long
    body paragraphs and key/value lines are not.
    """
    text = (text or "").strip()
    if not text or len(text) > 100:
        return False
    low_style = (style_name or "").lower()
    if low_style.startswith("heading") or (style_name or "").startswith("标题"):
        return True
    if re.match(r"^第[一二三四五六七八九十百千0-9]+[章节篇部分]", text):
        return True
    if re.match(r"^[一二三四五六七八九十]+[、．.]", text) and len(text) <= 60 and not re.search(r"[，。；：]", text):
        return True
    if re.match(r"^(?:\d+\.)+\d*\s*[\u4e00-\u9fff]", text) and len(text) <= 60 and not re.search(r"[，。；：]", text):
        return True
    labels = ("项目名称", "招标编号", "采购编号", "采购人", "日期", "金额", "合同金额", "姓名", "证书编号", "发证机关")
    return len(text) <= 40 and not any(label in text for label in labels) and not re.search(r"[，。；：,.:;()（）]", text)


def _docx_ordered_images(doc):
    """Yield raster parts referenced by the main document body in body order.

    The old implementation walked package relationships, which is neither the
    reading order nor aware of captions.  Here we keep the nearest caption so
    a whole personnel/project chapter can be shown and exported as one group.
    """
    from docx.text.paragraph import Paragraph
    from docx.oxml.ns import qn

    seen = set()
    group_seq = 0
    # Evidence compilations normally use:
    #     具体业绩/人员名称 -> 合同 -> 合同图片 -> 发票 -> 发票图片
    # The short material word alone is not a usable evidence title.  Remember
    # the last real section caption and prefix material words with it, while
    # retaining separate group_order values so contract and invoice images
    # stay in their original document order.
    material_words = {
        "合同", "发票", "中标通知书", "成交通知书", "验收报告", "验收证明", "验收单",
        "用户评价", "服务评价", "履约评价", "业绩证明", "合同协议书", "合同关键页",
        "合同首页", "合同签字页", "合同签章页", "身份证", "学历证书", "学位证书",
        "职称证书", "资格证书", "人员证书", "社保缴纳证明", "营业执照", "资质证书",
        "荣誉证书", "授权委托书", "授权书", "其他证明材料", "证明材料",
    }
    current_heading = ""
    context_heading = ""
    ordered = []

    def take_rid(rid):
        nonlocal ordered
        if not rid or rid in seen:
            return
        relation = doc.part.rels.get(rid)
        if relation is None or getattr(relation, "is_external", False):
            return
        part = getattr(relation, "target_part", None)
        content_type = str(getattr(part, "content_type", "") or "")
        blob = getattr(part, "blob", None)
        if part is None or not content_type.startswith("image/") or not blob:
            return
        digest = hashlib.sha256(blob).hexdigest()
        if digest in seen:
            return
        seen.add(digest)
        ordered.append({
            "part": part, "blob": blob, "content_type": content_type,
            "digest": digest, "heading": current_heading, "group_order": group_seq,
        })

    for child in doc.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            paragraph = Paragraph(child, doc)
            text = re.sub(r"\s+", " ", paragraph.text or "").strip()
            style_name = ""
            try:
                style_name = str(paragraph.style.name or "") if paragraph.style is not None else ""
            except Exception:
                pass
            if _docx_media_heading(text, style_name):
                short = text.strip(" ·—-:：")[:300]
                if short in material_words:
                    effective_heading = f"{context_heading} · {short}" if context_heading and context_heading != short else short
                else:
                    context_heading = short
                    effective_heading = short
                if effective_heading != current_heading:
                    group_seq += 1
                current_heading = effective_heading
            for blip in child.iter(qn("a:blip")):
                take_rid(blip.get(qn("r:embed")))
        elif tag == "tbl":
            # Tables often carry one evidence image per cell.  Keep document
            # order; all cells after the latest caption belong to that chapter.
            for blip in child.iter(qn("a:blip")):
                take_rid(blip.get(qn("r:embed")))
    return ordered


def _project(project_id: int) -> dict:
    if project_id == 0:
        return {"id": 0, "public_id": "shared-library"}
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id,public_id FROM bp_projects WHERE id=%s", (project_id,))
            row = cur.fetchone()
            if not row: raise LookupError("项目不存在")
            return row


def list_media(project_id: int) -> list[dict]:
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_media WHERE project_id IN (%s,0) ORDER BY project_id=0 DESC, id DESC", (project_id,))
            return [media_json(r) for r in cur.fetchall()]


def media_stats_for_project(project_id: int) -> dict:
    """Aggregate dashboard counters without transferring OCR text to the UI.

    The media library needs every row and its full OCR text, but Delivery only
    renders counters.  Selecting the six lightweight columns avoids loading or
    serializing megabytes of OCR text on every page visit.
    """
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status, kind, include_in_export AS includeInExport, full_page AS fullPage, "
                "ocr_status AS ocrStatus, CHAR_LENGTH(TRIM(COALESCE(ocr_text,''))) AS ocrChars "
                "FROM bp_media WHERE project_id IN (%s,0)",
                (project_id,),
            )
            rows = cur.fetchall()
    return media_stats(rows)


def media_stats(rows: list[dict]) -> dict:
    active = [r for r in rows if r.get("status") == "active"]
    evidence = [r for r in active if r.get("kind") in EVIDENCE_KINDS]
    diagrams = [r for r in active if r.get("kind") not in EVIDENCE_KINDS]
    # list_media returns camelCase API rows; review/export internals use the
    # snake_case DB columns.  Accept both shapes so the dashboard and gates
    # cannot silently report zero OCR/exportable rows for the same ledger.
    exportable = [r for r in active if r.get("includeInExport", r.get("include_in_export"))]
    recognized = [
        r for r in active
        if r.get("ocrStatus", r.get("ocr_status")) == "done"
        and (
            r.get("ocrText", r.get("ocr_text"))
            or int(r.get("ocrChars") or r.get("ocr_chars") or 0) > 0
        )
    ]
    return {"total": len(rows), "active": len(active), "evidence": len(evidence), "diagrams": len(diagrams),
            "exportable": len(exportable), "ocrDone": len(recognized),
            "ocrChars": sum(int(r.get("ocrChars") or r.get("ocr_chars") or 0) for r in recognized),
            "evidenceRatio": round(len(evidence) / len(active), 3) if active else 0.0,
            "fullPages": sum(1 for r in active if r.get("fullPage"))}


def _ocr_for(path: Path) -> dict:
    try:
        data = ocr_image_file(path)
        return {"text": data["text"], "confidence": data["confidence"], "engine": data["engine"],
                "status": "done" if data["text"].strip() else "empty", "error": None}
    except Exception as exc:  # OCR model failure must be visible, never silently "passed"
        return {"text": "", "confidence": None, "engine": "RapidOCR ONNXRuntime", "status": "failed",
                "error": str(exc)[:300]}


def _insert(rows: list[dict]) -> list[int]:
    now = utcnow(); ids = []
    with transaction() as conn:
        with conn.cursor() as cur:
            for r in rows:
                cur.execute(
                    "INSERT INTO bp_media(project_id,sha256,origin_sha,group_key,group_title,group_order,original_name,stored_rel,mime_type,size_bytes,width,height,page_no,"
                    "kind,title,caption,ocr_text,ocr_status,ocr_engine,ocr_confidence,source_type,full_page,include_in_export,dark_allowed,status,created_at,updated_at) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s,%s)",
                    (r["project_id"], r["sha256"], r["origin_sha"], r.get("group_key") or "", r.get("group_title") or "", int(r.get("group_order") or 0),
                     r["original_name"], r["stored_rel"], r["mime_type"], r["size_bytes"],
                     r["width"], r["height"], r.get("page_no"), r["kind"], r["title"], r.get("caption"), r["ocr_text"], r["ocr_status"],
                     r["ocr_engine"], r.get("ocr_confidence"), r["source_type"], r["full_page"], r["include_in_export"], r["dark_allowed"], now, now),
                )
                ids.append(cur.lastrowid)
            ocr_labels = {"done": "文字识别已完成", "empty": "未识别到文字", "failed": "文字识别失败", "skipped": "未执行文字识别"}
            for r in rows:
                if r["project_id"]:
                    event(conn, r["project_id"], "media_added", f"已登记影像证据《{r['title']}》· {ocr_labels.get(r['ocr_status'], '识别状态待确认')}")
            if ids:
                placeholders = ','.join(['%s'] * len(ids))
                cur.execute(f"SELECT * FROM bp_media WHERE id IN ({placeholders})", ids)
                return [media_json(x) for x in cur.fetchall()]
    return []


def import_media(project_id: int, upload, *, title: str = "", kind: str = "auto", caption: str = "", full_page: bool | None = None, dark_allowed: bool | None = None, group_by_chapter: bool | None = None) -> dict:
    original_name = str(getattr(upload, "filename", "") or "").strip()[:500]
    if not original_name: raise ValueError("请选择要上传的图片或扫描 PDF")
    suffix = Path(original_name).suffix.lower()
    if suffix not in IMAGE_SUFFIXES | {".pdf", ".docx", ".doc"}:
        raise ValueError("影像证据仅支持 PNG、JPG/JPEG、WEBP、BMP、TIFF、扫描 PDF 或 Word 文档（.docx/.doc）")
    project = _project(project_id)
    base = Path(original_name).stem
    requested_kind = str(kind or "auto").strip()
    if requested_kind != "auto" and requested_kind not in MEDIA_KINDS: raise ValueError("未知的影像证据类型")
    chosen_kind = _guess_kind(original_name) if requested_kind == "auto" else requested_kind
    if group_by_chapter is None:
        # 业绩/人员合集通常是一张张证书或一个个人/项目一章；公司证照默认
        # 保持一页一条，需要合并时由界面明确选择。
        group_by_chapter = chosen_kind in {"performance", "personnel"}
    if dark_allowed is None:
        # Only non-evidence diagrams are conservative enough to enter a blind
        # export by default.  Credential images stay out until a human clears them.
        dark_allowed = chosen_kind == "diagram"
    caption_text = str(caption or "").strip()[:800] or None
    if project_id == 0:
        out_dir = settings.data_root / "library" / "media"
        originals = settings.data_root / "library" / "originals"
    else:
        out_dir = settings.data_root / "projects" / project["public_id"] / "media"
        originals = settings.data_root / "projects" / project["public_id"] / "originals"
    out_dir.mkdir(parents=True, exist_ok=True)
    originals.mkdir(parents=True, exist_ok=True)
    temp_root = settings.data_root / "tmp"; temp_root.mkdir(parents=True, exist_ok=True)
    tmp_suffix = suffix
    with tempfile.NamedTemporaryFile(dir=temp_root, suffix=tmp_suffix, delete=False) as fh: incoming = Path(fh.name)
    try:
        upload.save(incoming)
        origin_sha = sha256_file(incoming)
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_media WHERE project_id=%s AND origin_sha=%s ORDER BY id LIMIT 1", (project_id, origin_sha))
                existing = cur.fetchone()
        if existing:
            return {"duplicate": True, "media": media_json(existing), "created": []}
        if suffix in {".docx", ".doc"}:
            # A Word evidence collection can contain dozens/hundreds of
            # certificate screenshots.  Extract each embedded raster image as
            # its own traceable evidence record and OCR it locally.  This is a
            # draft discovery aid; the original Word file is not altered.
            from io import BytesIO
            from docx import Document
            from PIL import Image
            from .ingest import _convert_legacy_doc
            temporary_dir = None
            work_path = incoming
            try:
                if suffix == ".doc":
                    work_path, temporary_dir = _convert_legacy_doc(incoming)
                doc = Document(str(work_path))
                rows = []
                image_index = 0
                # Only images referenced by the main document body belong to
                # the evidence collection.  Do not import package thumbnails or
                # unrelated template assets such as docProps/thumbnail.jpeg.
                for item in _docx_ordered_images(doc):
                    part, blob = item["part"], item["blob"]
                    content_type = item["content_type"]
                    image_hash = item["digest"]
                    try:
                        with Image.open(BytesIO(blob)) as im:
                            width, height = im.size
                            if width < 24 or height < 24:
                                continue
                    except Exception:
                        # EMF/WMF diagrams cannot be OCR'd here; skip them
                        # explicitly instead of saving a fake empty record.
                        continue
                    image_index += 1
                    ext = mimetypes.guess_extension(content_type) or Path(str(getattr(part, "partname", ""))).suffix or ".png"
                    if ext == ".jpe":
                        ext = ".jpg"
                    target = out_dir / f"{uuid.uuid4().hex[:16]}-word-{image_index:03d}{ext}"
                    target.write_bytes(blob)
                    raw_suffix = Path(str(getattr(part, "partname", ""))).suffix or ext
                    display_name = f"{base} · 内嵌图片 {image_index}{raw_suffix}"
                    ocr = _ocr_for(target)
                    text = ocr["text"].strip()
                    group_title = ""
                    group_key = ""
                    group_order = 0
                    if group_by_chapter:
                        group_title = (item["heading"] or base)[:300]
                        group_order = int(item["group_order"] or 0)
                        group_key = f"docx:{origin_sha[:16]}:{group_order}"
                    rows.append({"project_id": project_id, "sha256": image_hash, "origin_sha": origin_sha,
                                 "group_key": group_key, "group_title": group_title, "group_order": group_order,
                                 "original_name": display_name[:500], "stored_rel": target.relative_to(settings.data_root).as_posix(),
                                 "mime_type": content_type, "size_bytes": target.stat().st_size,
                                 "width": width, "height": height, "page_no": None, "kind": chosen_kind,
                                 "title": (str(title or base).strip()[:260] + f" · 图 {image_index}")[:300],
                                 "caption": caption_text, "ocr_text": None if ocr["status"] == "failed" else text,
                                 "ocr_status": ocr["status"], "ocr_engine": ocr["engine"],
                                 "ocr_confidence": ocr["confidence"], "source_type": "word-image",
                                 "full_page": 1 if full_page else 0, "include_in_export": 1,
                                 "dark_allowed": 1 if dark_allowed else 0})
                if not rows:
                    raise ValueError("该 Word 文件中未发现可识别的位图图片（EMF/WMF 矢量图暂不解析）")
            finally:
                if temporary_dir is not None:
                    temporary_dir.cleanup()
        elif suffix == ".pdf":
            import pymupdf
            from PIL import Image
            from io import BytesIO
            pdf_group_key = f"pdf:{origin_sha[:16]}" if group_by_chapter else ""
            pdf_group_title = base[:300] if group_by_chapter else ""
            final_original = originals / f"{uuid.uuid4().hex}_{safe_filename(original_name)}"
            shutil.copyfile(incoming, final_original)
            rows, pdf = [], pymupdf.open(str(incoming))
            try:
                if pdf.page_count > 80: raise ValueError("单个 PDF 证据最多 80 页；请拆分后上传")
                for page in pdf:
                    page_no = page.number + 1
                    pix = page.get_pixmap(dpi=180, alpha=False)
                    png = pix.tobytes("png")
                    page_name = f"page-{page_no:03d}-{uuid.uuid4().hex[:10]}.png"
                    target = out_dir / page_name
                    target.write_bytes(png)
                    with Image.open(BytesIO(png)) as im: width, height = im.size
                    try:
                        ocr = ocr_png_bytes(png)
                        text = str(ocr.get("text") or "").strip()
                        ocr_status = "done" if text else "empty"
                    except Exception as exc:
                        # An OCR failure is recorded per page; it must never be
                        # silently converted into a successful empty reading.
                        ocr = {"confidence": None, "engine": "RapidOCR ONNXRuntime"}
                        text, ocr_status = "", "failed"
                    rows.append({"project_id": project_id, "sha256": sha256_file(target), "origin_sha": origin_sha, "original_name": original_name,
                                 "group_key": pdf_group_key, "group_title": pdf_group_title, "group_order": page_no,
                                 "stored_rel": target.relative_to(settings.data_root).as_posix(), "mime_type": "image/png", "size_bytes": target.stat().st_size,
                                 "width": width, "height": height, "page_no": page_no, "kind": chosen_kind,
                                 "title": f"{str(title or base).strip()[:270]} · 第{page_no}页", "caption": caption_text,
                                 "ocr_text": text if ocr_status in {"done", "empty"} else None, "ocr_status": ocr_status, "ocr_engine": ocr["engine"],
                                 "ocr_confidence": ocr["confidence"], "source_type": "pdf-page", "full_page": 1, "include_in_export": 1, "dark_allowed": 1 if dark_allowed else 0})
            finally: pdf.close()
        else:
            from PIL import Image, ImageOps
            final = out_dir / f"{uuid.uuid4().hex}_{safe_filename(original_name)}"
            shutil.copyfile(incoming, final)
            with Image.open(final) as im:
                width, height = ImageOps.exif_transpose(im).size
            ocr = _ocr_for(final)
            text = ocr["text"].strip()
            default_full = full_page if full_page is not None else False
            image_group_key = f"image:{origin_sha[:16]}" if group_by_chapter else ""
            rows = [{"project_id": project_id, "sha256": origin_sha, "origin_sha": origin_sha, "original_name": original_name,
                     "group_key": image_group_key, "group_title": base[:300] if group_by_chapter else "", "group_order": 1,
                     "stored_rel": final.relative_to(settings.data_root).as_posix(), "mime_type": mimetypes.guess_type(original_name)[0] or "application/octet-stream",
                     "size_bytes": final.stat().st_size, "width": width, "height": height, "page_no": None, "kind": chosen_kind,
                     "title": (str(title or base).strip()[:300]) or base, "caption": caption_text,
                     "ocr_text": None if ocr["status"] == "failed" else text, "ocr_status": ocr["status"], "ocr_engine": ocr["engine"],
                     "ocr_confidence": ocr["confidence"], "source_type": "upload", "full_page": 1 if default_full else 0, "include_in_export": 1, "dark_allowed": 1 if dark_allowed else 0}]
        created = _insert(rows)
        return {"duplicate": False, "media": created[0] if created else media_json(existing) if existing else None, "created": created}
    finally:
        incoming.unlink(missing_ok=True)


def update_media(media_id: int, body: dict) -> dict:
    fields, params = [], []
    scope = None
    if "scope" in body:
        scope = str(body.get("scope") or "").strip().lower()
        if scope not in {"project", "global"}:
            raise ValueError("影像范围只支持 project 或 global")
    allowed_text = {"title": ("title", 300), "caption": ("caption", 800)}
    for key, (col, size) in allowed_text.items():
        if key in body:
            val = str(body[key] or "").strip()[:size]
            if key == "title" and not val: raise ValueError("证据标题不能为空")
            fields.append(f"{col}=%s"); params.append(val or None)
    if "kind" in body:
        if body["kind"] not in MEDIA_KINDS: raise ValueError("未知的影像证据类型")
        fields.append("kind=%s"); params.append(body["kind"])
    for key, col in (("fullPage", "full_page"), ("includeInExport", "include_in_export"), ("darkAllowed", "dark_allowed")):
        if key in body: fields.append(f"{col}=%s"); params.append(1 if body[key] else 0)
    if "status" in body:
        if body["status"] not in {"active", "disabled"}: raise ValueError("证据状态只支持启用或停用")
        fields.append("status=%s"); params.append(body["status"])
    if not fields and scope is None: raise ValueError("没有可保存的字段")
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_media WHERE id=%s", (media_id,))
            row = cur.fetchone()
            if not row: raise LookupError("影像证据不存在")
            if scope == "global" and row["project_id"]:
                cur.execute(
                    "SELECT id FROM bp_media WHERE project_id=0 AND sha256=%s AND id<>%s",
                    (row["sha256"], media_id),
                )
                if cur.fetchone():
                    raise ValueError("影像库已存在相同的全局共享记录，无需重复提升")
                fields.append("project_id=0")
            elif scope == "project" and not row["project_id"]:
                raise ValueError("全局共享影像已被多个项目使用，不能退回单个项目")
            fields.append("updated_at=%s"); params.extend([utcnow(), media_id])
            cur.execute(f"UPDATE bp_media SET {','.join(fields)} WHERE id=%s", params)
            if row["project_id"]:
                message = "已设为全局共享" if scope == "global" else "已更新"
                event(conn, row["project_id"], "media_updated", f"影像证据《{row['title']}》{message}")
            cur.execute("SELECT * FROM bp_media WHERE id=%s", (media_id,))
            return media_json(cur.fetchone())


def update_media_scope_many(ids, scope: str) -> dict:
    """Atomically promote selected project media to the global evidence library."""
    if str(scope or "").strip().lower() != "global":
        raise ValueError("批量范围仅支持设为全局共享")
    from .evidence import _normalise_bulk_ids
    wanted = _normalise_bulk_ids(ids)
    with transaction() as conn:
        with conn.cursor() as cur:
            marks = ",".join(["%s"] * len(wanted))
            cur.execute(f"SELECT * FROM bp_media WHERE id IN ({marks}) FOR UPDATE", tuple(wanted))
            rows = [dict(r) for r in cur.fetchall()]
            if len(rows) != len(wanted):
                raise LookupError("所选影像证据中有记录不存在，请刷新后重试")
            chosen = {int(r["id"]) for r in rows}
            cur.execute("SELECT id,sha256 FROM bp_media WHERE project_id=0")
            taken = {str(r["sha256"]) for r in cur.fetchall() if int(r["id"]) not in chosen}
            for row in rows:
                if not int(row.get("project_id") or 0):
                    continue
                digest = str(row.get("sha256") or "")
                if digest in taken:
                    raise ValueError("影像库已存在相同的全局共享影像，无法批量提升")
                taken.add(digest)
            movable = [int(r["id"]) for r in rows if int(r.get("project_id") or 0)]
            owners = sorted({int(r["project_id"]) for r in rows if int(r.get("project_id") or 0)})
            if movable:
                cur.execute(
                    f"UPDATE bp_media SET project_id=0,updated_at=%s WHERE id IN ({','.join(['%s'] * len(movable))})",
                    (utcnow(), *movable),
                )
                for owner in owners:
                    event(conn, owner, "media_bulk_shared", f"已将 {len(movable)} 条影像证据设为全局共享")
            cur.execute(f"SELECT * FROM bp_media WHERE id IN ({marks}) ORDER BY id", tuple(wanted))
            updated = [media_json(r) for r in cur.fetchall()]
    return {"updated": len(movable), "unchanged": len(rows) - len(movable), "items": updated}


def get_media_file(media_id: int) -> tuple[Path, dict]:
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_media WHERE id=%s", (media_id,)); row = cur.fetchone()
            if not row: raise LookupError("影像证据不存在")
            return (settings.data_root / row["stored_rel"]).resolve(), row


def delete_media(media_id: int) -> dict:
    """Permanently delete one ledger row and its managed original file.

    Media files are stored per-record (not deduplicated by hash), so removing
    one row cannot break another record.  Existing exports already embed their
    own copies.  Structured evidence that stored the numeric media id will
    report a missing association on the next check instead of silently passing.
    """
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_media WHERE id=%s FOR UPDATE", (media_id,))
            row = cur.fetchone()
            if not row:
                raise LookupError("影像证据不存在")
            cur.execute("DELETE FROM bp_media WHERE id=%s", (media_id,))
            if row["project_id"]:
                event(conn, row["project_id"], "media_deleted", f"已删除影像证据《{row['title']}》")
    root = settings.data_root.resolve()
    path = (settings.data_root / row["stored_rel"]).resolve()
    removed_file = False
    if path.is_relative_to(root) and path.is_file():
        try:
            path.unlink()
            removed_file = True
        except OSError:
            # Database deletion wins; stale managed files can be cleaned later.
            removed_file = False
    return {"id": media_id, "title": row["title"], "fileRemoved": removed_file}


def delete_media_many(project_id: int, ids: list) -> dict:
    """Delete a selected group of project/global media rows and their files.

    The UI derives a whole-original group from metadata (chapter, Word source
    or original file).  Passing the concrete row ids keeps that grouping logic
    in one place while this function verifies ownership and removes the rows
    atomically.  Already exported documents keep their own embedded copies.
    """
    if not isinstance(ids, list) or not ids:
        raise ValueError("请选择至少一条影像证据")
    if len(ids) > 5000:
        raise ValueError("单次最多删除 5000 条影像证据，请缩小选择范围")
    wanted: list[int] = []
    for value in ids:
        try:
            item_id = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("所选影像证据中存在无效标识") from exc
        if item_id <= 0:
            raise ValueError("所选影像证据中存在无效标识")
        if item_id not in wanted:
            wanted.append(item_id)
    placeholders = ",".join(["%s"] * len(wanted))
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT * FROM bp_media WHERE id IN ({placeholders}) ORDER BY id FOR UPDATE",
                tuple(wanted),
            )
            rows = [dict(r) for r in cur.fetchall()]
            if len(rows) != len(wanted):
                raise LookupError("所选影像证据中有记录不存在，请刷新后重试")
            for row in rows:
                if int(row.get("project_id") or 0) not in {0, int(project_id or 0)}:
                    raise LookupError("所选影像证据中有记录不属于当前项目，已取消删除")
            cur.execute(
                f"DELETE FROM bp_media WHERE id IN ({placeholders})",
                tuple(wanted),
            )
            if project_id:
                event(
                    conn,
                    int(project_id),
                    "media_deleted_batch",
                    f"已删除整份原件影像证据 {len(rows)} 条",
                )
    root = settings.data_root.resolve()
    removed_files = 0
    for row in rows:
        stored = str(row.get("stored_rel") or "")
        if not stored:
            continue
        path = (settings.data_root / stored).resolve()
        if path.is_relative_to(root) and path.is_file():
            try:
                path.unlink()
                removed_files += 1
            except OSError:
                pass
    return {
        "deleted": len(rows),
        "ids": [int(row["id"]) for row in rows],
        "removedFiles": removed_files,
    }


def active_media(cur, project_id: int) -> list[dict]:
    cur.execute("SELECT * FROM bp_media WHERE project_id IN (%s,0) AND status='active' ORDER BY id", (project_id,))
    return [media_json(r) for r in cur.fetchall()]
