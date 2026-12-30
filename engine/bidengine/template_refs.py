"""Bounded reference material from the bidder's own Word templates.

Uploaded .docx templates are more than page-style containers: they also hold
chapter structure, boilerplate wording, tables and candidate charts/photos.
This module:

* reads active project/global templates read-only;
* selects only the templates whose numeric prefix belongs to the current
  outline branch (for example 模板-2-3-... -> outline 2.3.*);
* selects a bounded excerpt that best matches the current section title, so a
  600-block template is never dumped into one model call;
* exposes deterministic image markers (``templateimg:<template>:<block>:<image>``)
  that are embedded into exported Word files and previewed by the workbench.

Templates are writing references, not facts for the current procurement.
The worker prompt explicitly asks the model to adapt them and never copy old
project names, dates, personnel, amounts or certificates into the new bid.
"""
from __future__ import annotations

import base64
import re
from functools import lru_cache
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from .config import settings
from .ingest import compact_ws
from .previews import document_preview


IMAGE_MARKER_RE = re.compile(r"^!\[([^\]]*)\]\(templateimg:(\d+):(\d+):(\d+)\)$")

_GENERIC = {
    "项目", "服务", "工作", "管理", "技术", "质量", "保证", "措施", "能力",
    "情况", "要求", "描述", "相关", "进行", "本次", "实现", "总体", "建设",
    "方案", "内容", "标准", "控制", "以及", "文件", "材料", "相关", "主要",
    "一般", "其他", "有关", "有效", "提供", "使用", "实施", "过程",
}


def _numerical_prefix(name: str) -> tuple[int, ...]:
    match = re.match(r"^模板[_\-\s]*([0-9]+(?:[\-_.][0-9]+)*)", str(name or ""))
    if not match:
        return ()
    return tuple(int(part) for part in re.split(r"[\-_.]", match.group(1)) if part)


