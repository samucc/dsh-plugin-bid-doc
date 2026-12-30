from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
from collections import Counter
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.text.paragraph import Paragraph
from docx.table import Table
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from docx.enum.style import WD_STYLE_TYPE

from .config import settings
from .dark import sanitize_text, scrub_properties
from .db import event, transaction, utcnow
from .util import sha256_file


BODY_FONT = "仿宋_GB2312"
HEAD_FONT = "黑体"
BLUE = RGBColor(31, 78, 121)
MUTED = RGBColor(100, 116, 139)


def _set_run_font(run, name: str, size: float | None = None, bold: bool | None = None, color=None):
    run.font.name = name
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), name)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color is not None:
        run.font.color.rgb = color


def _inline(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    return text.strip()


def _has_style(doc, name: str) -> bool:
    try:
        doc.styles[name]
        return True
    except KeyError:
        return False


def _set_outline_level(paragraph, level: int) -> None:
    """Mark a paragraph as a real Word outline heading without restyling it.

    Some purchaser templates write their visible headings as ``Normal``
    paragraphs with direct font/indent formatting and contain only the
    built-in ``Heading 1`` style.  Adding ``w:outlineLvl`` preserves their
    appearance while letting Word's navigation pane and a ``TOC \\u`` field
    recognise the complete outline depth.
    """
    ppr = paragraph._p.get_or_add_pPr()
    existing = ppr.find(qn("w:outlineLvl"))
    if existing is None:
        existing = OxmlElement("w:outlineLvl")
        ppr.append(existing)
    existing.set(qn("w:val"), str(max(0, min(8, int(level) - 1))))


def _canonicalize_template_heading(paragraph, code: str, title: str) -> None:
    """Align a retained purchaser heading with the one canonical outline.

    Purchaser templates often type their own visible numbering as ``9.xxx``
    under section ``（二）xxx``.  The editable outline uses ``2.9`` and that code
    is canonical in the UI, candidate task cards and readback.  Keeping the
    old typed number would make the delivered chapter disagree with the plan.
    Replace only the leading label; leave the title and its run formatting
    untouched, so native tables, fonts and styles stay exactly as supplied.
    """
    from .outline import _template_title

    original = paragraph.text
    stripped_title = _template_title(original)
    expected_title = _template_title(title)
    if not stripped_title or (expected_title and stripped_title != expected_title):
        return
    # Match the same manual labels _template_title recognises: （一）/一、/
    # 1. / 2.1, optionally split over several runs.
    cn = "零〇一二三四五六七八九十百千万两"
    label = re.match(rf"^\s*(?:[（(]\s*[{cn}]+\s*[)）]\s*)?", original)
    prefix_len = label.end() if label else 0
    rest = original[prefix_len:]
    cn_label = re.match(rf"^(?:[{cn}]+\s*[、.．]\s*)?", rest)
    if cn_label:
        prefix_len += cn_label.end()
    # A leading year inside a sentence is not a numbering label.  Only remove
    # digits when removing them actually exposes the matched template title.
    digits = re.match(r"^\d+(?:[.．]\d+)*[\s　、.．)]*", original[prefix_len:])
    if digits and _template_title(original[prefix_len + digits.end():]) == stripped_title:
        prefix_len += digits.end()
    desired = f"{code}  " if code else ""
    if not desired:
        return
    runs = [run for run in paragraph.runs if run.text]
    if not runs:
        paragraph.add_run(desired + original[prefix_len:])
        return
    remaining = prefix_len
    for index, run in enumerate(runs):
        text = run.text
        if index == 0:
            cut = min(len(text), remaining)
            run.text = desired + text[cut:]
            remaining -= cut
        elif remaining > 0:
            cut = min(len(text), remaining)
            run.text = text[cut:]
            remaining -= cut
        else:
            break


def _ensure_outline_heading_style(doc, level: int) -> str:
    """Return a real heading style, adding it when the template omitted it.

    A format template may only define ``Heading 1``.  In that case dynamic deep
    headings must not silently fall back to ``Normal``: Word would not place
    them in the navigation pane or TOC.  The added styles are deliberately
    conservative and only used for engine-generated headings; purchaser text
    keeps its original paragraph formatting.
    """
    level = max(1, min(6, int(level)))
    name = f"Heading {level}"
    if _has_style(doc, name):
        return name
    style = doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
    if _has_style(doc, "Normal"):
        style.base_style = doc.styles["Normal"]
    style.hidden = False
    style.quick_style = True
    style.font.name = HEAD_FONT
    style.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), HEAD_FONT)
    style.font.size = Pt({1: 18, 2: 16, 3: 15, 4: 13.5, 5: 12, 6: 11}.get(level, 12))
    style.font.bold = True
    fmt = style.paragraph_format
    fmt.space_before = Pt(10 if level <= 3 else 7)
    fmt.space_after = Pt(5 if level <= 3 else 3)
    fmt.keep_with_next = True
    return name


def _para(doc, text="", *, style=None, indent=True, bold=False, size=12, color=None, align=None, preserve=False):
    chosen = style if style and _has_style(doc, style) else None
    p = doc.add_paragraph(style=chosen)
    if preserve:
        # Keep the purchaser's paragraph style, but make our own inserted
        # prose readable as a bid: Chinese body font, real point size, 1.5
        # line spacing and a two-character first-line indent.  The copied
        # template paragraphs never pass through this function.
        if text:
            run = p.add_run(_inline(text))
            _set_run_font(run, BODY_FONT, size, bold, color)
        if indent:
            p.paragraph_format.first_line_indent = Pt(size * 2)
        p.paragraph_format.line_spacing = 1.5
        p.paragraph_format.space_after = Pt(3)
        if align is not None:
            p.alignment = align
        return p
    if indent:
        p.paragraph_format.first_line_indent = Pt(size * 2)
    p.paragraph_format.line_spacing = 1.5
    p.paragraph_format.space_after = Pt(3)
    if align is not None:
        p.alignment = align
    if text:
        run = p.add_run(_inline(text))
        _set_run_font(run, BODY_FONT, size, bold, color)
    return p


def _heading(doc, text: str, level: int, page_break: bool = False, preserve: bool = False):
    level = max(1, min(6, int(level)))
    style = f"Heading {level}"
    if _has_style(doc, style):
        chosen_style = style
    elif preserve:
        chosen_style = _ensure_outline_heading_style(doc, level)
    else:
        chosen_style = None
    p = doc.add_paragraph(style=chosen_style)
    _set_outline_level(p, level)
    if page_break:
        p.paragraph_format.page_break_before = True
    if preserve:
        # Heading style from the uploaded template is the source of truth for
        # spacing; set the font on the generated run so a template's Calibri
        # default can never leak into a Chinese bid document.
        run = p.add_run(_inline(text))
        _set_run_font(
            run, HEAD_FONT,
            {1: 20, 2: 16, 3: 14, 4: 12, 5: 11, 6: 11}.get(level, 11),
            True, RGBColor(0, 0, 0),
        )
        return p
    p.paragraph_format.space_before = Pt(14 if level == 1 else 10)
    p.paragraph_format.space_after = Pt(8)
    run = p.add_run(_inline(text))
    _set_run_font(run, HEAD_FONT, {1: 20, 2: 16, 3: 14, 4: 12, 5: 11, 6: 11}.get(level, 11), True, BLUE if level <= 2 else RGBColor(0, 0, 0))
    return p


def _add_page_number(paragraph):
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run("第 ")
    _set_run_font(run, "宋体", 9, color=MUTED)
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = "1"
    r.append(t)
    fld.append(r)
    paragraph._p.append(fld)
    run = paragraph.add_run(" 页")
    _set_run_font(run, "宋体", 9, color=MUTED)


def _shade(cell, fill="EAF1F8"):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill)
    tcPr.append(shd)


def _clear_body(doc) -> None:
    """Keep section properties, headers, footers and styles from a template."""
    body = doc.element.body
    for child in list(body.iterchildren()):
        if child.tag != qn("w:sectPr"):
            body.remove(child)


def _enable_field_updates(doc) -> None:
    settings_el = doc.settings.element
    if settings_el.find(qn("w:updateFields")) is None:
        update = OxmlElement("w:updateFields")
        update.set(qn("w:val"), "true")
        settings_el.append(update)


def _add_toc(doc, levels: str = "1-6") -> None:
    """Insert a real Word TOC field. Word/LibreOffice can refresh it later."""
    paragraph = doc.add_paragraph()
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar"); begin.set(qn("w:fldCharType"), "begin")
    instruction = OxmlElement("w:instrText"); instruction.set(qn("xml:space"), "preserve")
    instruction.text = f' TOC \\o "{levels}" \\h \\z \\u '
    separate = OxmlElement("w:fldChar"); separate.set(qn("w:fldCharType"), "separate")
    end = OxmlElement("w:fldChar"); end.set(qn("w:fldCharType"), "end")
    run._r.append(begin); run._r.append(instruction); run._r.append(separate)
    placeholder = paragraph.add_run("目录将在打开文档并更新域后生成。")
    _set_run_font(placeholder, BODY_FONT, 10.5, color=MUTED)
    closing = paragraph.add_run(); closing._r.append(end)
    _enable_field_updates(doc)


