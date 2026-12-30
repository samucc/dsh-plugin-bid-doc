"""Deterministic hygiene for blind (暗标) exports.

Blind review requirements are procurement-specific.  This module removes
project/bidder identifiers, document metadata and identifying headers.  It is
a helper, not a certification that a particular procurement's blind rules are
met: the bid manager still reads the buyer's instructions and reviews the PDF.
"""
from __future__ import annotations

import re
from datetime import datetime

ORG_RE = re.compile(r"(?:[\u4e00-\u9fffA-Za-z0-9（）()·]{2,40}?)(?:股份有限公司|有限责任公司|有限公司|集团公司|研究院|设计院|供电公司|电力公司)")
PLACEHOLDERS = {"", "待补充", "—", "-", "无"}


def sanitize_text(text: str, *, names: list[str]) -> tuple[str, int]:
    value = str(text or "")
    count = 0
    candidates = sorted({str(x).strip() for x in names if str(x or "").strip() not in PLACEHOLDERS}, key=len, reverse=True)
    for name in candidates:
        if len(name) >= 3 and name in value:
            count += value.count(name)
            value = value.replace(name, "投标人" if any(x in name for x in ("投标人", "公司", "有限责任公司", "集团")) else "相关方")
    def repl(match):
        nonlocal count
        found = match.group(0)
        if any(found.endswith(x) for x in ("公司法", "公司章程")):
            return found
        count += 1
        return "投标人"
    value = ORG_RE.sub(repl, value)
    return value, count


def scrub_properties(doc) -> None:
    props = doc.core_properties
    # Drop template comment/author parts, not just the visible fields.  The
    # generated body has no tracked changes; clearing these relationships also
    # removes reviewer identities that a template file may carry.
    for r_id, rel in list(doc.part.rels.items()):
        reltype = str(getattr(rel, "reltype", "") or "")
        if reltype.endswith(("/comments", "/commentsExtended", "/commentsIds", "/commentsExtensible", "/people")):
            doc.part.rels.pop(r_id, None)
    props.author = ""
    props.last_modified_by = ""
    props.last_printed_by = ""
    props.comments = ""
    props.category = ""
    props.keywords = ""
    props.subject = ""
    props.title = "技术响应文件"
    props.identifier = ""
    props.content_status = ""
    props.language = ""
    props.version = ""
    props.revision = 1
    props.created = datetime(2000, 1, 1)
    props.modified = datetime(2000, 1, 1)
