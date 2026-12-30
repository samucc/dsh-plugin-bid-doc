"""Extract draft structured-evidence fields from an uploaded supporting file.

The result is deliberately a *draft*.  OCR/text extraction can populate fields
that are explicitly present in the file, but it never establishes authenticity,
validity or ownership.  The caller must let a human check the prefilled form
before saving the structured record.
"""

from __future__ import annotations

import re
import uuid
import zipfile
import hashlib
from html.parser import HTMLParser
from xml.etree import ElementTree as ET
from pathlib import Path

from .config import settings
from .evidence import (
    CERT_REQUIRED, CONTRACT_REQUIRED, EMPLOYEE_REQUIRED, INVOICE_REQUIRED,
    IP_REQUIRED, KINDS, PATENT_REQUIRED, PRODUCT_REQUIRED, QUALIFICATION_REQUIRED,
    _clean_rich_html,
)
from .ingest import UPLOAD_SUFFIXES, _convert_legacy_doc, parse_file
from .util import sha256_file


_REQ = {
    "personnel": CERT_REQUIRED, "contract": CONTRACT_REQUIRED,
    "invoice": INVOICE_REQUIRED, "ip": IP_REQUIRED, "patent": PATENT_REQUIRED,
    "product": PRODUCT_REQUIRED,
    "qualification": QUALIFICATION_REQUIRED, "employee": EMPLOYEE_REQUIRED,
}
_FIELD_LABEL = {
    "name": "名称", "certName": "证书名称",
    "certNo": "证书编号", "level": "证书等级", "major": "专业或方向",
    "issuer": "发证机关", "amount": "金额", "start": "开始日期",
    "end": "结束日期", "status": "履约状态", "direction": "投标对应方向",
    "requirementCode": "对应规范书条款", "contractKey": "对应合同标识",
    "invoiceNo": "发票号码", "date": "开票日期", "regNo": "登记号/专利号",
    "type": "知识产权类型", "category": "产品类别", "model": "型号/版本", "overview": "产品概述",
    "holder": "持证主体", "qualificationType": "证书类型", "scope": "认证业务范围",
    "issueDate": "发证日期", "validUntil": "有效期至", "status": "证书状态",
    "queryUrl": "查询网址", "gender": "性别", "age": "年龄", "education": "学历",
    "degree": "学位", "title": "职称", "workStart": "参加工作时间",
    "workYears": "工作年限", "school": "毕业院校", "graduationDate": "毕业时间",
}
_KIND_NAME_LABEL = {
    "personnel": "姓名", "contract": "合同名称", "invoice": "发票号码",
    "ip": "知识产权名称", "patent": "专利名称", "product": "产品名称",
    "qualification": "材料名称", "employee": "姓名",
}
_DATE = r"((?:19|20)\d{2})\s*年?\s*[./\-]?\s*(\d{1,2})\s*月?\s*[./\-]?\s*(\d{1,2})\s*日?"
_MONEY = r"[¥￥]?\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(亿元|亿|万元|万|元)?"
_CERT_NAMES = (
    "信息系统项目管理师", "系统架构设计师", "系统分析师", "网络规划设计师",
    "系统规划与管理师", "软件设计师", "网络工程师", "信息安全工程师",
    "系统集成项目管理工程师", "数据库系统工程师", "注册信息安全专业人员",
    "信息安全保障人员认证", "项目管理专业人士", "注册会计师", "高级工程师",
    "一级建造师", "二级建造师", "注册咨询工程师", "PMP", "CISP",
)


def _compact(text: str) -> str:
    return re.sub(r"[ \t\u3000]+", " ", str(text or ""))


def _field(text: str, labels: str, *, max_len: int = 120) -> str:
    match = re.search(r"(?:" + labels + r")\s*[:：]\s*([^\n\r；;。]{1," + str(max_len) + r"})", text, re.I)
    return match.group(1).strip(" ：:，,；;") if match else ""


def _date_iso(match: re.Match | None) -> str:
    if not match:
        return ""
    year, month, day = match.groups()[:3]
    return f"{year}-{int(month):02d}-{int(day):02d}"


def _date_field(text: str, labels: str) -> str:
    match = re.search(r"(?:" + labels + r")[：:\s]{0,3}\s*" + _DATE, text)
    return _date_iso(match)


def _money_field(text: str, labels: str) -> str:
    match = re.search(r"(?:" + labels + r")[^0-9¥￥]{0,16}" + _MONEY, text)
    if not match:
        return ""
    number, unit = match.group(1).replace(",", ""), match.group(2) or "元"
    if unit in {"亿", "亿元"}:
        unit = "亿元"
    return number + unit


def _stem(original_name: str, removals: tuple[str, ...] = ()) -> str:
    stem = Path(original_name or "").stem
    for word in removals:
        stem = stem.replace(word, "")
    return stem.strip(" _-—（）()【】[]")[:160]


def _first_nonempty(*values: str) -> str:
    return next((value for value in values if value), "")