def _upgrade_template_toc(doc, levels: str = "1-5") -> None:
    """Let a preserved format-template TOC include engine headings through L5.

    Purchaser templates commonly ship a cached TOC field with ``\\o "1-3"``.
    Widen it to the five levels the workbench supports and request a field
    update on open. Existing cached entries/template text stay intact until
    Word/LibreOffice refreshes the field.
    """
    changed = False
    for instruction in doc.element.body.iter(qn("w:instrText")):
        value = instruction.text or ""
        if not re.match(r"^\s*TOC\b", value, re.I):
            continue
        replacement, count = re.subn(r"\\o\s*\"[^\"]+\"", rf'\\o "{levels}"', value)
        if not count:
            replacement = value.rstrip() + f' \\o "{levels}"'
        if replacement != value:
            instruction.text = replacement
        changed = True
    if changed:
        _enable_field_updates(doc)


def _refresh_word_toc(path: Path) -> bool:
    """Refresh cached TOC entries using the locally installed Microsoft Word.

    ``python-docx`` can write a TOC field but cannot calculate its cached
    result/page numbers.  LibreOffice's headless UNO update is not a safe
    writer here: saving our generated document through it changed page layout
    and inflated a 149-page real export to 258 pages.  Word COM updates only
    the TOC and saves the same package, preserving template formatting/pages.
    When Word is unavailable the TOC field still carries updateFields=true,
    so Word/WPS can refresh it on open.
    """
    if os.name != "nt" or os.environ.get("BIDDOC_WORD_TOC_REFRESH", "1").lower() in {"0", "false", "off", "no"}:
        return False
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    script = Path(__file__).with_name("word_toc.ps1")
    if not powershell or not script.exists():
        return False
    office_roots = {
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
    }
    if not any((root / "Microsoft Office" / "root" / "Office16" / "WINWORD.EXE").exists() for root in office_roots):
        return False
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(script), "-Path", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.returncode == 0
    except Exception:
        return False


def _clear_header_footer(section) -> None:
    for part in (section.header, section.footer):
        element = part._element
        for child in list(element):
            element.remove(child)
        p = OxmlElement("w:p")
        element.append(p)


def _add_media_appendix(doc, rows: list[dict], *, preserve: bool, dark_mode: bool, redaction_names: list[str]) -> dict:
    included = placed = full_pages = 0
    root = settings.data_root.resolve()
    if not rows:
        return {"included": 0, "placed": 0, "fullPages": 0, "missing": 0}
    section = doc.sections[-1]
    max_width = max(8.0, (section.page_width - section.left_margin - section.right_margin) / 360000.0)
    body_height = max(10.0, (section.page_height - section.top_margin - section.bottom_margin) / 360000.0)
    last_group = None
    for row in rows:
        if dark_mode and not bool(row.get("dark_allowed")):
            continue
        # 新上传的 Word／PDF 合集按章节归组；先写组标题，再连续排放该章
        # 的所有影像，便于评委按“一个人员/一个业绩”连续审阅。
        group_key = str(row.get("group_key") or "")
        if group_key and group_key != last_group:
            group_title = str(row.get("group_title") or "影像证据").strip()[:260]
            if dark_mode:
                group_title, _ = sanitize_text(group_title, names=redaction_names)
            _heading(doc, group_title, 2, page_break=bool(placed), preserve=preserve)
        last_group = group_key or None
        path = (root / row["stored_rel"]).resolve()
        if root not in path.parents or not path.is_file():
            raise ValueError(f"影像证据原件缺失，无法导出：{row.get('title') or row['sha256'][:12]}")
        title = str(row.get("title") or row.get("original_name") or "影像证据")
        if dark_mode:
            title, _ = sanitize_text(title, names=redaction_names)
        title = title.strip()[:260]
        if row.get("full_page"):
            doc.add_page_break()
        elif placed:
            _para(doc, "", indent=False, preserve=False)
        try:
            from PIL import Image
            with Image.open(path) as im:
                px_w, px_h = im.size
        except Exception:
            px_w, px_h = int(row.get("width") or 0), int(row.get("height") or 0)
        if not px_w or not px_h:
            raise ValueError(f"影像尺寸不可读，无法导出：{title}")
        if row.get("full_page"):
            scale = min(max_width / px_w, (body_height - 1.8) / px_h)
        else:
            scale = min(max_width / px_w, min(body_height - 2.0, 19.0) / px_h, 1.0)
        width_cm, height_cm = px_w * scale * 2.54 / 96.0, px_h * scale * 2.54 / 96.0
        doc.add_picture(str(path), width=Cm(width_cm), height=Cm(height_cm))
        pic_paragraph = doc.paragraphs[-1]
        pic_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        caption = f"图 {placed + 1}　{title}"
        cap = _para(doc, caption, indent=False, size=9.5, color=MUTED, align=WD_ALIGN_PARAGRAPH.CENTER, preserve=preserve)
        if not dark_mode:
            source_name = str(row.get("original_name") or "")
            page = f" 第{row['page_no']}页" if row.get("page_no") else ""
            cap_text = f"（原始资料：{source_name}{page}；系统登记影像）"
            cp = _para(doc, cap_text, indent=False, size=8.5, color=MUTED, align=WD_ALIGN_PARAGRAPH.CENTER, preserve=False)
        placed += 1; included += 1; full_pages += 1 if row.get("full_page") else 0
    return {"included": included, "placed": placed, "fullPages": full_pages, "missing": 0}


def _numbered_heading_text(text: str, base_code: str | None, counters: list[int], depth: int) -> str:
    """Give deep headings a real 4/5-level number even when the model omits it.

    Word can only carry six heading levels.  A bid's chapter/section already
    occupy levels 1/2, so headings below the section title become e.g.
    ``2.1.1`` / ``2.1.1.1`` / ``2.1.1.1.1``.  Explicit numbering
    written by the model is kept verbatim; counters still advance so a later
    unnumbered sibling does not collide with it.
    """
    counters[depth - 1] += 1
    for idx in range(depth, len(counters)):
        counters[idx] = 0
    # A bare year/count such as “2026 年……” is not a heading number.
    if re.match(r"^(?:\d+(?:[.．]\d+)+(?:[.．、]|\s)|\d+[.．、]\s*[^\d\s])", text):
        return text
    base = [part for part in str(base_code or "").split(".") if part.strip()]
    if not base:
        return text
    suffix = [str(counters[idx]) for idx in range(depth)]
    return f"{'.'.join(base + suffix)} {text}"


def _set_cell_text(cell, text, *, bold=False, size=9.5, align=None):
    """Replace a cell's text without disturbing its borders/merges."""
    cell.text = str(text if text not in (None, "") else "—")
    p = cell.paragraphs[0]
    p.paragraph_format.first_line_indent = None
    p.paragraph_format.space_before = Pt(1)
    p.paragraph_format.space_after = Pt(1)
    p.paragraph_format.line_spacing = 1.12
    if align is not None:
        p.alignment = align
    for run in p.runs:
        _set_run_font(run, BODY_FONT, size, bold, RGBColor(0, 0, 0))


def _unique_row_cells(row):
    seen, result = set(), []
    for cell in row.cells:
        key = id(cell._tc)
        if key not in seen:
            seen.add(key)
            result.append(cell)
    return result


def _add_table_row(table, template_row_index=-1, *, preserve=True):
    """Append a copy of an existing data row; preserve widths/merges."""
    row = table.rows[template_row_index]
    table._tbl.append(deepcopy(row._tr))
    return table.rows[-1]


def _is_cover_text(text: str) -> bool:
    t = re.sub(r"\s+", "", text or "")
    return bool(
        re.search(r"(?:响应人|投标人|供应商)名称?[:：]", t)
        or (len(t) <= 100 and ("法定代表人" in t and ("身份证明" in t or "授权" in t or "声明" in t)))
    )