def _section_tuple(code: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", str(code or "")))


def _prefix_matches(template_prefix: tuple[int, ...], section: tuple[int, ...]) -> bool:
    if not template_prefix or not section:
        return False
    return (len(template_prefix) <= len(section) and section[:len(template_prefix)] == template_prefix)


def _title_chain(conn, project_id: int, section: dict) -> str:
    titles = [str(section.get("title") or "")]
    parent = section.get("parent_id")
    seen = set()
    while parent and parent not in seen:
        seen.add(parent)
        with conn.cursor() as cur:
            cur.execute("SELECT parent_id,title FROM bp_outline_items WHERE id=%s AND project_id=%s", (parent, project_id))
            row = cur.fetchone()
        if not row:
            break
        titles.append(str(row.get("title") or ""))
        parent = row.get("parent_id")
    return " ".join(reversed(titles))


def match_templates(conn, project_id: int, section: dict) -> list[dict]:
    """Keep the global format template first, then linked and automatic ones.

    The active ``role=format`` template is the mandatory master skeleton for
    every leaf and never consumes a match slot.  A level-2/3 directory link is
    an explicit human instruction and wins over the numeric-prefix heuristic;
    it is inherited by every leaf below the branch.  More than three explicit
    links are all honoured; automatic matches fill up to three non-format
    references in total.
    """
    from .outline_links import inherited_links

    with conn.cursor() as cur:
        cur.execute(
            "SELECT id,project_id,original_name,stored_rel,status,role FROM bp_templates "
            "WHERE project_id IN (%s,0) AND status='active' ORDER BY id",
            (project_id,),
        )
        rows = [dict(row) for row in cur.fetchall()]
    by_id = {int(row["id"]): row for row in rows}
    # A project's active role=format template is the governing DOCX skeleton.
    # It must be present for every leaf, not competing for one of the three
    # automatic-match slots.  With two same-prefix chapter templates plus a
    # scoring helper, two real sections previously lost the main format
    # template altogether.  Keep it first so the prompt's bounded slice can
    # never truncate it in favour of a lower-priority chapter template.
    format_rows = [row for row in rows if str(row.get("role") or "").lower() == "format"]
    format_ids = {int(row["id"]) for row in format_rows}
    linked_rows: list[dict] = []
    linked_ids: set[int] = set()
    # Some callers (unit-level template matching, previews of not-yet-persisted
    # sections) pass a lightweight section without an outline id.  There can be
    # no directory link for such a transient object; fall back to matching only.
    if section.get("id"):
        links = inherited_links(conn, project_id, int(section["id"]))
    else:
        links = []
    for link in links:
        if link.get("resourceKind") != "template" or not link.get("usable"):
            continue
        rid = int(link.get("resourceId") or 0)
        row = by_id.get(rid)
        if row and rid not in linked_ids and rid not in format_ids:
            linked_ids.add(rid)
            linked_rows.append({**row, "linked": True, "linkSource": "directory"})
    section_no = _section_tuple(section.get("code"))
    chain = _title_chain(conn, project_id, section)
    scored = []
    for row in rows:
        if int(row["id"]) in linked_ids or int(row["id"]) in format_ids:
            continue
        prefix = _numerical_prefix(row.get("original_name"))
        score = 0
        if _prefix_matches(prefix, section_no):
            # Prefer the most specific template (2.2.1 before 2.2).
            score = 100 + len(prefix) * 10
            if prefix == section_no:
                score += 5
        elif "技术评审索引" in str(row.get("original_name") or "") and any(
            word in chain for word in ("评审", "评分", "索引")
        ):
            # This template has a 3.x number from the bidder's old format while
            # the current outline puts the scoring index under 2.7.
            score = 80
        if score:
            scored.append((score, -int(row["id"]), row))
    scored.sort(reverse=True, key=lambda item: (item[0], item[1]))
    auto = [row for _, __, row in scored[:max(0, 3 - len(linked_rows))]]
    return [*format_rows, *linked_rows, *auto]


@lru_cache(maxsize=24)
def _template_index(path_text: str, mtime_ns: int, size: int) -> tuple:
    """Lightweight block index, with exactly the ordinals used by previews."""
    doc = Document(path_text)
    ordinal = 0
    out = []
    for child in doc.element.body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            blips = child.findall(".//" + qn("a:blip"))
            paragraph = Paragraph(child, doc)
            text = compact_ws(paragraph.text)
            if not text and not blips:
                continue
            ordinal += 1
            style = ""
            try:
                style = str(paragraph.style.name or "")
            except Exception:
                pass
            heading = bool(
                re.match(r"^(?:heading|标题)\s*\d", style, re.I)
                or (len(text) <= 90 and re.match(r"^(?:\d+(?:\.\d+){0,5}[、.．\s]|[一二三四五六七八九十]+、)", text))
            )
            out.append({
                "ordinal": ordinal, "kind": "paragraph", "text": text or "【原文配图】",
                "imageCount": len(blips), "heading": heading,
            })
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
            out.append({
                "ordinal": ordinal, "kind": "table", "text": "\n".join(lines),
                "imageCount": 0, "heading": False,
            })
    return tuple(out)


def _get_index(path: Path) -> tuple:
    stat = path.stat()
    return _template_index(str(path), int(stat.st_mtime_ns), int(stat.st_size))


def _terms(text: str) -> set[str]:
    words = re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+", str(text or ""))
    result: set[str] = set()
    for word in words:
        if len(word) < 2:
            continue
        for size in (2, 3, 4, 5, 6):
            for i in range(0, len(word) - size + 1):
                token = word[i:i + size]
                if token not in _GENERIC:
                    result.add(token)
    return result


def _score(text: str, terms: set[str]) -> int:
    if not text:
        return 0
    value = 0
    for term in terms:
        if term in text:
            # Longer, more discriminative Chinese phrases dominate.
            value += len(term) * len(term)
    return value


def _best_window(index: tuple, section: dict, chain: str, budget: int = 3600) -> list[dict]:
    terms = _terms(chain + " " + str(section.get("title") or ""))
    scores = [_score(block["text"], terms) for block in index]
    best = max(range(len(index)), key=lambda i: scores[i]) if index else -1
    if best < 0:
        return []
    if scores[best] < 6:
        # No lexical overlap: use the first substantive content block. This
        # still gives the model chapter wording/structure without a random jump.
        best = next((i for i, block in enumerate(index) if len(block["text"]) >= 24), 0)
    chosen: list[int] = []
    overrides: dict[int, dict] = {}
    # Include the nearest preceding sub-heading for context if it is close.
    for j in range(best - 1, max(-1, best - 40), -1):
        if index[j].get("heading") and not re.match(r"^目\s*录$", index[j]["text"]):
            chosen.append(j)
            break
    start = max(0, best - 1)
    used = 0
    for j in range(start, len(index)):
        if j in chosen:
            continue
        block = index[j]
        text = str(block.get("text") or "")
        if not text.strip():
            continue
        remaining = budget - used
        if remaining <= 0:
            break
        clipped = text
        if len(clipped) > remaining:
            clipped = clipped[:remaining].rstrip() + "\n……（本模板块较长，已按上下文预算节选）"
        block = dict(block)
        block["text"] = clipped
        chosen.append(j)
        overrides[j] = block
        used += len(clipped)
        if len(chosen) >= 12:
            break
    return [overrides.get(j) or dict(index[j]) for j in sorted(set(chosen))]


def reference_for_section(conn, project_id: int, section: dict) -> dict:
    """Build a prompt-ready template reference for one leaf section.

    M14: the mandatory format template is deliberately small and governs every
    chapter, so pass its whole text.  Short reference templates are also
    passed whole; very large libraries retain a larger relevance window rather
    than dropping most of the chapter guidance.  The prompt budget is bounded
    by the caller.
    """
    rows = match_templates(conn, project_id, section)
    chain = _title_chain(conn, project_id, section)
    refs = []
    chunks = []
    for row in rows:
        path = (settings.data_root / str(row.get("stored_rel") or "")).resolve()
        root = settings.data_root.resolve()
        if root not in path.parents or not path.is_file():
            continue
        try:
            index = _get_index(path)
        except Exception:
            continue
        role = str(row.get("role") or "reference").lower()
        plain_chars = sum(len(str(block.get("text") or "")) for block in index)
        if role == "format" or plain_chars <= 6500:
            selected = [dict(block) for block in index]
        else:
            selected = _best_window(index, section, chain, budget=7000)
        if not selected:
            continue
        label = str(row.get("original_name") or "")
        role_note = (
            "主格式模板（本章的章节名称、顺序、表格、通用说明与排版均以它为准）"
            if role == "format"
            else "参考模板（吸收其可复用内容与表格；改写成当前项目）"
        )
        lines = []
        for block in selected:
            kind = "表格" if block["kind"] == "table" else "正文"
            tail = ""
            if block.get("imageCount"):
                tail = f"\n（本块含模板原始配图 {block['imageCount']} 张；系统将自动嵌入成文，模型不要输出图片地址或占位符。）"
            lines.append(f"【《{label}》第{block['ordinal']}块·{kind}】\n{block['text']}{tail}")
        ref = {
            "id": int(row["id"]), "name": label,
            "role": role,
            "complete": len(selected) == len(index),
            "blocks": selected,
        }
        refs.append(ref)
        chunks.append(f"【模板用途：{role_note}；本模板共 {len(index)} 块，本次提供 {len(selected)} 块】\n" + "\n\n".join(lines))
    return {"refs": refs, "prompt": "\n\n".join(chunks)}


def template_image_from_path(path: Path, ordinal: int, image_index: int) -> tuple[bytes, str] | None:
    """Return one embedded image of a DOCX block (1-based ordinal/index)."""
    if ordinal < 1 or image_index < 1:
        return None
    preview = document_preview(path, ordinal - 1, 1)
    blocks = preview.get("blocks") or []
    if not blocks or int(blocks[0].get("ordinal") or 0) != ordinal:
        return None
    html = str(blocks[0].get("richHtml") or "")
    matches = re.findall(r'data:image/(png|jpe?g|gif|bmp|webp);base64,([A-Za-z0-9+/=\s]+)', html, re.I)
    if len(matches) < image_index:
        return None
    mime_ext, payload = matches[image_index - 1]
    mime_ext = mime_ext.lower()
    mime = "image/jpeg" if mime_ext in {"jpg", "jpeg"} else f"image/{mime_ext}"
    try:
        return base64.b64decode(re.sub(r"\s+", "", payload)), mime
    except Exception:
        return None


def append_visual_markers(content: str, reference: dict) -> str:
    """Deterministically add selected template pictures as marker lines.

    The model is never trusted to copy base64. The exporter resolves these
    markers to actual image bytes from the original template at export time.
    """
    markers = []
    seen = set()
    for ref in (reference or {}).get("refs", []):
        for block in ref.get("blocks", []):
            count = int(block.get("imageCount") or 0)
            for idx in range(1, count + 1):
                key = (ref["id"], block["ordinal"], idx)
                if key in seen:
                    continue
                seen.add(key)
                if len(markers) >= 6:
                    break
                markers.append(
                    f"![参考模板图：来自《{ref['name']}》第 {block['ordinal']} 块的原始配图，使用前请核对归属]"
                    f"(templateimg:{ref['id']}:{block['ordinal']}:{idx})"
                )
            if len(markers) >= 6:
                break
        if len(markers) >= 6:
            break
    if not markers:
        return content
    note = "\n\n**模板参考图（随参考模板内容引入，请人工核对图内主体、有效期与适用性）**\n\n"
    return str(content).rstrip() + note + "\n\n".join(markers)


def parse_image_marker(line: str) -> tuple[str, int, int, int] | None:
    match = IMAGE_MARKER_RE.match(str(line or "").strip())
    if not match:
        return None
    return match.group(1), int(match.group(2)), int(match.group(3)), int(match.group(4))