# Aliases are compared after removing whitespace and punctuation, so real
# templates with line breaks, units or ("万元") still map to one field.
_BATCH_FIELDS = {
    "personnel": {
        "name": ("姓名", "持证人", "人员姓名"),
        "certName": ("证书名称", "资格证书", "资格名称", "证书类型", "职称名称"),
        "certNo": ("证书编号", "证书号码", "证书号", "管理号", "注册号", "证件编号"),
        "level": ("证书等级", "等级", "级别", "资格等级", "职称等级"),
        "major": ("专业", "专业方向", "专业类别", "注册专业", "所学专业"),
        "issuer": ("发证机关", "发证机构", "发证单位", "颁发机构", "批准机关"),
    },
    "contract": {
        "recordKey": ("合同编号", "合同标识", "合同编码", "业绩编号"),
        "name": ("项目名称", "合同名称", "工程名称", "业绩项目名称", "业绩名称", "服务项目名称"),
        "amount": ("合同金额", "合同总价", "合同价款", "合同总额", "签约合同价", "合同额",
                   "项目规模", "建设规模", "合同规模", "中标金额", "签约金额"),
        "start": ("开始日期", "签约日期", "签订时间", "签订日期", "合同开始日期", "起始日期",
                  "服务期间年月至年月", "服务期间", "起止时间", "合同期限", "服务期限", "履约期限"),
        "end": ("结束日期", "完成日期", "竣工日期", "合同结束日期", "截止日期"),
        "status": ("履约状态", "完成情况", "履约情况", "状态", "项目目前进度", "目前进度", "项目进度"),
        "direction": ("投标对应方向", "业绩对应方向", "对应方向", "业务方向", "项目类型"),
        "requirementCode": ("对应规范书条款", "对应条款", "规范书条款", "响应条款"),
    },
    "invoice": {
        "contractKey": ("对应合同标识", "合同编号", "合同标识", "合同编号", "项目编号"),
        "invoiceNo": ("发票号码", "发票号", "票据号码", "票据号"),
        "date": ("开票日期", "发票日期", "填开日期", "日期"),
        "amount": ("价税合计", "价税合计小写", "小写金额", "开票金额", "发票金额", "金额"),
    },
    "ip": {
        "name": ("知识产权名称", "软件产品名称", "软件名称", "软件全称", "作品名称", "专利名称", "名称"),
        "regNo": ("著作权登记号", "登记号", "登记证书号", "软件登记号", "专利号", "证书编号", "证书号码"),
        "type": ("知识产权类型", "权利类型", "专利类型", "类型"),
    },
    "patent": {
        "name": ("专利名称", "专利名称全称", "名称"),
        "regNo": ("专利号", "专利登记号", "申请号", "授权号", "证书编号", "证书号"),
        "type": ("专利类型", "知识产权类型", "类型"),
    },
    "product": {
        "name": ("产品名称", "软件名称", "平台名称", "系统名称", "名称"),
        "category": ("涉及专业", "产品类别", "类别", "产品类型", "分类", "专业领域"),
        "overview": ("产品概述", "产品简介", "概述", "简介", "产品描述"),
        "model": ("型号", "规格型号", "型号版本", "版本号", "版本", "版本"),
    },
    "qualification": {
        "name": ("材料名称", "证书名称", "资质证书名称", "资质名称", "名称"),
        "certNo": ("证书文件编号", "证书编号", "证书号码", "证书号", "文件编号", "编号"),
        "holder": ("持证获证主体", "持证主体", "获证主体", "持证单位", "企业名称"),
        "qualificationType": ("材料类型", "证书类型", "资质类型", "材料类别"),
        "level": ("等级依据标准", "资质等级", "证书等级", "等级", "级别"),
        "scope": ("认证业务范围", "业务范围", "认证范围", "资质范围"),
        "issuer": ("发证颁证机构", "发证机关", "发证机构", "颁发机构", "发证单位"),
        "issueDate": ("发证颁证日期", "发证日期", "颁发日期", "颁证日期", "获证日期"),
        "validUntil": ("有效期至", "证书有效期", "有效截止日期", "有效期"),
        "status": ("证书状态", "证书有效性", "状态"),
        "queryUrl": ("查询网址", "验证网址", "查询链接", "核验网址"),
    },
    "employee": {
        "name": ("姓名", "人员姓名"),
        "gender": ("性别",),
        "age": ("年龄",),
        "education": ("学历", "学历层次"),
        "degree": ("学位",),
        "title": ("职称", "技术职称", "专业职称"),
        "certName": ("资格证书", "职业资格", "执业资格证书", "职称证书"),
        "certNo": ("证书编号", "证书号码", "证书号"),
        "workStart": ("参加工作时间", "工作时间", "入职时间"),
        "workYears": ("工作年限", "从业年限"),
        "school": ("毕业院校", "毕业学校", "院校"),
        "major": ("专业", "所学专业", "专业名称"),
        "graduationDate": ("毕业时间", "毕业日期"),
        "issuer": ("发证机关", "发证机构", "颁发机构"),
    },
}
_BATCH_CORE = {
    "personnel": "certName", "contract": "name", "invoice": "invoiceNo",
    "ip": "name", "patent": "name", "product": "name", "qualification": "name", "employee": "name",
}


def _norm_header(value: str) -> str:
    return re.sub(r"[\s\u3000（）()【】\[\]：:/／、.\-_—]", "", str(value or ""))