def _add_generated_cover(doc, template_data: dict):
    """Add a neutral cover when the purchaser format starts with its TOC.

    Only generated text is inserted here; every original template paragraph is
    still re-appended losslessly after this cover.  No signature, seal or
    personal qualification is fabricated.
    """
    def center(text, *, font=BODY_FONT, size=16, bold=False, space_before=0, space_after=6):
        p = _para(doc, text, indent=False, bold=bold, size=size, color=RGBColor(0, 0, 0),
                  align=WD_ALIGN_PARAGRAPH.CENTER, preserve=True)
        # _para uses the body font for generated prose; title uses 黑体.
        for run in p.runs:
            _set_run_font(run, font, size, bold, RGBColor(0, 0, 0))
        p.paragraph_format.space_before = Pt(space_before)
        p.paragraph_format.space_after = Pt(space_after)
        return p

    center("投　标　文　件", font=HEAD_FONT, size=26, bold=True, space_before=72, space_after=24)
    center("技术响应文件", font=HEAD_FONT, size=22, bold=True, space_after=54)
    project_name = template_data.get("project_name") or "本项目"
    for label, value in (
        ("项目名称", project_name),
        ("采购编号", template_data.get("tender_no") or "／"),
        ("采购人", template_data.get("owner_name") or "／"),
        ("响应人", template_data.get("respondent") or "／"),
    ):
        p = _para(doc, f"{label}：{value}", indent=False, size=15, color=RGBColor(0, 0, 0),
                  align=WD_ALIGN_PARAGRAPH.CENTER, preserve=True)
        p.paragraph_format.space_after = Pt(10)
    center("（本文件为投标文件组成部分，最终签章与份数按采购文件要求执行）", size=10.5,
           space_before=28)
    center(template_data.get("date_text") or datetime.now().strftime("%Y年%m月%d日"), size=13,
           space_before=30)
    doc.add_page_break()


def _group_technical_requirements(requirements: list[dict], response_codes: dict[int, str]) -> list[dict]:
    """Roll verified technical clauses into at most eight traceable groups.

    Grouping is derived from the current procurement's own section numbering
    and wording; no tender-specific titles or summaries are baked in.  Start
    with second-level clause groups, then merge adjacent groups from the same
    top-level branch (smallest first) until the eight-row form fits.  Each row
    retains every source section number and the matching response chapters.
    """
    def _key(value):
        parts = re.findall(r"\d+", str(value or ""))
        if not parts:
            return str(value or "其他").strip(), []
        prefix = parts[:2] if len(parts) > 2 else parts
        return ".".join(prefix), prefix

    buckets = {}
    order = []
    for row in requirements:
        key, parts = _key(row.get("section_no"))
        if key not in buckets:
            buckets[key] = {"parts": parts, "rows": []}
            order.append(key)
        buckets[key]["rows"].append(row)
    groups = [buckets[key] for key in order]

    # Merge adjacent siblings under the same top-level branch.  This keeps a
    # compact, meaningful row layout for typical service specs without using a
    # fixed mapping tied to one historical project.
    while len(groups) > 8:
        candidates = [
            i for i in range(len(groups) - 1)
            if groups[i]["parts"] and groups[i + 1]["parts"]
            and groups[i]["parts"][0] == groups[i + 1]["parts"][0]
        ]
        if not candidates:
            candidates = list(range(len(groups) - 1))
        idx = min(candidates, key=lambda i: (len(groups[i]["rows"]) + len(groups[i + 1]["rows"]), i))
        groups[idx] = {"parts": groups[idx]["parts"] or groups[idx + 1]["parts"],
                       "rows": groups[idx]["rows"] + groups[idx + 1]["rows"]}
        del groups[idx + 1]

    result = []
    for idx, group in enumerate(groups, 1):
        rows = group["rows"]
        section_nos = list(dict.fromkeys(str(r.get("section_no") or "") for r in rows if r.get("section_no")))
        titles = list(dict.fromkeys(str(r.get("section_title") or "").strip() for r in rows if str(r.get("section_title") or "").strip()))
        label = "、".join(titles[:2])
        if len(titles) > 2:
            label += f"等{len(titles)}项"
        if not label:
            label = f"技术条款{idx}"
        topics = "、".join(titles[:4]) + ("等" if len(titles) > 4 else "")
        requirement = f"{topics or '技术规范书对应条款'}，共{len(rows)}条技术条款"
        codes = list(dict.fromkeys(response_codes.get(int(r["id"])) for r in rows if response_codes.get(int(r["id"]))))
        result.append({
            "no": str(idx), "title": label, "clauses": "；".join(section_nos) or "—",
            "requirement": f"{requirement}（共{len(rows)}条）",
            "response": "、".join(codes) or "见本响应文件对应技术响应章节",
            "deviation": "无偏离",
        })
    return result


def _fill_format_tables(doc, data: dict, tables=None):
    """Fill the procurement form's four substantive blank tables in place."""
    # The dynamic prose can contain Markdown tables, so doc.tables[:4] after
    # rendering is NOT the template's four forms.  Pass the original objects.
    tables = list(tables) if tables is not None else doc.tables[:4]
    if len(tables) < 4:
        return
    # 1) 技术偏差表：8 rows are group summaries of all verified technical
    # clauses.  Keep the merged response-provider declaration row untouched.
    t0 = tables[0]
    deviations = data.get("deviations", [])[:8]
    for r_idx in range(1, min(9, len(t0.rows))):
        group = deviations[r_idx - 1] if r_idx - 1 < len(deviations) else {
            "no": "—", "clauses": "—", "requirement": "无其他技术条款", "response": "—", "deviation": "无偏离",
        }
        cells = _unique_row_cells(t0.rows[r_idx])
        if len(cells) >= 5:
            values = [group["no"], group["clauses"], group["requirement"], group["response"], group["deviation"]]
            for c_idx, value in enumerate(values):
                _set_cell_text(cells[c_idx], value, size=9, align=WD_ALIGN_PARAGRAPH.CENTER if c_idx in (0, 4) else None)

    # 2) 类似项目情况表：the selected structured contracts are the source of
    # truth.  Commercial contact details not present in structured fields are
    # explicitly directed to the attached original, not guessed.
    contracts = data.get("contracts", [])
    if len(tables) > 1:
        t1 = tables[1]
    else:
        t1 = None
    if t1 is not None:
        while len(t1.rows) - 1 < len(contracts):
            _add_table_row(t1, 1)
        for idx in range(1, len(t1.rows)):
            contract = contracts[idx - 1] if idx - 1 < len(contracts) else {}
            name = str(contract.get("name") or "").strip()
            party_parts = re.split(r"(?=20\d{2}年|（|\()", name, maxsplit=1)
            party = party_parts[0].strip() if len(party_parts) > 1 else "详见合同附件"
            period = " 至 ".join(v for v in [str(contract.get("start") or ""), str(contract.get("end") or "")] if v) or "详见合同附件"
            if idx - 1 < len(contracts):
                values = [
                    party, name or "详见合同附件", f"合同金额：{contract.get('amount') or '详见合同附件'}",
                    "详见合同及验收材料附件", period or "详见合同附件",
                    str(contract.get("status") or "详见验收材料"), "详见履约人员配置材料", "详见合同附件",
                ]
            else:
                values = ["—"] * 8
            cells = _unique_row_cells(t1.rows[idx])
            for c_idx, value in enumerate(values[:len(cells)]):
                _set_cell_text(cells[c_idx], value, size=9)

    # 3) 主要人员汇总表：actual structured employees only.  No title or
    # certificate number is invented; absent structured fields explicitly
    # refer to the attached original personnel evidence.
    employees = data.get("employees", [])
    if len(tables) > 2:
        t2 = tables[2]
    else:
        t2 = None
    if t2 is not None:
        while len(t2.rows) - 2 < len(employees):
            _add_table_row(t2, 2)
        for idx in range(2, len(t2.rows)):
            emp = employees[idx - 2] if idx - 2 < len(employees) else {}
            years = str(emp.get("workYears") or "").strip()
            if years and not years.endswith("年"):
                years += "年"
            remark = "；".join(v for v in [
                str(emp.get("gender") or "").strip(),
                str(emp.get("education") or "").strip(),
                (years + "工作年限") if years else "",
            ] if v)
            if idx - 2 < len(employees):
                values = ["项目管理人员", "按项目管理机构分工", emp.get("name") or "详见附件",
                          "详见所附人员任职材料", "详见所附证书原件", "详见证书原件", "详见证书原件",
                          "详见所附人员材料", remark or "详见附件"]
            else:
                values = ["—"] * 9
            cells = _unique_row_cells(t2.rows[idx])
            for c_idx, value in enumerate(values[:len(cells)]):
                _set_cell_text(cells[c_idx], value, size=9)

    # 4) 主要人员简历：the template has one resume with five experience rows.
    # Fill the person's factual basic fields and keep experience as a clear
    # reference to the supplied original (never ghost-write past projects).
    if employees and len(tables) > 3:
        emp = employees[0]
        t3 = tables[3]
        r0 = _unique_row_cells(t3.rows[0])
        if len(r0) >= 2:
            _set_cell_text(r0[1], "项目管理人员", size=10)
        r1 = _unique_row_cells(t3.rows[1])
        if len(r1) >= 6:
            for i, value in enumerate([emp.get("name"), emp.get("gender"), emp.get("age")], 0):
                _set_cell_text(r1[1 + i * 2], value or "详见附件", size=10)
        r2 = _unique_row_cells(t3.rows[2])
        if len(r2) >= 6:
            for i, value in enumerate([emp.get("education"), emp.get("workStart"), emp.get("workYears")], 0):
                _set_cell_text(r2[1 + i * 2], value or "详见附件", size=10)
        for r_idx in range(5, len(t3.rows)):
            cells = _unique_row_cells(t3.rows[r_idx])
            values = ["—"] * len(cells)
            if r_idx == 5:
                values[0] = "类似项目及工作经历详见所附人员信息和证明材料"
            for c_idx, value in enumerate(values):
                _set_cell_text(cells[c_idx], value, size=9)


