"""Bounded, read-only rich previews for uploaded evidence and templates.

The preview is deliberately separate from the authoritative parsed corpus.  It
never writes back into the source or material records, and a page only builds
HTML for the paragraphs being returned.  Large DOCX reference files can carry
hundreds of embedded photos; eagerly base64-encoding every image would duplicate
the whole archive in RAM (and in JSON).  The DOCX path therefore walks the
document lazily and decodes image runs only for the requested page.
"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

from .ingest import (
    _convert_legacy_doc,
    _docx_heading_level,
    _docx_rich_html,
    _docx_table_html,
    _inferred_heading_level,
    compact_ws,
    parse_clause,
    parse_file,
)


def _clamp(value, default: int, low: int, high: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(low, min(high, parsed))


def _block(kind: str, text: str, rich_html: str, ordinal: int, **extra) -> dict:
    item = {
        "ordinal": ordinal,
        "blockType": kind,
        "content": text,
        "richHtml": rich_html,
    }
    item.update(extra)
    return item


def iter_docx_rich_blocks(path: Path):
    """Yield every DOCX block with its rich HTML, without a page-size cap.

    The structured-evidence intake needs record boundaries across the whole
    document.  The preview endpoint keeps using ``_docx_preview`` below, which
    encodes images only for the requested page.  This iterator is consumed
    incrementally by the background intake worker, not returned over HTTP.
    """
    from docx.text.paragraph import Paragraph
    from docx.table import Table

    doc = Document(str(path))
    ordinal = 0
    for child in doc.element.body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            blips = child.findall(".//" + qn("a:blip"))
            paragraph = Paragraph(child, doc)
            text = compact_ws(paragraph.text)
            if not text and not blips:
                continue
            rich_html, media = _docx_rich_html(paragraph, doc)
            parsed = parse_clause(text)
            level = _docx_heading_level(paragraph) if text else None
            if level is None and text:
                level = _inferred_heading_level(parsed)
            ordinal += 1
            yield _block(
                "paragraph",
                text or "【原文配图】",
                rich_html,
                ordinal,
                headingLevel=level,
                headingText=(parsed[1] if parsed else text[:200]) if level else None,
                clauseNo=parsed[0] if parsed else None,
                imageCount=len(media),
            )
        elif tag == "tbl":
            table = Table(child, doc)
            lines = []
            for row in table.rows:
                cells = [compact_ws(cell.text) for cell in row.cells]
                if any(cells):
                    lines.append(" | ".join(cells))
            if not lines:
                continue
            ordinal += 1
            yield _block(
                "table",
                "\n".join(lines),
                _docx_table_html(table),
                ordinal,
                blockKind="表格",
            )


def _docx_preview(path: Path, offset: int, limit: int) -> dict:
    from docx.text.paragraph import Paragraph
    from docx.table import Table

    doc = Document(str(path))
    total = 0
    image_count = 0
    blocks: list[dict] = []
    for child in doc.element.body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            blips = child.findall(".//" + qn("a:blip"))
            paragraph = Paragraph(child, doc)
            text = compact_ws(paragraph.text)
            if not text and not blips:
                continue
            image_count += len(blips)
            current = total
            total += 1
            if offset <= current < offset + limit:
                rich_html, media = _docx_rich_html(paragraph, doc)
                parsed = parse_clause(text)
                level = _docx_heading_level(paragraph) if text else None
                if level is None and text:
                    level = _inferred_heading_level(parsed)
                blocks.append(_block(
                    "paragraph",
                    text or "【原文配图】",
                    rich_html,
                    current + 1,
                    headingLevel=level,
                    headingText=(parsed[1] if parsed else text[:200]) if level else None,
                    clauseNo=parsed[0] if parsed else None,
                    imageCount=len(media),
                ))
        elif tag == "tbl":
            table = Table(child, doc)
            lines = []
            for row in table.rows:
                cells = [compact_ws(cell.text) for cell in row.cells]
                if any(cells):
                    lines.append(" | ".join(cells))
            if not lines:
                continue
            current = total
            total += 1
            if offset <= current < offset + limit:
                blocks.append(_block(
                    "table",
                    "\n".join(lines),
                    _docx_table_html(table),
                    current + 1,
                    blockKind="表格",
                ))
    return {
        "blocks": blocks,
        "total": total,
        "offset": offset,
        "limit": limit,
        "hasMore": offset + len(blocks) < total,
        "imageCount": image_count,
        "previewMode": "rich-paragraphs",
    }


def document_preview(path: Path, offset=0, limit=6) -> dict:
    """Return one bounded rich-text page for an uploaded document.

    DOCX (and legacy DOC converted read-only via LibreOffice) preserve inline
    photographic evidence and paragraph formatting.  Other formats reuse the
    same parser as ingestion, returning only the requested slice.
    """
    offset = _clamp(offset, 0, 0, 100_000)
    limit = _clamp(limit, 6, 1, 12)
    suffix = path.suffix.lower()
    if suffix == ".docx":
        result = _docx_preview(path, offset, limit)
        result["sourceFormat"] = "docx"
        return result
    if suffix == ".doc":
        converted, temporary = _convert_legacy_doc(path)
        try:
            result = _docx_preview(converted, offset, limit)
            result["sourceFormat"] = "doc"
            return result
        finally:
            temporary.cleanup()

    blocks, meta = parse_file(path)
    selected = []
    for index in range(offset, min(len(blocks), offset + limit)):
        raw = blocks[index]
        rich_html = str(raw.get("rich_html") or "")
        text = str(raw.get("content") or "")
        if not rich_html:
            from html import escape
            rich_html = "<p>" + escape(text).replace("\n", "<br>") + "</p>"
        selected.append(_block(
            str(raw.get("block_type") or "paragraph"), text, rich_html, index + 1,
            headingLevel=raw.get("heading_level"),
            headingText=raw.get("heading_text"),
            clauseNo=raw.get("clause_no"),
            pageNo=raw.get("page_no"),
            ocr=bool(raw.get("ocr")),
        ))
    images = 0
    for raw in blocks:
        try:
            import json
            media = json.loads(raw.get("media_json") or "[]")
            images += len(media) if isinstance(media, list) else 0
        except Exception:
            pass
    return {
        "blocks": selected,
        "total": len(blocks),
        "offset": offset,
        "limit": limit,
        "hasMore": offset + len(selected) < len(blocks),
        "imageCount": images,
        "previewMode": "rich-paragraphs",
        "sourceFormat": suffix.lstrip("."),
        "parser": meta.get("parser") if isinstance(meta, dict) else None,
    }