def _cell_text(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")
    return re.sub(r"\s+", " ", str(value)).strip()


def _date_value(value: str) -> str:
    match = re.search(_DATE, str(value or ""))
    return _date_iso(match) if match else str(value or "").strip()


def _month_value(value: str) -> str:
    match = re.search(r"((?:19|20)\d{2})\s*[年./-]\s*(\d{1,2})", str(value or ""))
    if not match:
        return str(value or "").strip()
    return f"{match.group(1)}-{int(match.group(2)):02d}"


def _unique_parts(value: str) -> str:
    parts = [part.strip() for part in re.split(r"[；;]", str(value or "")) if part.strip()]
    return "；".join(dict.fromkeys(parts))


def _period_values(value: str) -> tuple[str, str]:
    """Split common Chinese service-period cells into start/end draft dates.

    Real performance forms commonly write ``2025.6-2025.12`` or
    ``2025-06-01至2025-12-31``.  Month-only ranges stay month precision; they
    are never padded to an invented day.
    """
    text = str(value or "").strip()
    match = re.search(
        r"((?:19|20)\d{2})\s*[年./-]\s*(\d{1,2})\s*月?"
        r"(?:\s*[./-]\s*(\d{1,2})\s*日?)?"
        r"\s*(?:至|到|—|–|~|～|-)\s*"
        r"((?:19|20)\d{2})\s*[年./-]\s*(\d{1,2})\s*月?"
        r"(?:\s*[./-]\s*(\d{1,2})\s*日?)?",
        text,
    )
    if match:
        y1, m1, d1, y2, m2, d2 = match.groups()
        start = f"{y1}-{int(m1):02d}" + (f"-{int(d1):02d}" if d1 else "")
        end = f"{y2}-{int(m2):02d}" + (f"-{int(d2):02d}" if d2 else "")
        return start, end
    return _date_value(text), ""


def _match_header(row: list[str], kind: str) -> dict:
    mapping = {}
    for col, value in enumerate(row):
        normalized = _norm_header(value)
        if not normalized:
            continue
        for field, aliases in _BATCH_FIELDS.get(kind, {}).items():
            if field in mapping:
                continue
            if any(normalized == _norm_header(alias) or (len(_norm_header(alias)) >= 3 and normalized.startswith(_norm_header(alias))) for alias in aliases):
                mapping[field] = col
                break
    return mapping


def _looks_like_label_value_row(row: list[str], mapping: dict, kind: str) -> bool:
    """Reject a vertical form's first data row as if it were a column header.

    A form row such as 姓名/康成/性别/男/年龄/37 maps its labels just like a
    header row, but every mapped label is followed by a short value.  Treating
    it as a header turns the next row's labels (学历…) into a fake person.
    """
    if len(mapping) < 2 or "name" not in mapping:
        return False
    aliases = {
        _norm_header(alias)
        for names in _BATCH_FIELDS.get(kind, {}).values()
        for alias in names
    }
    hits = 0
    for col in mapping.values():
        if col + 1 >= len(row):
            continue
        value = str(row[col + 1] or "").strip()
        normalized = _norm_header(value)
        if not value or normalized in aliases:
            continue
        if len(value) <= 2 or re.fullmatch(r"[\d./%年月日\s-]+", value):
            hits += 1
    return hits >= max(2, len(mapping) - 1)


def _row_record(kind: str, row: list[str], mapping: dict, *, sheet: str, row_no: int) -> dict | None:
    fields = {}
    for field, col in mapping.items():
        value = _cell_text(row[col]) if col < len(row) else ""
        if not value or value in {"-", "—", "/", "无"}:
            continue
        if kind == "contract" and field == "status":
            # A status column often says "详见合同"; only explicit completion
            # values are copied into a structured draft.
            if not any(word in value for word in ("完成", "验收", "履行", "实施", "在建", "进行", "终止")):
                continue
        if kind == "contract" and field == "start":
            start, end = _period_values(value)
            if start:
                fields["start"] = start
            if end:
                fields["end"] = end
            continue
        if field in {"start", "end", "date"}:
            value = _date_value(value)
        if kind == "employee" and field == "graduationDate":
            value = _month_value(value)
        if kind == "employee" and field in {"education", "school", "major", "degree"}:
            # The recognition workbook often repeats a merged value twice
            # (e.g. “本科；本科(理学学士)”).  Keep each distinct reading once
            # rather than showing duplicated text in the draft form.
            value = _unique_parts(value)
        if kind == "qualification" and field in {"issueDate", "validUntil"}:
            # Keep annotations such as “长期” rather than turning them into a
            # fabricated expiry date; complete dates are normalised.
            if re.search(_DATE, value):
                value = _date_value(value)
        fields[field] = value
    return _finalize_record(kind, fields, sheet=sheet, row_no=row_no)


def _finalize_record(kind: str, fields: dict, *, sheet: str, row_no: int) -> dict | None:
    core = _BATCH_CORE.get(kind)
    if not fields.get(core):
        return None
    if kind == "ip" and not str(fields.get("type") or "").strip():
        fields["type"] = "计算机软件著作权"
    record_key_map = {
        "personnel": "|".join(v for v in (fields.get("name", ""), fields.get("certNo", "")) if v),
        "contract": fields.get("recordKey") or fields.get("name", ""),
        "invoice": fields.get("invoiceNo", ""),
        "ip": fields.get("regNo") or fields.get("name", ""),
        "patent": fields.get("regNo") or fields.get("name", ""),
        "product": fields.get("name", ""),
        "qualification": "|".join(v for v in (fields.get("certNo", ""), fields.get("name", "")) if v),
        "employee": fields.get("name", ""),
    }
    record_key = record_key_map.get(kind, "")[:240]
    payload = {k: v for k, v in fields.items() if v}
    required = _REQ[kind]
    missing = [field for field in required if not str(payload.get(field) or "").strip()]
    def label(field):
        return _KIND_NAME_LABEL[kind] if field == "name" and kind == "personnel" else _FIELD_LABEL.get(field, field)
    warnings = []
    if missing:
        warnings.append("该行缺少必填字段：" + "、".join(label(f) for f in missing) + "；核对原件并补齐后方可登记。")
    if sheet:
        warnings.append(f"来源：{sheet} 第 {row_no} 行；属于文件解析草稿，不是事实认定。")
    return {"recordKey": record_key, "fields": payload, "missing": missing, "warnings": warnings,
            "sheet": sheet, "rowNo": row_no, "ready": not missing}


def _parse_matrix(kind: str, rows: list[list[str]], sheet: str) -> list[dict]:
    best = (0, -1, {})
    for idx, row in enumerate(rows[:30]):
        mapping = _match_header(row, kind)
        if _looks_like_label_value_row(row, mapping, kind):
            continue
        if len(mapping) > best[0]:
            best = (len(mapping), idx, mapping)
    score, header_idx, mapping = best
    if score < 2 or header_idx < 0 or _BATCH_CORE.get(kind) not in mapping:
        return []
    result = []
    for offset, row in enumerate(rows[header_idx + 1:], start=2):
        # Spreadsheet row number is passed accurately by the caller only when
        # rows are contiguous from row 1; callers prepend header rows with
        # placeholders so the reported number stays useful for correction.
        rec = _row_record(kind, row, mapping, sheet=sheet, row_no=header_idx + offset)
        if rec:
            result.append(rec)
    return result


def _xlsx_records(path: Path, kind: str) -> list[dict]:
    from openpyxl import load_workbook
    wb = load_workbook(str(path), read_only=True, data_only=True)
    best = []
    roster = []
    non_roster = ("学历", "学位", "项目", "业绩", "合同", "社保", "劳动", "证书", "投标", "其他")
    try:
        for ws in wb.worksheets:
            if kind == "employee" and any(marker in str(ws.title) for marker in non_roster):
                continue
            table = [[("" if c is None else _cell_text(c)) for c in row] for row in ws.iter_rows(values_only=True)]
            records = _parse_matrix(kind, table, ws.title)
            if kind == "employee":
                roster.extend(records)
            if len(records) > len(best):
                best = records
    finally:
        wb.close()
    if kind == "employee":
        # A personnel workbook such as the real “主要人员汇总表（总）.xls”
        # stores each branch in its own worksheet.  Merge roster sheets by
        # person instead of taking only the largest single sheet.
        merged = {}
        for rec in roster:
            key = rec.get("recordKey") or ""
            if not key:
                continue
            current = merged.get(key)
            if current is None or len(rec.get("fields") or {}) > len(current.get("fields") or {}):
                merged[key] = rec
        return list(merged.values())
    return best


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _w_text(element) -> str:
    parts: list[str] = []
    for node in element.iter():
        if node.tag == _W + "t":
            parts.append(node.text or "")
        elif node.tag in {_W + "br", _W + "cr"}:
            parts.append("\n")
        elif node.tag == _W + "tab":
            parts.append("\t")
    return "".join(parts)


def _normalize_extracted_lines(value: str) -> str:
    lines = []
    for line in value.replace("\r", "\n").split("\n"):
        clean = re.sub(r"[ \t\u3000]+", " ", line).strip()
        if clean:
            lines.append(clean)
    return "\n".join(lines)


def _docx_lightweight(path: Path) -> tuple[list[list[list[str]]], list[str]]:
    """Read only word/document.xml for structured intake.

    The normal source-ingest path embeds every image in base64 HTML, which is
    appropriate for the read-only rich-text viewer but far too heavy for a
    large personnel form or a multi-MB certificate workbook exported as Word.
    Here only paragraph text and plain table cells are needed; images stay in
    the original evidence file and are registered separately.
    """
    try:
        with zipfile.ZipFile(path) as archive:
            member = archive.read("word/document.xml")
        root = ET.fromstring(member)
    except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError) as exc:
        raise ValueError("Word 文件结构无法读取或已损坏") from exc
    body = root.find(_W + "body")
    if body is None:
        raise ValueError("Word 文件中未找到正文")
    tables: list[list[list[str]]] = []
    paragraphs: list[str] = []
    def _child_val(node, tag):
        child = node.find(_W + tag) if node is not None else None
        return child.get(_W + "val") if child is not None else None

    for child in list(body):
        if child.tag == _W + "p":
            text = _normalize_extracted_lines(_w_text(child))
            if text:
                paragraphs.append(text)
        elif child.tag == _W + "tbl":
            rows: list[list[str]] = []
            previous_row: list[str] = []
            for tr in child.findall(_W + "tr"):
                row: list[str] = []
                for tc in tr.findall(_W + "tc"):
                    cell_lines = []
                    for p in tc.findall(_W + "p"):
                        value = _normalize_extracted_lines(_w_text(p))
                        if value:
                            cell_lines.append(value)
                    value = "\n".join(cell_lines)
                    tc_pr = tc.find(_W + "tcPr")
                    grid_span = _child_val(tc_pr, "gridSpan")
                    try:
                        span = max(1, min(32, int(grid_span or "1")))
                    except ValueError:
                        span = 1
                    v_merge = _child_val(tc_pr, "vMerge")
                    if v_merge == "continue":
                        # Word stores vertically merged cells only on the first
                        # row; continuation cells are physically empty.  Keep
                        # the logical grid so values such as 涉及专业 carry down
                        # to every product/person they cover.
                        inherited = [
                            previous_row[col] if col < len(previous_row) else ""
                            for col in range(len(row), len(row) + span)
                        ]
                        row.extend(inherited)
                    else:
                        row.extend([value] * span)
                if row and any(row):
                    width = max(len(row), len(previous_row))
                    row.extend([""] * (width - len(row)))
                    rows.append(row)
                    previous_row = row
            if rows:
                tables.append(rows)
    return tables, paragraphs