def _json_value(value, fallback):
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value) if value else fallback
    except Exception:
        return fallback


def _detect_respondent(asset_rows, *, owner_name="", project_name="", contract_names=()):
    """Prefer the bidder's own commercial evidence, never the purchaser.

    Enterprise files contain the names of clients, regulators, banks and
    unrelated subsidiaries alongside the bidder.  A frequency count over the
    business/commercial asset is useful (the bidder's name is printed on
    almost every page), but candidates matching the purchaser/project/client
    are excluded first.  This is an aid, not a legal identity check.
    """
    company_re = re.compile(r"[\u4e00-\u9fa5（）()·]{2,32}?(?:有限责任公司|股份有限公司|有限公司|研究院|设计院)")
    excluded_bits = ("银行", "保险", "资产评估", "会计师事务所", "律师事务所")
    owner = re.sub(r"\s+", "", owner_name or "")
    proj = re.sub(r"\s+", "", project_name or "")
    contracts_text = re.sub(r"\s+", "", "；".join(contract_names))
    for wanted_kind in ("other", "qualification"):
        counts = Counter()
        for asset in asset_rows:
            if str(asset.get("kind") or "") != wanted_kind:
                continue
            for name in company_re.findall(str(asset.get("text_content") or "")[:300000]):
                clean = re.sub(r"\s+", "", name).strip("，。；：（）()")
                if len(clean) < 6 or any(bit in clean for bit in excluded_bits):
                    continue
                if clean in owner or (owner and owner in clean) or any(bit in name for bit in ("公司成立", "全资子公司", "子公司", "分支机构")):
                    continue
                if clean and proj and (clean in proj or proj in clean):
                    continue
                if re.search(r"^(?:国家电网|国网|中国南方电网)", clean) and proj and ("国网" in proj or "南网" in proj):
                    continue
                if contracts_text and clean in contracts_text and clean not in (proj, owner):
                    # A company recurring as the *client* in the contract
                    # titles is a reference customer, not the bidder.
                    continue
                counts[clean] += 1
        if counts:
            return counts.most_common(1)[0][0]
    return ""


def _build_template_data(*, project, facts_rows, asset_rows, roster, evidence_rows, requirements, response_codes):
    facts = {}
    for row in facts_rows:
        field = str(row.get("field") or "")
        value = row.get("value") or row.get("original_value")
        if field and value not in (None, "") and field not in facts:
            facts[field] = str(value).strip()
    roster_payload = _json_value(roster.get("selection_json"), {}) if roster else {}
    selected = {}
    if isinstance(roster_payload, dict):
        for kind, ids in roster_payload.items():
            if isinstance(ids, list):
                selected[str(kind)] = {int(x) for x in ids if isinstance(x, (int, float)) or str(x).isdigit()}
    contracts, employees = [], []
    for row in evidence_rows:
        kind = str(row.get("kind") or "")
        if kind not in ("contract", "employee"):
            continue
        if selected.get(kind) and int(row["id"]) not in selected[kind]:
            continue
        payload = _json_value(row.get("payload_json"), {})
        if isinstance(payload, dict):
            if kind == "contract":
                contracts.append(payload)
            elif kind == "employee":
                employees.append(payload)
    contract_names = [str(x.get("name") or "") for x in contracts]
    respondent = _detect_respondent(
        asset_rows, owner_name=facts.get("ownerName", ""), project_name=project.get("name", ""),
        contract_names=contract_names,
    )
    if not respondent:
        respondent = str(project.get("bidder_name") or project.get("supplier_name") or "").strip()
    return {
        "project_name": project.get("name") or facts.get("projectName") or "本项目",
        "tender_no": facts.get("tenderNo") or project.get("tender_no") or "／",
        "owner_name": facts.get("ownerName") or project.get("owner_name") or "／",
        "respondent": respondent or "详见响应文件盖章页",
        "date_text": datetime.now().strftime("%Y年%m月%d日"),
        "contracts": contracts,
        "employees": employees,
        "deviations": _group_technical_requirements(requirements, response_codes),
    }


def _render_format_template(doc, *, roots, children_by_parent, included_by_id,
                            all_by_id, dark_mode, redaction_names, active_ids=None,
                            template_data=None):
    """Keep the purchaser's format document as the layout, inserting our prose.

    A 参考模板 is only a style example and is cleared before rendering.  A
    格式模板 is different: its cover, TOC cache, headings, notes and blank
    tables are part of the required response format.  We rebuild its original
    block order, copy every one of those blocks losslessly, and insert the
    engine's dynamic child prose immediately after the corresponding L2
    section (or its template boilerplate).  Dynamic headings below L2 keep
    their real outline depth and code.
    """
    from .outline import _template_title

    body = doc.element.body
    if active_ids is None:
        active_ids = set()
        for section in included_by_id.values():
            current = int(section["id"])
            while current in all_by_id and current not in active_ids:
                active_ids.add(current)
                parent = all_by_id[current].get("parent_id")
                if parent is None:
                    break
                current = int(parent)
    sect_pr = next((child for child in body.iterchildren() if child.tag == qn("w:sectPr")), None)
    originals = [child for child in list(body.iterchildren()) if child.tag != qn("w:sectPr")]
    original_tables = [Table(el, doc) for el in originals if el.tag == qn("w:tbl")][:4]
    if sect_pr is not None:
        body.remove(sect_pr)

    def norm(value: str) -> str:
        return re.sub(r"\s+", "", _template_title(value or ""))

    def block_title(el) -> str:
        if el.tag != qn("w:p"):
            return ""
        try:
            return Paragraph(el, doc).text
        except Exception:
            return ""

    root_indices: dict[int, int] = {}
    cursor = 0
    for root in roots:
        wanted = norm(root.get("title") or "")
        for idx in range(cursor, len(originals)):
            if norm(block_title(originals[idx])) == wanted:
                root_indices[int(root["id"])] = idx
                _canonicalize_template_heading(
                    Paragraph(originals[idx], doc), str(root.get("code") or ""), str(root.get("title") or "")
                )
                cursor = idx + 1
                break

    # Locate each L1's L2 headings inside that root's original range.  We only
    # consume originals in forward order, so duplicate words inside tables or
    # explanatory paragraphs can not be mistaken for a heading.
    root_order = [int(root["id"]) for root in roots if int(root["id"]) in root_indices]
    child_indices: dict[tuple[int, int], int] = {}
    for pos, root_id in enumerate(root_order):
        root_start = root_indices[root_id]
        next_root_start = root_indices[root_order[pos + 1]] if pos + 1 < len(root_order) else len(originals)
        scan = root_start + 1
        for child in children_by_parent.get(root_id, []):
            wanted = norm(child.get("title") or "")
            for idx in range(scan, next_root_start):
                if norm(block_title(originals[idx])) == wanted:
                    child_indices[(root_id, int(child["id"]))] = idx
                    _canonicalize_template_heading(
                        Paragraph(originals[idx], doc), str(child.get("code") or ""), str(child.get("title") or "")
                    )
                    scan = idx + 1
                    break

    # Real purchaser templates often express their visible headings as
    # directly formatted ``Normal`` paragraphs rather than heading styles.
    # Keep those paragraphs/run formatting untouched and add only the outline
    # level so Word's navigation and TOC field see the original L1/L2 tree.
    for idx in root_indices.values():
        _set_outline_level(Paragraph(originals[idx], doc), 1)
    for idx in child_indices.values():
        _set_outline_level(Paragraph(originals[idx], doc), 2)
    _upgrade_template_toc(doc, "1-5")

    # If the purchaser's format begins with its own TOC (as 模板-技术文件格式
    # does), a bid without a cover is not usable as a deliverable.  Add only
    # the project facts / detected respondent; the original template content
    # is re-appended after this generated cover without any loss.
    has_toc_field = any(
        (node.text or "").strip().upper().startswith("TOC")
        for node in body.iter(qn("w:instrText"))
    )
    if template_data and not dark_mode and has_toc_field:
        has_original_cover = any(_is_cover_text(block_title(el)) for el in originals[:80])
        if not has_original_cover:
            _add_generated_cover(doc, template_data)

    unplaced = []

    def emit_section(included, item, *, omit_heading=False):
        if not omit_heading:
            _heading(doc, f"{included['code']}  {included['title']}",
                     min(6, int(item["level"])), preserve=True)
        if included["kind"] == "accepted":
            _markdown_body(doc, included["content"], preserve=True,
                           base_code=included.get("code"), base_level=int(item["level"]),
                           item_title=included.get("title"), item_code=included.get("code"),
                           allow_template_images=not dark_mode, suppress_internal_headings=True)
        elif included["kind"] == "candidate":
            _para(doc, f"【未采纳候选 r{included['version']}｜仅供审阅】以下内容尚未经过人工采纳，不是已确认承诺。",
                  indent=False, bold=True, size=10.5, color=MUTED, preserve=True)
            _markdown_body(doc, included["content"], preserve=True,
                           base_code=included.get("code"), base_level=int(item["level"]),
                           item_title=included.get("title"), item_code=included.get("code"),
                           allow_template_images=not dark_mode, suppress_internal_headings=True)
        else:
            _para(doc, "【待补充】本章尚未生成候选或人工采纳正文，需补齐后重新导出。",
                  indent=False, bold=True, size=10.5, color=MUTED, preserve=True)

    def emit_item(item, *, omit_heading=False):
        item_id = int(item["id"])
        if item_id not in active_ids:
            return
        included = included_by_id.get(item_id)
        if included is not None:
            emit_section(included, item, omit_heading=omit_heading)
        for child in children_by_parent.get(item_id, []):
            emit_item(child, omit_heading=False)

    appended = 0
    for ri, root in enumerate(roots):
        root_id = int(root["id"])
        if root_id not in root_indices:
            unplaced.append(root)
            continue
        start = root_indices[root_id]
        if start < appended:
            continue
        for idx in range(appended, start):
            body.append(originals[idx])
        appended = start
        next_root_start = (
            root_indices[root_order[root_order.index(root_id) + 1]]
            if root_order.index(root_id) + 1 < len(root_order) else len(originals)
        )
        children = children_by_parent.get(root_id, [])
        found_children = [
            (child, child_indices[(root_id, int(child["id"]))])
            for child in children if (root_id, int(child["id"])) in child_indices
        ]
        found_children.sort(key=lambda pair: pair[1])
        # A root without L2 children may itself hold adopted prose.
        if not found_children:
            for idx in range(appended, next_root_start):
                body.append(originals[idx])
            appended = next_root_start
            emit_item(root, omit_heading=True)
            continue
        # Template boilerplate between L1 and its first L2 is kept verbatim.
        first_child_idx = found_children[0][1]
        for idx in range(appended, first_child_idx):
            body.append(originals[idx])
        appended = max(appended, first_child_idx)
        for child, child_start in found_children:
            # Append unplaced template content (normally a heading or note)
            # that sits between two mapped L2 headings.
            if child_start < appended:
                continue
            body.append(originals[child_start])
            appended = child_start + 1
            # Remaining originals in this L2 range (its full tables/notes)
            # belong to this child. Append them before dynamic deep sections.
            next_found_start = next((idx for _, idx in found_children if idx > child_start), next_root_start)
            for idx in range(appended, next_found_start):
                body.append(originals[idx])
            appended = max(appended, next_found_start)
            emit_item(child, omit_heading=True)
        # A template heading that failed to match a child (should be rare)
        # remains in the flow; its dynamic prose will be appended after the
        # template body in outline order so content is never dropped.
        for child in children:
            if (root_id, int(child["id"])) not in child_indices:
                unplaced.append(child)

    for idx in range(appended, len(originals)):
        body.append(originals[idx])
    for item in unplaced:
        emit_item(item, omit_heading=False)

    if template_data and not dark_mode:
        _fill_format_tables(doc, template_data, original_tables)

    if sect_pr is not None:
        body.append(sect_pr)

    if dark_mode:
        # The template may contain an old cover/header with identifying text.
        # Scrub its XML text as well as the generated prose.  Runs keep their
        # template formatting and table structure.
        for node in body.iter(qn("w:t")):
            if node.text:
                node.text, _ = sanitize_text(node.text, names=redaction_names)