def _employee_form_record(kind: str, rows: list[list[str]]) -> dict | None:
    """Read one vertically arranged personnel form into one employee draft.

    Real “人员信息” forms repeat merged cells and place label/value pairs next
    to each other.  They are not horizontal rosters, so plain table-header
    matching cannot read them.
    """
    aliases = {}
    for field, names in _BATCH_FIELDS.get(kind, {}).items():
        for alias in names:
            aliases[_norm_header(alias)] = field
    fields = {}
    for row in rows[:20]:
        cells = []
        for cell in row:
            value = _cell_text(cell)
            if cells and value == cells[-1]:
                continue
            cells.append(value)
        for idx in range(len(cells) - 1):
            field = aliases.get(_norm_header(cells[idx]))
            value = cells[idx + 1].strip()
            if field and field not in fields and value and value not in {"-", "—", "/", "无"}:
                fields[field] = value
    if len(fields) < 3 or not fields.get("name"):
        return None
    return _finalize_record(kind, fields, sheet="Word 表单", row_no=1)


def _word_batch_records(tables: list[list[list[str]]], kind: str) -> list[dict]:
    rows = []
    for index, matrix in enumerate(tables, 1):
        parsed = _parse_matrix(kind, matrix, f"文档表格 {index}")
        rows.extend(parsed)
        if kind == "employee" and not parsed:
            rec = _employee_form_record(kind, matrix)
            if rec:
                rec["sheet"] = f"文档表格 {index}"
                rows.append(rec)
    if kind == "employee":
        merged = {}
        for rec in rows:
            key = rec.get("recordKey") or ""
            if key and key not in merged:
                merged[key] = rec
        return list(merged.values())
    # Contract tables may repeat a title row or a footer; keep each distinct
    # record key once, preferring the first occurrence carrying more fields.
    merged = {}
    for rec in rows:
        key = rec.get("recordKey") or ""
        if not key:
            continue
        current = merged.get(key)
        if current is None or len(rec.get("fields") or {}) > len(current.get("fields") or {}):
            merged[key] = rec
    return list(merged.values())


def _text_records(text: str, kind: str) -> list[dict]:
    # Documents assembled from many certificates often concatenate several
    # labels in one paragraph.  Split before the leading record field.
    lead = {"personnel": r"姓\s*名|持证人", "contract": r"合同名称|项目名称|工程名称",
            "invoice": r"发票号码|发票号", "ip": r"软件产品名称|软件名称|专利名称|作品名称|知识产权名称",
            "patent": r"专利名称|专利号",
            "product": r"产品名称|软件名称|平台名称|系统名称"}.get(kind)
    if not lead:
        return []
    marks = list(re.finditer(r"(?m)^\s*(?:" + lead + r")\s*[:：]", text))
    parts = []
    if marks:
        for i, mark in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
            parts.append(text[mark.start():end])
    if len(parts) < 2:
        return []
    rows = []
    for i, part in enumerate(parts, 1):
        payload, key = infer_evidence_fields(kind, part, "")
        if not payload.get(_BATCH_CORE.get(kind, "")):
            continue
        required = _REQ[kind]
        missing = [f for f in required if not str(payload.get(f) or "").strip()]
        rows.append({"recordKey": key, "fields": payload, "missing": missing,
                     "warnings": ["来源：正文记录段 " + str(i) + "；解析仅为草稿。"], "ready": not missing})
    return rows


def _file_batch_records(path: Path, blocks: list[dict], text: str, kind: str) -> list[dict]:
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        rows = _xlsx_records(path, kind)
    elif path.suffix.lower() == ".xls":
        from .ingest import _convert_legacy_xls
        converted, temporary = _convert_legacy_xls(path)
        try:
            rows = _xlsx_records(converted, kind)
        finally:
            temporary.cleanup()
    else:
        rows = []
        for block in blocks:
            if block.get("block_type") != "table":
                continue
            matrix = [[c.strip() for c in str(line).split("|")] for line in str(block.get("content") or "").splitlines() if line.strip()]
            rows.extend(_parse_matrix(kind, matrix, "文档表格"))
    return rows if len(rows) >= 2 else _text_records(text, kind)


def infer_evidence_fields(kind: str, text: str, original_name: str = "") -> tuple[dict, str]:
    """Return deterministic draft fields and a generated default record key."""
    text = _compact(text)
    payload: dict[str, str] = {}
    if kind == "personnel":
        payload["name"] = _field(text, r"姓\s*名|持证人|姓名")
        cert_name = _field(text, r"证书名称|资格名称|职业资格|证书类型")
        if not cert_name:
            cert_name = next((name for name in _CERT_NAMES if name.lower() in text.lower()), "")
        payload["certName"] = cert_name
        payload["certNo"] = _field(text, r"证书编号|证书号码|证书号|管理号|证件编号|证号", max_len=80)
        payload["level"] = _field(text, r"证书等级|资格等级|级别|等级", max_len=30)
        payload["major"] = _field(text, r"专业或方向|专业方向|专业类别|专业")
        payload["issuer"] = _field(text, r"发证机关|发证单位|发证机构|颁发单位|颁发机构|发证部门")
        key = "|".join(v for v in (payload["name"], payload["certNo"]) if v)
    elif kind == "contract":
        payload["name"] = _first_nonempty(
            _field(text, r"项目名称|合同名称|工程名称|业绩项目名称|业绩名称|服务项目名称"),
            _stem(original_name, ("合同", "业绩合同", "主合同", "扫描件")),
        )
        payload["amount"] = _money_field(text, r"合同金额|合同总价|合同价款|合同总额|签约合同价|合同额|总金额|总价")
        range_match = re.search(
            r"(?:合同期限|服务期限|履行期限|合同起止日期|履约期限|工期)[^。\n]{0,15}?"
            r"(?:自|从)?\s*" + _DATE + r"\s*(?:起)?\s*(?:至|到|-|—|~|～)\s*" + _DATE,
            text,
        )
        if range_match:
            # The first three captures are the start date; the last three are
            # the end date.  The date groups are already normalised below.
            groups = range_match.groups()
            if len(groups) >= 6:
                payload["start"] = f"{groups[0]}-{int(groups[1]):02d}-{int(groups[2]):02d}"
                payload["end"] = f"{groups[3]}-{int(groups[4]):02d}-{int(groups[5]):02d}"
        payload["start"] = _first_nonempty(payload.get("start", ""), _date_field(text, r"开始日期|生效日期|签订日期|合同起始日期"))
        payload["end"] = _first_nonempty(payload.get("end", ""), _date_field(text, r"完成日期|结束日期|竣工日期|合同结束日期"))
        for value in ("已验收", "验收合格", "履约完成", "已完成", "正在履行", "履行中"):
            if value in text:
                payload["status"] = value
                break
        payload["direction"] = _field(text, r"投标对应方向|业绩对应方向|对应方向")
        payload["requirementCode"] = _field(text, r"对应规范书条款|对应条款|规范书条款")
        key = payload.get("name", "")
    elif kind == "invoice":
        payload["contractKey"] = _field(text, r"对应合同标识|合同标识|合同编号")
        payload["invoiceNo"] = _field(text, r"发票号码|发票号|票据号码|票据号", max_len=50)
        payload["date"] = _date_field(text, r"开票日期|发票日期|填开日期")
        if not payload["date"]:
            payload["date"] = _date_iso(re.search(_DATE, text))
        payload["amount"] = _money_field(text, r"价税合计\s*[（(]小写[)）]|价税合计|小写金额|合计金额|开票金额|金额")
        key = payload.get("invoiceNo", "")
    elif kind in {"ip", "patent"}:
        payload["name"] = _first_nonempty(
            _field(text, r"专利名称|软件产品名称|软件名称|软件全称|作品名称|知识产权名称|名称"),
            _stem(original_name, ("计算机软件著作权登记证书", "软件著作权登记证书", "软件著作权", "软著", "证书", "登记证")),
        )
        payload["regNo"] = _field(text, r"著作权登记号|登记号|登记证书号|软件登记号|专利申请号|专利号|申请号|授权号|证书号码|证书号", max_len=60)
        if "计算机软件著作权" in text:
            payload["type"] = "计算机软件著作权"
        elif "实用新型" in text:
            payload["type"] = "实用新型专利"
        elif "外观设计" in text:
            payload["type"] = "外观设计专利"
        elif "发明专利" in text or "专利证书" in text:
            payload["type"] = "发明专利"
        elif "软件著作权" in text:
            payload["type"] = "软件著作权"
        elif kind == "patent":
            payload["type"] = _field(text, r"专利类型|知识产权类型|权利类型", max_len=40)
        else:
            payload["type"] = _field(text, r"知识产权类型|权利类型|专利类型")
        key = payload.get("regNo") or payload.get("name", "")
    elif kind == "product":
        payload["name"] = _first_nonempty(
            _field(text, r"产品名称|软件名称|平台名称|系统名称|名称"),
            _stem(original_name, ("产品", "软件", "自主产品", "证明", "检测报告")),
        )
        payload["category"] = _field(text, r"产品类别|类别|产品类型")
        payload["model"] = _field(text, r"型号/版本|型号|规格型号|版本号|版本", max_len=80)
        key = payload.get("name", "")
    elif kind == "qualification":
        payload["name"] = _first_nonempty(
            _field(text, r"材料名称|证书名称|资质证书名称|资质名称|名称", max_len=160),
            _stem(original_name, ("资质证书", "证书汇总", "企业资质", "汇总", "基础表")),
        )
        payload["certNo"] = _field(text, r"证书文件编号|证书编号|证书号码|证书号|文件编号", max_len=100)
        payload["holder"] = _field(text, r"持证或获证主体|持证获证主体|持证主体|获证主体|企业名称")
        payload["qualificationType"] = _field(text, r"材料类型|证书类型|资质类型|证书类别", max_len=80)
        payload["level"] = _field(text, r"等级依据标准|资质等级|证书等级|等级", max_len=80)
        payload["scope"] = _field(text, r"认证业务范围|业务范围|认证范围|资质范围")
        payload["issuer"] = _field(text, r"发证颁证机构|发证机关|发证机构|颁发机构|发证单位")
        payload["issueDate"] = _date_field(text, r"发证颁证日期|发证日期|颁发日期|颁证日期")
        payload["validUntil"] = _date_field(text, r"有效期至|证书有效期|有效截止日期")
        payload["queryUrl"] = _field(text, r"查询网址|验证网址|查询链接|核验网址", max_len=300)
        key = "|".join(v for v in (payload["certNo"], payload["name"]) if v)
    elif kind == "employee":
        payload["name"] = _field(text, r"人员姓名|姓名", max_len=80)
        payload["gender"] = _field(text, r"性别", max_len=12)
        payload["age"] = _field(text, r"年龄", max_len=12)
        payload["education"] = _field(text, r"学历层次|学历", max_len=40)
        payload["degree"] = _field(text, r"学位", max_len=40)
        payload["title"] = _field(text, r"技术职称|专业职称|职称", max_len=80)
        payload["workStart"] = _field(text, r"参加工作时间|工作时间|入职时间", max_len=40)
        payload["workYears"] = _field(text, r"工作年限|从业年限", max_len=40)
        payload["school"] = _field(text, r"毕业院校|毕业学校|院校", max_len=160)
        payload["major"] = _field(text, r"所学专业|专业名称|专业", max_len=120)
        payload["graduationDate"] = _field(text, r"毕业时间|毕业日期", max_len=40)
        key = payload.get("name", "")
    payload = {key_: value for key_, value in payload.items() if value}
    return payload, key[:240]