def _add_template_reference_image(doc, caption: str, template_id: int, ordinal: int, image_index: int):
    """Embed an original picture extracted from an active Word template.

    Candidate Markdown only carries a tiny marker. Image bytes come from the
    original uploaded template, so no base64 blobs ever enter candidate text or
    the database. Unsupported formats are shown as an explicit notice instead
    of silently disappearing.
    """
    from .template_refs import template_image_from_path
    path = None
    try:
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT stored_rel FROM bp_templates WHERE id=%s AND status='active'",
                    (int(template_id),),
                )
                row = cur.fetchone()
        if row:
            root = settings.data_root.resolve()
            candidate = (root / row["stored_rel"]).resolve()
            if root in candidate.parents and candidate.is_file():
                path = candidate
    except Exception:
        path = None
    blob = template_image_from_path(path, int(ordinal), int(image_index)) if path else None
    if not blob:
        _para(doc, f"【模板参考图暂不可用（模板 {template_id} 第 {ordinal} 块第 {image_index} 张）】",
              indent=False, size=9.5, color=MUTED)
        return False
    data, _mime = blob
    try:
        picture_paragraph = doc.add_paragraph()
        picture_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        picture_paragraph.add_run().add_picture(io.BytesIO(data), width=Cm(14.5))
        _para(doc, _inline(caption or "模板参考图"), indent=False, size=9, color=MUTED,
              align=WD_ALIGN_PARAGRAPH.CENTER)
        return True
    except Exception:
        _para(doc, f"【模板参考图格式不受支持（模板 {template_id} 第 {ordinal} 块第 {image_index} 张）】",
              indent=False, size=9.5, color=MUTED)
        return False


def _markdown_body(doc, content: str, *, preserve: bool = False, base_code: str | None = None,
                   base_level: int = 2, item_title: str | None = None, item_code: str | None = None,
                   allow_template_images: bool = True, suppress_internal_headings: bool = False):
    lines = content.replace("\r\n", "\n").split("\n")
    i = 0
    heading_counters = [0] * 8
    first_markdown_depth: int | None = None
    top_title_skipped = False
    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        if not line:
            i += 1
            continue
        if line.startswith("![") and "(templateimg:" in line:
            marker = re.match(r"^!\[([^\]]*)\]\(templateimg:(\d+):(\d+):(\d+)\)$", line)
            if marker:
                if allow_template_images:
                    _add_template_reference_image(
                        doc, marker.group(1), int(marker.group(2)), int(marker.group(3)), int(marker.group(4))
                    )
                else:
                    _para(doc, "【暗标未嵌入模板参考图，请按允许的格式人工复核图片内容】",
                          indent=False, size=9.5, color=MUTED)
                i += 1
                continue
        heading = re.match(r"^(#{1,8})\s+(.+)$", line)
        if heading:
            markdown_depth = len(heading.group(1))
            heading_title = heading.group(2).strip()
            # Some accepted bodies repeat their own outline title as the first
            # markdown heading.  The exporter already writes that heading, so
            # skip an exact first-line duplicate and treat what follows as the
            # real first sub-level.
            if not top_title_skipped and first_markdown_depth is None and not any(heading_counters):
                compact_heading = re.sub(r"\s+", "", heading_title)
                compact_title = re.sub(r"\s+", "", item_title or "")
                compact_code_title = re.sub(r"\s+", "", f"{item_code or ''}{item_title or ''}")
                if compact_title and compact_heading in {compact_title, compact_code_title}:
                    top_title_skipped = True
                    i += 1
                    continue
            # A section at Word level N owns its first markdown heading at
            # level N+1 (e.g. an L4 leaf's ``##`` subheading is Heading 5),
            # not a hard-coded Heading 3.  This is what keeps 2.1.1.2.1 in
            # the document's real five-level outline/TOC.
            if first_markdown_depth is None:
                first_markdown_depth = markdown_depth
            depth = max(1, markdown_depth - first_markdown_depth + 1)
            if suppress_internal_headings:
                # In a purchaser format template the *project's outline* is
                # the only heading source.  Model-produced Markdown headings
                # become readable bold lead-ins, never extra Word outline
                # levels.  Otherwise every model convention (一、 / ## / **)
                # creates fake 5th/6th-level sections in the TOC and makes the
                # delivered directory disagree with 计划与目录.
                heading_title = re.sub(r"^(?:[（(]?[一二三四五六七八九十]+[)）、.．]\s*)", "", heading_title).strip()
                _para(doc, heading_title, indent=False, bold=True, size=12,
                      color=RGBColor(0, 0, 0), preserve=preserve)
            else:
                heading_text = _numbered_heading_text(heading_title, base_code, heading_counters, depth)
                _heading(doc, heading_text, min(6, max(1, int(base_level)) + depth), preserve=preserve)
            i += 1
            continue
        if line.startswith("|") and line.endswith("|"):
            table_lines = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                table_lines.append(lines[i].strip())
                i += 1
            rows = []
            for table_line in table_lines:
                cells = [c.strip() for c in table_line.strip("|").split("|")]
                if all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells if c):
                    continue
                rows.append([_inline(c) for c in cells])
            if rows:
                width = max(len(r) for r in rows)
                table = doc.add_table(rows=0, cols=width)
                table.alignment = WD_TABLE_ALIGNMENT.CENTER
                if _has_style(doc, "Table Grid"):
                    table.style = "Table Grid"
                for r_idx, row in enumerate(rows):
                    cells = table.add_row().cells
                    for c_idx in range(width):
                        cells[c_idx].text = row[c_idx] if c_idx < len(row) else ""
                        for p in cells[c_idx].paragraphs:
                            for run in p.runs:
                                _set_run_font(run, BODY_FONT, 10.5, r_idx == 0)
                        if r_idx == 0:
                            _shade(cells[c_idx], "D9E2F3")
                _para(doc, "", indent=False, preserve=preserve)
            continue
        bullet = re.match(r"^[-*]\s+(.+)$", line)
        if bullet:
            p = doc.add_paragraph(style="List Bullet" if preserve and _has_style(doc, "List Bullet") else None)
            p.paragraph_format.left_indent = Pt(24)
            p.paragraph_format.first_line_indent = Pt(-12)
            p.paragraph_format.line_spacing = 1.5
            run = p.add_run("• " + _inline(bullet.group(1)))
            _set_run_font(run, BODY_FONT, 12)
            i += 1
            continue
        numbered = re.match(r"^(\d+)[.、]\s+(.+)$", line)
        if numbered:
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Pt(24)
            p.paragraph_format.first_line_indent = Pt(-12)
            p.paragraph_format.line_spacing = 1.5
            run = p.add_run(f"{numbered.group(1)}. {_inline(numbered.group(2))}")
            _set_run_font(run, BODY_FONT, 12)
            i += 1
            continue
        # 合并连续普通行，避免模型硬换行在 Word 中变成碎片段落。
        paragraph_lines = [line]
        i += 1
        while i < len(lines):
            nxt = lines[i].strip()
            if not nxt or nxt.startswith(("#", "|", "- ", "* ")) or re.match(r"^\d+[.、]\s+", nxt):
                break
            paragraph_lines.append(nxt)
            i += 1
        _para(doc, "".join(paragraph_lines) if all(len(x) < 55 for x in paragraph_lines) else " ".join(paragraph_lines), preserve=preserve)