def _rich_draft_dir():
    root = (settings.data_root / "drafts" / "evidence-rich").resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _write_rich_draft(markup: str) -> str:
    token = uuid.uuid4().hex
    (_rich_draft_dir() / f"{token}.html").write_text(str(markup or ""), encoding="utf-8")
    return token


def _rich_draft_path(token: str):
    value = str(token or "").strip()
    if not re.fullmatch(r"[a-f0-9]{32}", value):
        raise ValueError("图文原件链接无效，请重新解析")
    return _rich_draft_dir() / f"{value}.html"


def read_rich_draft(token: str) -> str:
    path = _rich_draft_path(token)
    if not path.is_file():
        raise ValueError("图文原件草稿已过期或不存在，请重新解析该文件")
    return path.read_text(encoding="utf-8")


def consume_rich_draft(token: str) -> None:
    try:
        _rich_draft_path(token).unlink(missing_ok=True)
    except (OSError, ValueError):
        pass


def _docx_record_start(kind: str, prev: dict, nxt: dict) -> bool:
    """Return True when the boundary between prev and nxt begins a record."""
    if not prev or not nxt or prev.get("blockType") != "paragraph":
        return False
    title = re.sub(r"\s+", " ", str(prev.get("content") or "")).strip()
    if kind == "employee":
        # In 模板-人员信息-全部 each person is a bold/plain name line followed
        # immediately by their summary table (姓名 | 性别 | ...), then all of
        # their certificates, contracts and project photos.
        if nxt.get("blockType") != "table":
            return False
        if not re.fullmatch(r"[\u3400-\u9fffA-Za-z·•().（）\-]{2,32}", title):
            return False
        table_head = str(nxt.get("content") or "")[:400]
        return "姓名" in table_head and ("性别" in table_head or "年龄" in table_head or "学历" in table_head)
    if kind == "contract":
        # In 近年完成的类似项目情况表 each project title is followed by a
        # tiny paragraph exactly named 合同 (or 合同协议书); certificate page
        # images remain inside the same record until the next project title.
        if nxt.get("blockType") != "paragraph":
            return False
        if not title or len(title) > 100 or not re.search(r"[\u4e00-\u9fff]", title):
            return False
        follow = re.sub(r"\s+", "", str(nxt.get("content") or "")).strip("：:。")
        labels = {"合同", "合同文件", "合同协议书", "合同及发票", "业绩合同", "合同/协议"}
        return follow in labels and title not in labels
    if kind in {"ip", "patent"}:
        # In 软件著作权登记 / 专利证书 each certificate title (or patent name)
        # is immediately followed by its own image paragraph.  Cover titles
        # and the shared page heading are not records; the preceding summary
        # table is the authoritative field source.
        if nxt.get("blockType") != "paragraph" or int(nxt.get("imageCount") or 0) < 1:
            return False
        if not title or len(title) > 180 or title == "【原文配图】" or not re.search(r"[\u4e00-\u9fff]", title):
            return False
        cover_titles = {
            "专利证书", "发明专利证书", "实用新型专利证书", "外观设计专利证书",
            "软件著作权登记", "软件著作权登记证书", "计算机软件著作权登记证书",
        }
        return title not in cover_titles
    return False


def _iter_docx_record_segments(path: Path, kind: str):
    """Yield one rich-text snapshot + plain text per person/project record.

    The iterator keeps only the current record in memory.  The caller stores
    each rich snapshot as a standalone draft token so a 355MB personnel book
    does not need to cross MySQL/HTTP in one JSON value.
    """
    from .previews import iter_docx_rich_blocks
    iterator = iter_docx_rich_blocks(path)
    prev = next(iterator, None)
    active = False
    parts: list[str] = []
    texts: list[str] = []
    title = ""
    images = 0
    where = None
    while prev is not None:
        nxt = next(iterator, None)
        if nxt is not None and _docx_record_start(kind, prev, nxt):
            if active and parts:
                yield {"title": title or "未命名记录", "html": "".join(parts),
                       "text": "\n".join(texts), "images": images, "headingNo": where}
            active = True
            title = re.sub(r"\s+", " ", str(prev.get("content") or "")).strip()[:240]
            parts, texts, images = [], [], 0
            where = prev.get("clauseNo") or prev.get("headingText")
        if active:
            parts.append(str(prev.get("richHtml") or ""))
            plain = str(prev.get("content") or "").strip()
            if plain and plain != "【原文配图】":
                texts.append(plain)
            images += int(prev.get("imageCount") or 0)
        prev = nxt
    if active and parts:
        yield {"title": title or "未命名记录", "html": "".join(parts),
               "text": "\n".join(texts), "images": images, "headingNo": where}


def parse_evidence_upload(upload, kind: str) -> dict:
    """Parse a supporting file to draft values; nothing is persisted by this call."""
    if kind not in KINDS:
        raise ValueError("证据类型只支持：" + "、".join(KINDS))
    original_name = str(getattr(upload, "filename", "") or "").strip()[:500]
    if not original_name:
        raise ValueError("请选择待解析的证明文件")
    suffix = Path(original_name).suffix.lower()
    if suffix not in UPLOAD_SUFFIXES:
        raise ValueError("仅支持 DOCX、DOC、PDF、电子表格、图片和文本文件")
    tmp_root = settings.data_root / "tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    temporary = tmp_root / f"evidence-parse-{uuid.uuid4().hex}{suffix}"
    try:
        upload.save(temporary)
        meta = {"parser": "text", "ocrPages": []}
        rich_parts: list[str] = []
        rich_chars = 0
        rich_limit = 6_000_000

        def collect_rich(parts):
            nonlocal rich_chars
            for part in parts:
                markup = str(part or "")
                if not markup.strip():
                    continue
                if rich_chars + len(markup) > rich_limit:
                    break
                rich_parts.append(markup)
                rich_chars += len(markup)

        def rich_notice(total):
            if total > len(rich_parts):
                rich_parts.append(
                    f'<p style="color:#8a5a00">原始材料富文本仅展示前 {len(rich_parts)} 个内容块；'
                    '其余内容未进入快照，请以原始文件为准。</p>'
                )

        record_rows: list[dict] = []
        record_mode = kind in {"employee", "contract", "ip", "patent"}
        if suffix in {".docx", ".doc"}:
            # Structured intake needs only paragraphs and cells.  Do not run
            # the image-embedding source-ingest path on a large Word form.
            work_path = temporary
            converted_dir = None
            try:
                if suffix == ".doc":
                    work_path, converted_dir = _convert_legacy_doc(temporary)
                tables, paragraphs = _docx_lightweight(work_path)
                if record_mode:
                    # Each person/project becomes one record with its own
                    # original-format snapshot (pages, certificates, photos).
                    # Summary tables parsed by _word_batch_records are the
                    # authoritative field source; rich snapshots supply the
                    # complete original pages that belong to that record.
                    table_drafts = _word_batch_records(tables, kind)
                    seen_rich = set()
                    for segment in _iter_docx_record_segments(work_path, kind):
                        markup = segment["html"]
                        if not markup:
                            continue
                        rich_hash = hashlib.sha256(markup.encode("utf-8")).hexdigest()
                        if rich_hash in seen_rich:
                            # The real reference template repeats five project
                            # sections at the end.  They are the same person/
                            # project record and must not be saved twice.
                            continue
                        seen_rich.add(rich_hash)
                        index = len(record_rows)
                        borrowed = table_drafts[index] if index < len(table_drafts) else None
                        if borrowed:
                            s_fields = dict(borrowed.get("fields") or {})
                            if kind in {"employee", "contract"}:
                                s_fields["name"] = segment["title"]
                            s_missing = [field for field in _REQ[kind] if not str(s_fields.get(field) or "").strip()]
                            s_key = str(s_fields.get("recordKey") or s_fields.get("name") or borrowed.get("recordKey") or "")[:240]
                        else:
                            s_fields, _unused = infer_evidence_fields(kind, segment["text"], original_name)
                            if kind in {"employee", "contract"}:
                                s_fields["name"] = segment["title"]
                            s_key = str(s_fields.get("name") or segment["title"])[:240]
                            s_missing = [field for field in _REQ[kind] if not str(s_fields.get(field) or "").strip()]
                        token = _write_rich_draft(markup)
                        record_rows.append({
                            "recordKey": s_key, "fields": s_fields, "missing": s_missing,
                            "warnings": [], "ready": not s_missing, "sheet": None, "rowNo": index + 1,
                            "richToken": token, "richName": segment["title"],
                            "richChars": len(markup), "richImageCount": segment["images"],
                        })
                else:
                    try:
                        from .previews import _docx_preview
                        rich_page = _docx_preview(work_path, 0, 200)
                        collect_rich(block.get("richHtml") for block in rich_page.get("blocks") or [])
                        rich_notice(int(rich_page.get("total") or 0))
                    except Exception:
                        # 字段抽取仍可继续；富文本失败要显式告知，不能用普通文本
                        # 冒充原格式预览。
                        rich_parts = []
            finally:
                if converted_dir is not None:
                    converted_dir.cleanup()
            text = "\n".join(
                paragraphs + [" | ".join(cell for cell in row if cell) for table in tables for row in table]
            )
            meta = {"parser": "docx-lightweight", "ocrPages": []}
            batch = _word_batch_records(tables, kind)
            if record_rows:
                batch = record_rows
            if not text.strip():
                raise ValueError("文件中没有可提取的文字，无法生成结构化草稿；请人工核对原件后登记")
            if batch:
                payload = dict(batch[0].get("fields") or {})
                key = str(batch[0].get("recordKey") or "")
            else:
                payload, key = infer_evidence_fields(kind, text, original_name)
        else:
            try:
                blocks, meta = parse_file(temporary)
            except ValueError as exc:
                raise ValueError(f"文件解析失败：{exc}") from exc
            text = "\n\n".join(
                str(block.get("content") or "").strip() for block in blocks
                if str(block.get("content") or "").strip() and block.get("content") != "【原文配图】"
            )
            if not text.strip():
                raise ValueError("文件中没有可提取的文字，无法生成结构化草稿；请人工核对原件后登记")
            payload, key = infer_evidence_fields(kind, text, original_name)
            batch = _file_batch_records(temporary, blocks, text, kind)
            collect_rich(block.get("rich_html") for block in blocks)
            rich_notice(len(blocks))
        required = _REQ[kind]
        missing = [field for field in required if not str(payload.get(field) or "").strip()]
        warnings = []
        if missing:
            def label(field):
                if field == "name":
                    return _KIND_NAME_LABEL[kind]
                return _FIELD_LABEL.get(field, field)
            warnings.append("以下必填字段未能从文件中确定，请查阅原件后手工补齐：" + "、".join(label(field) for field in missing))
        warnings.append("预填内容来自本机文字提取，须逐项对照原件；系统不认定证照有效、合同真实、发票已付款或权属成立。")
        if not batch:
            batch = [{
                "recordKey": key, "fields": payload, "missing": missing,
                "warnings": list(warnings), "ready": not missing, "sheet": None, "rowNo": None,
            }]
        for row in batch:
            if row.get("richToken"):
                row["warnings"] = list(warnings)
        return {
            "kind": kind, "kindLabel": KINDS[kind], "originalName": original_name,
            "recordKey": key, "fields": payload, "extracted": list(payload),
            "missing": missing, "warnings": warnings,
            "rows": batch, "rowCount": len(batch), "readyCount": sum(1 for row in batch if row.get("ready")),
            "textChars": len(text), "textPreview": text[:6000],
            "parser": meta.get("parser") or "text",
            "ocrPages": meta.get("ocrPages") or [],
            "richHtml": "".join(rich_parts),
            "richName": original_name,
            "richSha": sha256_file(temporary),
        }
    finally:
        temporary.unlink(missing_ok=True)