def build_export(project_id: int, mode: str = "accepted", signoff_id: int | None = None, template_id: int | None = None,
                 *, dark_mode: bool = False, include_media: bool = True, include_toc: bool = True, preserve_template: bool = True) -> dict:
    if mode not in {"accepted", "draft", "signed"}:
        raise ValueError("不支持的导出模式")
    signoff = None
    template = None
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_projects WHERE id=%s", (project_id,))
            project = cur.fetchone()
            if not project:
                raise ValueError("项目不存在")
            if template_id is not None:
                cur.execute(
                    "SELECT id,original_name,stored_rel,status,role FROM bp_templates "
                    "WHERE id=%s AND project_id IN (%s,0)",
                    (template_id, project_id),
                )
                template = cur.fetchone()
                if not template:
                    raise ValueError("参考模板不存在，或不属于本项目及全局模板库")
                if template["status"] != "active":
                    raise ValueError("参考模板已停用，请启用后再导出")
            else:
                # The purchaser's format document is not an optional writing
                # reference. When one is active for this project, use it for
                # layout automatically unless the caller explicitly chose a
                # different reference template.
                fmt_id = project.get("outline_format_template_id")
                if fmt_id:
                    cur.execute(
                        "SELECT id,original_name,stored_rel,status,role FROM bp_templates "
                        "WHERE id=%s AND project_id IN (%s,0) AND status='active'",
                        (fmt_id, project_id),
                    )
                    template = cur.fetchone()
                if not template:
                    cur.execute(
                        "SELECT id,original_name,stored_rel,status,role FROM bp_templates "
                        "WHERE project_id IN (%s,0) AND status='active' AND role='format' "
                        "ORDER BY project_id DESC, id DESC LIMIT 1",
                        (project_id,),
                    )
                    template = cur.fetchone()
            if mode == "signed":
                if not signoff_id:
                    raise ValueError("签认候选稿必须绑定有效的系统内签认记录")
                cur.execute(
                    "SELECT * FROM bp_signoffs WHERE id=%s AND project_id=%s AND revoked_at IS NULL",
                    (signoff_id, project_id),
                )
                signoff = cur.fetchone()
                if not signoff:
                    raise ValueError("签认记录不存在、已撤回或不属于本项目")
            cur.execute(
                "SELECT * FROM bp_outline_items WHERE project_id=%s AND accepted_content IS NOT NULL "
                "AND accepted_content<>'' ORDER BY order_index,id",
                (project_id,),
            )
            sections = cur.fetchall()
            if not sections and mode != "draft":
                raise ValueError("还没有经人工采纳的章节，不能生成技术文件")
            cur.execute(
                "SELECT id,parent_id,code,title,level,order_index FROM bp_outline_items "
                "WHERE project_id=%s ORDER BY order_index,id",
                (project_id,),
            )
            all_items = [dict(row) for row in cur.fetchall()]
            cur.execute(
                "SELECT * FROM bp_media WHERE project_id IN (%s,0) AND status='active' AND include_in_export=1 ORDER BY id",
                (project_id,),
            )
            media_rows = [dict(row) for row in cur.fetchall()]
            cur.execute(
                "SELECT field,value,original_value FROM bp_facts "
                "WHERE project_id=%s AND field IN ('projectName','tenderNo','ownerName')",
                (project_id,),
            )
            identity_fact_values = [
                str(value)
                for row in cur.fetchall()
                for value in (row.get("value"), row.get("original_value"))
                if value
            ]
            latest_candidates = {}
            if mode == "draft":
                cur.execute(
                    "SELECT c.id,c.section_id,c.version,c.content,c.created_at "
                    "FROM bp_candidates c JOIN ("
                    "  SELECT section_id,MAX(version) mv FROM bp_candidates "
                    "  WHERE project_id=%s AND status<>'rejected' GROUP BY section_id"
                    ") latest ON latest.section_id=c.section_id AND latest.mv=c.version "
                    "WHERE c.project_id=%s",
                    (project_id, project_id),
                )
                latest_candidates = {row["section_id"]: row for row in cur.fetchall()}
            # Facts and evidence needed only by the purchaser-format renderer.
            # Reading these is deterministic and makes the filled tables
            # reproducible from the selected writing roster.
            cur.execute(
                "SELECT field,value,original_value FROM bp_facts WHERE project_id=%s ORDER BY id",
                (project_id,),
            )
            all_fact_rows = [dict(row) for row in cur.fetchall()]
            cur.execute(
                "SELECT id,kind,text_content FROM bp_enterprise_assets "
                "WHERE project_id IN (%s,0) AND status='active' AND kind IN ('other','qualification') ORDER BY id",
                (project_id,),
            )
            format_asset_rows = [dict(row) for row in cur.fetchall()]
            cur.execute("SELECT * FROM bp_writing_rosters WHERE project_id=%s", (project_id,))
            format_roster = cur.fetchone()
            cur.execute(
                "SELECT id,kind,payload_json FROM bp_structured_evidence "
                "WHERE project_id IN (%s,0) AND status='active' AND kind IN ('contract','employee') ORDER BY id",
                (project_id,),
            )
            format_evidence_rows = [dict(row) for row in cur.fetchall()]
            cur.execute(
                "SELECT id,section_no,section_title,body FROM bp_requirements "
                "WHERE project_id=%s AND category='technical' AND status='verified' ORDER BY id",
                (project_id,),
            )
            format_requirements = [dict(row) for row in cur.fetchall()]
            cur.execute(
                "SELECT requirement_id,code FROM bp_outline_items "
                "WHERE project_id=%s AND requirement_id IS NOT NULL ORDER BY order_index,id",
                (project_id,),
            )
            format_response_codes = {
                int(row["requirement_id"]): str(row["code"]) for row in cur.fetchall()
            }
    children_by_parent: dict[int, list[dict]] = {}
    for item in all_items:
        children_by_parent.setdefault(item.get("parent_id"), []).append(item)
    all_by_id = {item["id"]: item for item in all_items}
    leaves = [
        item for item in all_items
        if int(item["level"]) >= 2 and not children_by_parent.get(item["id"])
    ]
    total_leaf = len(leaves)
    if mode == "draft" and total_leaf == 0:
        raise ValueError("目录中没有可写入草案的末级正文节")

    accepted_by_id = {s["id"]: s for s in sections}
    included = []
    # M23：人工已采纳正文属于“落地内容”，不是只有末级叶子才能导出。
    # 模板一级/二级章以及人工新增的中间章，都可能被人工采纳为独立成稿。
    # 先收全部已采纳节点（含非叶）；草案模式再为尚未采纳的叶子追加候选/缺口。
    for item in all_items:
        accepted = accepted_by_id.get(item["id"])
        if not accepted:
            continue
        included.append({
            "id": item["id"], "code": item["code"], "title": item["title"],
            "parent_id": item["parent_id"], "kind": "accepted",
            "version": accepted["accepted_version"], "content": accepted["accepted_content"],
            "at": None,
        })
    if mode == "draft":
        for leaf in leaves:
            if leaf["id"] in accepted_by_id:
                continue
            candidate = latest_candidates.get(leaf["id"])
            included.append({
                "id": leaf["id"], "code": leaf["code"], "title": leaf["title"],
                "parent_id": leaf["parent_id"],
                "kind": "candidate" if candidate else "missing",
                "version": candidate["version"] if candidate else 0,
                "content": candidate["content"] if candidate else "",
                "at": candidate["created_at"] if candidate else None,
            })
    if not included:
        raise ValueError("没有可写入草案的章节")
    accepted_count = sum(1 for item in included if item["kind"] == "accepted")
    candidate_count = sum(1 for item in included if item["kind"] == "candidate")
    missing_count = sum(1 for item in included if item["kind"] == "missing")
    draft_mode = mode == "draft"
    signed_mode = mode == "signed"
    project = dict(project)
    template_mode = bool(template and preserve_template)
    format_mode = bool(template_mode and template and template.get("role") == "format")
    format_template_data = None
    if format_mode and not dark_mode:
        format_template_data = _build_template_data(
            project=project, facts_rows=all_fact_rows, asset_rows=format_asset_rows,
            roster=format_roster, evidence_rows=format_evidence_rows,
            requirements=format_requirements, response_codes=format_response_codes,
        )
    edition = (
        "暗标草案·未签认" if draft_mode else ("签认暗标候选稿·非电子签章" if signed_mode else "暗标草案")
    ) if dark_mode else (
        "草案·未签认" if draft_mode else ("签认候选稿·非电子签章" if signed_mode else "草案")
    )
    redaction_count = 0
    redaction_names = list(dict.fromkeys(
        value for value in [
            project.get("name"), project.get("owner_name"), project.get("package_name"),
            project.get("tender_no"), *identity_fact_values,
        ] if value
    ))
    if dark_mode:
        # Sanitize the working copies before any rendering.  The DB/version
        # snapshots remain immutable; only this export is redacted.
        for item in all_items:
            text, changed = sanitize_text(item.get("title") or "", names=redaction_names)
            item["title"], redaction_count = text, redaction_count + changed
        for section in included:
            for key in ("title", "content"):
                text, changed = sanitize_text(section.get(key) or "", names=redaction_names)
                section[key], redaction_count = text, redaction_count + changed
        project["name"] = "本项目"
        project["tender_no"] = None; project["package_name"] = None; project["owner_name"] = None

    if template:
        root = settings.data_root.resolve()
        template_path = (root / template["stored_rel"]).resolve()
        if root not in template_path.parents or not template_path.is_file():
            raise ValueError("参考模板原文件缺失，请重新上传")
        doc = Document(str(template_path))
        # A format template is the statutory layout, not a disposable style
        # reference. It is reconstructed losslessly in _render_format_template;
        # ordinary reference templates keep the traditional cleared-body path.
        if not format_mode:
            _clear_body(doc)
    else:
        doc = Document()
    roots = [item for item in all_items if item.get("parent_id") not in all_by_id]
    included_by_id = {section["id"]: section for section in included}
    if format_mode:
        _render_format_template(
            doc, roots=roots, children_by_parent=children_by_parent,
            included_by_id=included_by_id, all_by_id=all_by_id,
            dark_mode=dark_mode, redaction_names=redaction_names,
            template_data=format_template_data,
        )
        rendered_roots = len(roots)
    else:
        sec = doc.sections[0]
        if not template:
            sec.top_margin = Cm(2.4)
            sec.bottom_margin = Cm(2.2)
            sec.left_margin = Cm(2.6)
            sec.right_margin = Cm(2.4)
        edition = ("暗标草案·未签认" if draft_mode else ("签认暗标候选稿·非电子签章" if signed_mode else "暗标草案")) if dark_mode else ("草案·未签认" if draft_mode else ("签认候选稿·非电子签章" if signed_mode else "草案"))
        if dark_mode:
            for ds in doc.sections:
                _clear_header_footer(ds)
                _add_page_number(ds.footer.paragraphs[0])
            # 暗标封面不出现采购人、投标人、项目名称、包件、日期与编号。
            for _ in range(4):
                _para(doc, "", indent=False)
            _para(doc, "服务类投标技术文件", indent=False, bold=True, size=15, color=MUTED, align=WD_ALIGN_PARAGRAPH.CENTER)
            _para(doc, "技 术 响 应 文 件", indent=False, bold=True, size=28, align=WD_ALIGN_PARAGRAPH.CENTER)
            _para(doc, f"（{edition}）", indent=False, bold=False, size=14, color=MUTED, align=WD_ALIGN_PARAGRAPH.CENTER)
            for _ in range(9):
                _para(doc, "", indent=False)
            _para(doc, "本文件已按暗标导出选项移除项目、单位名称、页眉标识与文档元数据；请逐页复核后再提交。", indent=False, size=10.5, color=MUTED, align=WD_ALIGN_PARAGRAPH.CENTER)
        else:
            header = sec.header.paragraphs[0]
            has_template_header = bool(template and any(p.text.strip() for p in sec.header.paragraphs))
            if not has_template_header:
                header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                hrun = header.add_run(f"{project['name']} · 技术响应文件（{edition}）")
                _set_run_font(hrun, "宋体", 9, color=MUTED)
            if not (template and "PAGE" in sec.footer._element.xml):
                _add_page_number(sec.footer.paragraphs[0])
            for _ in range(2):
                _para(doc, "", indent=False)
            _para(doc, "服务类投标技术文件", indent=False, bold=True, size=15, color=MUTED, align=WD_ALIGN_PARAGRAPH.CENTER)
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(28)
            p.paragraph_format.space_after = Pt(32)
            run = p.add_run(project["name"])
            _set_run_font(run, HEAD_FONT, 28, True, BLUE)
            _para(doc, "技 术 响 应 文 件", indent=False, bold=True, size=26, align=WD_ALIGN_PARAGRAPH.CENTER)
            _para(doc, f"（{edition}）", indent=False, bold=False, size=14, color=MUTED, align=WD_ALIGN_PARAGRAPH.CENTER)
            for _ in range(5):
                _para(doc, "", indent=False)
            info = [
                ("项目名称", project["name"]),
                ("招标编号", project.get("tender_no") or "待补充"),
                ("包件名称", project.get("package_name") or "—"),
                ("投标人", project.get("owner_name") or "待补充"),
                ("编制日期", datetime.now().strftime("%Y 年 %m 月 %d 日")),
            ]
            table = doc.add_table(rows=0, cols=2)
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            table.autofit = False
            for label, value in info:
                cells = table.add_row().cells
                cells[0].width = Cm(3.0)
                cells[1].width = Cm(11.0)
                cells[0].text = label
                cells[1].text = value
                for p in cells[0].paragraphs:
                    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                    for r in p.runs:
                        _set_run_font(r, HEAD_FONT, 12, True)
                for p in cells[1].paragraphs:
                    for r in p.runs:
                        _set_run_font(r, BODY_FONT, 12)
            for _ in range(3):
                _para(doc, "", indent=False)
        if draft_mode:
            notice = (
                "说明：本文件是仅供内部审阅的完整草案，汇总人工已采纳版本、未采纳候选和明确缺口。"
                "未采纳候选没有经过人工采纳，不能视为投标人已确认的承诺；正文中的“待补充”必须先由人工补全。"
                "本文件不是可提交候选，不得直接作为正式投标文件提交。"
            )
        elif signed_mode:
            notice = (
                "说明：本文件为系统内签认的候选稿。签认仅表示签认人已核对当前正文、来源与机检记录，"
                "不是电子签章、投标人盖章或对技术方案真实性的外部证明。"
                "模板、人员/资质证明、盖章及正式投标准备仍须人工完成。"
            )
        else:
            notice = "说明：本文件由系统汇总人工已采纳的章节版本生成。正文中的“待补充”必须先由人工补全；未经人工审核、签章和最终格式校对，不得作为正式投标文件提交。"
        _para(doc, notice, indent=False, size=10.5, color=MUTED)
        doc.add_page_break()
        if include_toc:
            _para(doc, "目  录", indent=False, bold=True, size=18, color=BLUE, align=WD_ALIGN_PARAGRAPH.CENTER)
            _add_toc(doc, "1-6")
            doc.add_page_break()
        _heading(doc, "编制说明与版本台账", 1, preserve=template_mode)
        if draft_mode:
            summary_line = (
                f"本文件为未签认草案：目录共 {len(included)} 个正文单元（其中末级 {total_leaf} 节），人工已采纳 {accepted_count} 节，"
                f"未采纳候选 {candidate_count} 节，尚待生成或采纳的缺口 {missing_count} 节。"
                "未采纳候选仅用于内部审阅；只有人工采纳后才成为本章当前正文。"
            )
        elif signed_mode:
            summary_line = (
                f"本文件为系统内签认候选稿，采用人工已采纳正文共 {accepted_count} 个正文单元（其中末级 {total_leaf} 节）。"
                "签认记录绑定本轮检查与正文指纹；后续任一采纳正文或来源变化都会使该签认失效。"
            )
        else:
            summary_line = (
                f"本文件采用系统内人工已采纳的正文共 {accepted_count} 个正文单元（其中末级 {total_leaf} 节）。"
                "未采纳章节不会进入本稿。技术响应内容以采纳时为准，后续修改应重新生成并导出。"
            )
        _para(doc, summary_line)
        if signed_mode and signoff:
            _para(doc, (
                f"签认信息：{signoff['signer']}（{'自审' if signoff['mode'] == 'self_review' else '独立复核'}），"
                f"{signoff['signed_at']}；正文/检查指纹 {signoff['content_hash'][:16]}…。{signoff['statement']}"
            ), indent=False, size=10.5, color=MUTED)
        ledger = doc.add_table(rows=1, cols=4)
        if _has_style(doc, "Table Grid"):
            ledger.style = "Table Grid"
        ledger.alignment = WD_TABLE_ALIGNMENT.CENTER
        for idx, label in enumerate(["章节", "标题", "版本", "状态 / 来源"]):
            ledger.rows[0].cells[idx].text = label
            _shade(ledger.rows[0].cells[idx], "D9E2F3")
            for r in ledger.rows[0].cells[idx].paragraphs[0].runs:
                _set_run_font(r, HEAD_FONT, 10.5, True)
        for section in included:
            if section["kind"] == "accepted":
                status = "人工已采纳"
            elif section["kind"] == "candidate":
                status = "未采纳候选 · 仅供审阅"
            else:
                status = "待补充 · 尚未生成或采纳"
            cells = ledger.add_row().cells
            values = [
                section["code"], section["title"],
                f"r{section['version']}" if section["version"] else "—", status,
            ]
            for idx, value in enumerate(values):
                cells[idx].text = str(value)
                for r in cells[idx].paragraphs[0].runs:
                    _set_run_font(r, BODY_FONT, 10)
        doc.add_page_break()

        included_by_id = {section["id"]: section for section in included}
        active_ids: set[int] = set()
        for section in included:
            current_id = section["id"]
            while current_id in all_by_id and current_id not in active_ids:
                active_ids.add(current_id)
                current_id = all_by_id[current_id].get("parent_id")

        def _write_section(section: dict, item: dict):
            _heading(doc, f"{section['code']}  {section['title']}", min(6, int(item["level"])), preserve=template_mode)
            if section["kind"] == "accepted":
                _markdown_body(doc, section["content"], preserve=template_mode, base_code=section.get("code"),
                               base_level=int(item["level"]), item_title=section.get("title"),
                               item_code=section.get("code"), allow_template_images=not dark_mode)
            elif section["kind"] == "candidate":
                _para(doc, f"【未采纳候选 r{section['version']}｜仅供审阅】以下内容尚未经过人工采纳，不是已确认承诺。", indent=False, bold=True, size=10.5, color=MUTED, preserve=template_mode)
                _markdown_body(doc, section["content"], preserve=template_mode, base_code=section.get("code"),
                               base_level=int(item["level"]), item_title=section.get("title"),
                               item_code=section.get("code"), allow_template_images=not dark_mode)
            else:
                _para(doc, "【待补充】本章尚未生成候选或人工采纳正文，需补齐后重新导出。", indent=False, bold=True, size=10.5, color=MUTED, preserve=template_mode)

        # 模板 L1/L2 + 自动 L3/L4 是真正的树。只渲染包含有效叶子的分支；
        # 非叶子只出目录标题，正文只来自叶子，避免把上层目录误当应答节。
        roots = [item for item in all_items if item.get("parent_id") not in all_by_id]
        rendered_roots = 0

        def _render_branch(item: dict) -> None:
            nonlocal rendered_roots
            if item["id"] not in active_ids:
                return
            included = included_by_id.get(item["id"])
            if included:
                _write_section(included, item)
            else:
                is_root = item.get("parent_id") not in all_by_id
                _heading(
                    doc, f"{item['code']}  {item['title']}", min(6, int(item["level"])),
                    page_break=bool(is_root and rendered_roots), preserve=template_mode,
                )
                if is_root:
                    rendered_roots += 1
            for child in children_by_parent.get(item["id"], []):
                _render_branch(child)

        for root in roots:
            _render_branch(root)

    # 影像凭证：按登记顺序集中为可审阅附件；全文页强制另起一页。
    eligible_media = []
    if include_media:
        eligible_media = [m for m in media_rows if (not dark_mode or bool(m.get("dark_allowed")))]
    media_result = {"included": 0, "placed": 0, "fullPages": 0, "missing": 0}
    if eligible_media:
        _heading(doc, "附件：资质、业绩与方案影像", 1, page_break=bool(rendered_roots), preserve=template_mode)
        media_result = _add_media_appendix(doc, eligible_media, preserve=template_mode, dark_mode=dark_mode, redaction_names=redaction_names)

    # 文档属性：暗标输出清空可识别元数据；普通稿保留系统作者标识。
    if dark_mode:
        scrub_properties(doc)
    else:
        doc.core_properties.title = f"{project['name']} 技术响应文件（{edition}）"
        doc.core_properties.subject = "服务类投标技术文件"
        doc.core_properties.author = "投标技术文件编制系统"

    layout = {
        "darkMode": bool(dark_mode), "edition": edition,
        "template": {"used": bool(template), "preservedStyles": bool(template_mode), "name": (template["original_name"] if template else None)},
        "tocField": bool(include_toc), "headingLevelsMax": 6 if not template_mode else 6,
        "media": {"registered": len(media_rows), "eligible": len(eligible_media), "placed": media_result["placed"], "fullPages": media_result["fullPages"], "skippedForDark": len(media_rows) - len(eligible_media) if dark_mode and include_media else 0},
        "redactions": redaction_count, "processor": "python-docx",
    }

    public_id = project["public_id"]
    rel_dir = Path("projects") / public_id / "exports"
    out_dir = settings.data_root / rel_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    suffix = "草案_未签认" if draft_mode else ("签认候选稿" if signed_mode else "草案")
    if dark_mode:
        suffix = "暗标_" + suffix
    # Blind-review instructions routinely reject identifiers in file names.
    # Never reuse the unredacted project name for a dark-mode artifact.
    name_prefix = "技术响应文件（暗标）" if dark_mode else f"{project['name']}_技术响应文件"
    filename = f"{name_prefix}_{suffix}_{datetime.now():%Y%m%d_%H%M%S}.docx"
    filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", filename)[:200]
    path = out_dir / filename
    doc.save(path)
    toc_refreshed = False
    has_toc_field = any(re.match(r"^\s*TOC\b", ins.text or "", re.I) for ins in doc.element.body.iter(qn("w:instrText")))
    if include_toc and not dark_mode and has_toc_field:
        toc_refreshed = _refresh_word_toc(path)
    layout["tocRefreshed"] = toc_refreshed
    if toc_refreshed:
        layout["processor"] = "python-docx + Microsoft Word TOC refresh"
    digest = sha256_file(path)
    size = path.stat().st_size
    rel = (rel_dir / filename).as_posix()
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO bp_exports(project_id,filename,stored_rel,sha256,size_bytes,section_count,mode,dark_mode,signoff_id,template_id,template_name,layout_json,created_at) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (project_id, filename, rel, digest, size, len(included), mode, 1 if dark_mode else 0, signoff_id if signed_mode else None,
                 template["id"] if template else None, template["original_name"] if template else None, json.dumps(layout, ensure_ascii=False), utcnow()),
            )
            export_id = cur.lastrowid
            event(conn, project_id, "export_created", f"已导出 {edition}（{len(included)} 节）")
        conn.commit()
    return {
        "id": export_id,
        "filename": filename,
        "sha256": digest,
        "sizeBytes": size,
        "sectionCount": len(included),
        "mode": mode,
        "signoffId": signoff_id if signed_mode else None,
        "templateId": template["id"] if template else None,
        "templateName": template["original_name"] if template else None,
        "darkMode": bool(dark_mode),
        "mediaCount": media_result["placed"],
        "layout": layout,
        "acceptedCount": accepted_count,
        "candidateOnlyCount": candidate_count,
        "missingCount": missing_count,
    }