class _PasteHtmlParser(HTMLParser):
    """Collect visible paragraphs and real HTML tables from a rich-text paste."""

    BLOCKS = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[str] = []
        self.tables: list[list[list[str]]] = []
        self._paragraph: list[str] = []
        self._in_table = False
        self._rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def _flush_paragraph(self):
        text = _normalize_extracted_lines("".join(self._paragraph))
        if text:
            self.paragraphs.append(text)
        self._paragraph = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "table":
            self._flush_paragraph()
            self._in_table = True
            self._rows = []
            self._row = None
            self._cell = None
        elif tag == "tr" and self._in_table:
            if self._row and any(self._row):
                self._rows.append(self._row)
            self._row = []
        elif tag in {"td", "th"} and self._in_table:
            self._cell = []
        elif tag == "br":
            if self._cell is not None:
                self._cell.append("\n")
            elif not self._in_table:
                self._paragraph.append("\n")
        elif tag in self.BLOCKS and not self._in_table:
            self._flush_paragraph()
        elif tag == "img" and not self._in_table:
            # Images stay in the rich snapshot; only their alt text is visible
            # to deterministic field extraction (no fake OCR from alt text).
            alt = dict(attrs).get("alt") or ""
            if alt.strip():
                self._paragraph.append(" " + alt.strip() + " ")

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)
        elif not self._in_table:
            self._paragraph.append(data)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in {"td", "th"} and self._cell is not None:
            if self._row is None:
                self._row = []
            self._row.append(_normalize_extracted_lines("".join(self._cell)))
            self._cell = None
        elif tag == "tr" and self._in_table:
            if self._row and any(self._row):
                self._rows.append(self._row)
            self._row = None
        elif tag == "table" and self._in_table:
            if self._row and any(self._row):
                self._rows.append(self._row)
                self._row = None
            if self._rows:
                self.tables.append(self._rows)
            self._rows = []
            self._in_table = False
        elif tag in self.BLOCKS and not self._in_table:
            self._flush_paragraph()

    def close(self):
        super().close()
        if self._row and any(self._row):
            self._rows.append(self._row)
        if self._in_table and self._rows:
            self.tables.append(self._rows)
        self._in_table = False
        self._flush_paragraph()


def parse_evidence_rich(html: str, kind: str, original_name: str = "") -> dict:
    """Draft structured evidence from pasted rich text without persisting it.

    The original rich snapshot is sanitized and preserved for the same record;
    only visible text and table cells feed deterministic field extraction.
    """
    if kind not in KINDS:
        raise ValueError("证据类型只支持：" + "、".join(KINDS))
    cleaned = _clean_rich_html(html)
    if not cleaned.strip():
        raise ValueError("请先粘贴或录入图文表格内容")
    if len(cleaned) > 6_000_000:
        raise ValueError("粘贴内容超过单条富文本快照容量，请拆分后分别登记")
    parser = _PasteHtmlParser()
    parser.feed(cleaned)
    parser.close()
    table_lines = [
        " | ".join(" ".join(cell.split()) for cell in row if cell)
        for table in parser.tables for row in table
    ]
    text = "\n".join(parser.paragraphs + table_lines)
    if not text.strip():
        raise ValueError("粘贴内容中没有可提取的文字或表格；富文本图片仍可登记，请补填表单或另附原件")
    batch = _word_batch_records(parser.tables, kind) if parser.tables else []
    if not batch:
        batch = _text_records(text, kind)
    if batch:
        payload = dict(batch[0].get("fields") or {})
        key = str(batch[0].get("recordKey") or "")
    else:
        payload, key = infer_evidence_fields(kind, text, original_name)
    required = _REQ[kind]
    missing = [field for field in required if not str(payload.get(field) or "").strip()]
    warnings = []
    if missing:
        warnings.append("以下必填字段未能从粘贴内容中确定，请核对原件后手工补齐："
                        + "、".join(_KIND_NAME_LABEL[kind] if field == "name" else _FIELD_LABEL.get(field, field) for field in missing))
    warnings.append("预填内容来自本机粘贴解析，须逐项对照原件；系统不认定证照有效、合同真实、发票已付款或权属成立。")
    if not batch:
        batch = [{
            "recordKey": key, "fields": payload, "missing": missing,
            "warnings": list(warnings), "ready": not missing, "sheet": None, "rowNo": None,
        }]
    return {
        "kind": kind, "kindLabel": KINDS[kind],
        "originalName": original_name or "粘贴的图文材料",
        "recordKey": key, "fields": payload, "extracted": list(payload),
        "missing": missing, "warnings": warnings,
        "rows": batch, "rowCount": len(batch),
        "readyCount": sum(1 for row in batch if row.get("ready")),
        "textChars": len(text), "textPreview": text[:6000],
        "parser": "rich-paste", "ocrPages": [],
        "richHtml": cleaned,
        "richName": original_name or "粘贴的图文材料",
        "richSha": hashlib.sha256(cleaned.encode("utf-8")).hexdigest(),
    }
