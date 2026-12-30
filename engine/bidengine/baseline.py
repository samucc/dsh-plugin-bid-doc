from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation

from .db import event, transaction, utcnow
from .patterns import FACT_PATTERNS
from .util import sha256_bytes


class BaselineBlocked(Exception):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


REQUIRED_KINDS = ("spec", "notice", "procurement")
REQUIRED_LABELS = {"spec": "技术规范书", "notice": "采购公告", "procurement": "采购文件"}

UNCERTAIN_RE = re.compile(r"待补充|待提供|未明确|未确定|待确认|详见", re.I)
FACT_FIELD_LABELS: dict[str, str] = {}
for _field, _label, _pattern in FACT_PATTERNS:
    FACT_FIELD_LABELS[_field] = _label
CRITICAL_FACT_FIELDS = ("projectName", "ownerName", "deadline", "servicePeriod")


def _gap_key(gap: dict) -> str:
    """Stable identity for a manually waived baseline gap.

    Missing facts are keyed by field; an uncertain fact by its immutable row id.
    Database-derived blockers (missing source / parsing failure) are deliberately
    not waivable.
    """
    if gap.get("type") == "missing_fact":
        return "missing_fact:" + str(gap.get("field") or "")
    if gap.get("type") == "uncertain_fact":
        return "uncertain_fact:" + str(gap.get("factId") or "")
    return ""


def _clean_fact(value: str) -> str:
    # In DOCX table rows cells are serialized as "a | b".  A captured value may
    # therefore start or end with a cell separator; it is layout, not a fact.
    value = (value or "").replace("｜", "|")
    value = re.sub(r"[|｜]", " ", value)
    value = re.sub(r"\s+", " ", value).strip(" ：:，,。；;")
    return value[:500]


def _valid_fact(field: str, value: str) -> bool:
    """Reject placeholders and table headers that are not actual values."""
    if len(value) < 2:
        return False
    compact = re.sub(r"[\s：:，,。；;|｜]+", "", value)
    labels = {
        "项目名称", "项目编号", "招标编号", "采购编号", "招标项目编号",
        "分标名称", "分标编号", "包名称", "包号", "采购人", "招标人",
        "采购单位", "招标单位", "采购代理机构", "投标截止时间", "响应截止时间",
        "服务期限", "最高限价", "预算金额",
    }
    if compact in labels:
        return False
    if field == "budget" and "详见" in value:
        return False
    if field in {"projectName", "ownerName"}:
        # A table template row such as "项目名称： | 采购编号：" is a blank
        # form, not the project's name.
        if re.match(r"^(?:项目名称|项目编号|招标编号|采购编号|分标名称|分标编号|包名称|包号)\s*[：:]", value):
            return False
    return True


_PROJECT_TITLE_RE = re.compile(
    r"^(?=.*(?:公司|集团|研究院|设计院))(?=.*20\d{2})(?=.*(?:项目|服务|框架|工程|平台)).{8,120}$"
)
_PROJECT_TITLE_SUFFIX_RE = re.compile(
    r"[\s　]*(?:技术规范书|技术规范|采购文件|采购公告|招标文件)$"
)


def _canonical_project_name(text: str) -> str:
    """Strip a document-type suffix so the actual package/title can be used."""
    cleaned = re.sub(r"\s+", " ", text or "").strip("。；;：: ")
    cleaned = _PROJECT_TITLE_SUFFIX_RE.sub("", cleaned).strip()
    return cleaned[:120]


def _project_name_from_spec(blocks: list[dict]) -> dict | None:
    """Use an early cover line when the spec omits a "项目名称：" label.

    The fallback is intentionally narrow: a technical spec cover in the real
    procurement format often repeats the package name on its own line (for
    example "某公司2026年数据服务类框架") without any field label.
    """
    for block in blocks[:12]:
        text = re.sub(r"\s+", " ", block.get("content") or "").strip()
        if not text or len(text) > 120 or any(ch in text for ch in "：:|｜，。；;"):
            continue
        candidate = _canonical_project_name(text)
        if "采购文件" in candidate or "采购公告" in candidate:
            continue
        if _PROJECT_TITLE_RE.fullmatch(candidate):
            return {**block, "_title": candidate}
    return None


_SERVICE_PERIOD_HEADING_RE = re.compile(
    r"^(?:计划)?(?:服务|合同履行)(?:期限|工期|周期|期)(?:安排|要求)?$"
)
_SERVICE_PERIOD_VALUE_RE = re.compile(
    r"(?:\d{4}\s*年|\d{4}\s*[-/.]\s*\d{1,2}|\d+\s*(?:个月|月份|个月|年|月|日|天)"
    r"|合同签订|自.{1,24}起)"
)


def _service_period_from_heading(blocks: list[dict]) -> tuple[dict, str] | None:
    """Read the paragraph directly below an explicit period heading.

    Some real technical specifications express the period as a heading
    ("2.4 计划服务工期") followed by a plain paragraph ("2027年1月-2027年12月。")
    rather than as a labelled line.  Only the immediately following plain
    paragraph is eligible, and only when it contains a date or duration; a
    following obligation paragraph is not a service period.
    """
    for index, block in enumerate(blocks[:-1]):
        if block.get("block_type") != "paragraph":
            continue
        heading = _clean_fact(block.get("heading_text") or block.get("content") or "")
        heading = re.sub(r"^[\d.、．\s]+", "", heading).strip(" ：:。；;")
        if not _SERVICE_PERIOD_HEADING_RE.fullmatch(heading):
            continue
        following = blocks[index + 1]
        if (
            following.get("block_type") != "paragraph"
            or following.get("heading_level")
            or not (following.get("content") or "").strip()
        ):
            continue
        value = _clean_fact(following.get("content") or "")
        if (
            len(value) > 240
            or not _valid_fact("servicePeriod", value)
            or not _SERVICE_PERIOD_VALUE_RE.search(value)
        ):
            continue
        return following, value
    return None


def extract_facts_for_source(conn, project_id: int, source_id: int) -> int:
    """Extract traceable facts from one parsed source; never overwrite earlier values."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT b.id,b.content,b.page_no,b.clause_no,b.block_type,b.heading_level,"
            "b.heading_text,s.kind,s.original_name "
            "FROM bp_source_blocks b JOIN bp_sources s ON s.id=b.source_id "
            "WHERE b.project_id=%s AND b.source_id=%s ORDER BY b.ordinal",
            (project_id, source_id),
        )
        blocks = cur.fetchall()
        created = 0
        now = utcnow()
        for block in blocks:
            text = block.get("content") or ""
            for field, label, pattern in FACT_PATTERNS:
                for match in pattern.finditer(text):
                    value = _clean_fact(match.group(1))
                    if not _valid_fact(field, value):
                        continue
                    digest = sha256_bytes(value.encode("utf-8"))
                    cur.execute(
                        "INSERT IGNORE INTO bp_facts"
                        "(project_id,source_block_id,field,label,value,value_hash,quote,source_page,status,created_at,updated_at) "
                        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'candidate',%s,%s)",
                        (
                            project_id,
                            block["id"],
                            field,
                            label,
                            value,
                            digest,
                            text[:4000],
                            block.get("page_no"),
                            now,
                            now,
                        ),
                    )
                    created += int(cur.rowcount or 0)
                    if created and cur.rowcount == 0:
                        continue
        heading_period = _service_period_from_heading(blocks)
        if heading_period:
            value_block, value = heading_period
            digest = sha256_bytes(value.encode("utf-8"))
            cur.execute(
                "INSERT IGNORE INTO bp_facts"
                "(project_id,source_block_id,field,label,value,value_hash,quote,source_page,status,created_at,updated_at) "
                "VALUES(%s,%s,'servicePeriod','服务期限',%s,%s,%s,%s,'candidate',%s,%s)",
                (
                    project_id,
                    value_block["id"],
                    value,
                    digest,
                    (value_block.get("content") or "")[:4000],
                    value_block.get("page_no"),
                    now,
                    now,
                ),
            )
            created += int(cur.rowcount or 0)
        if blocks and blocks[0].get("kind") == "spec":
            title_block = _project_name_from_spec(blocks)
            if title_block:
                value = _clean_fact(title_block.get("_title") or title_block["content"])
                if _valid_fact("projectName", value):
                    digest = sha256_bytes(value.encode("utf-8"))
                    cur.execute(
                        "INSERT IGNORE INTO bp_facts"
                        "(project_id,source_block_id,field,label,value,value_hash,quote,source_page,status,created_at,updated_at) "
                        "VALUES(%s,%s,'projectName','项目名称',%s,%s,%s,%s,'candidate',%s,%s)",
                        (
                            project_id, title_block["id"], value, digest,
                            title_block["content"][:4000], title_block.get("page_no"), now, now,
                        ),
                    )
                    created += int(cur.rowcount or 0)
        return created


def _package_title_key(value: str) -> str:
    return re.sub(r"[\s　()（）]+", "", value or "")


def _budget_display(value: str) -> str:
    """Keep one currency/unit in a budget value (never append a second 万元)."""
    value = re.sub(r"\s+", " ", value or "").strip()
    if "人民币" in value:
        return value
    if re.search(r"(?:亿元|万元|亿|万|元)", value):
        return f"人民币 {value}"
    return f"人民币 {value} 万元"


def _budget_amount_key(value: str) -> str:
    """Compare monetary values by amount, including 万/亿 and 元 conversion.

    A framework file can write ``700`` (万元 column), ``700万元`` or
    ``7000000元``.  The old comparison stripped the unit words only from the
    stored value and left 万 on one side, so the same amount looked like a
    conflict and was dismissed and re-inserted on every parse.
    """
    text = re.sub(r"[\s　,，]+", "", value or "").replace("人民币", "")
    if text.endswith("元"):
        text = text[:-1]
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)(万|亿)?", text)
    if not match:
        return "text:" + text.casefold()
    try:
        amount = Decimal(match.group(1))
    except InvalidOperation:
        return "text:" + text.casefold()
    multiplier = {"亿": Decimal(100000000), "万": Decimal(10000)}.get(match.group(2), Decimal(1))
    return "amount:" + format((amount * multiplier).normalize(), "f")


def _target_package_row(conn, project_id: int, canonical_name: str) -> dict | None:
    """Locate only the row for the package named by the specification cover.

    Procurement attachments often contain hundreds of packages in one table.
    Pulling scalar facts from the whole table mixes budgets/projects, so a
    table is searched only when it has a package-name header and a row whose
    package name matches the specification title.
    """
    canonical = _package_title_key(canonical_name)
    if len(canonical) < 8:
        return None
    with conn.cursor() as cur:
        cur.execute(
            "SELECT b.id,b.source_id,b.ordinal,b.page_no,b.content,s.kind,s.original_name "
            "FROM bp_source_blocks b JOIN bp_sources s ON s.id=b.source_id "
            "WHERE b.project_id=%s AND b.block_type='table' AND s.kind<>'spec' ORDER BY s.id,b.ordinal",
            (project_id,),
        )
        for block in cur.fetchall():
            lines = [line.strip() for line in (block.get("content") or "").splitlines() if line.strip()]
            if len(lines) < 2:
                continue
            header = [cell.strip() for cell in lines[0].split("|")]
            if len(header) < 3:
                continue
            name_idx = next((i for i, cell in enumerate(header) if "包名称" in cell), None)
            if name_idx is None:
                continue
            for line in lines[1:]:
                cells = [cell.strip() for cell in line.split("|")]
                if len(cells) != len(header) or name_idx >= len(cells):
                    continue
                row_name = cells[name_idx]
                row_key = _package_title_key(row_name)
                if row_key != canonical:
                    continue
                return {"block": block, "header": header, "cells": cells, "line": line}
    return None


def _row_value(row: dict, *keywords: str) -> str:
    for index, cell in enumerate(row["header"]):
        if any(keyword in cell for keyword in keywords) and index < len(row["cells"]):
            value = row["cells"][index].strip()
            return "" if value in {"/", "／", "-", "—"} else value
    return ""


def _target_technical_template(conn, project_id: int, canonical_name: str) -> str:
    """Return the technical-scoring code from the target package rows.

    Package tables are split across attachments.  The first matching table
    contains budget/qualification columns while a later one contains the
    scoring-template code, so inspect every matching row rather than assuming
    one table has all columns.
    """
    canonical = _package_title_key(canonical_name)
    if len(canonical) < 8:
        return ""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT b.id,b.content FROM bp_source_blocks b JOIN bp_sources s ON s.id=b.source_id "
            "WHERE b.project_id=%s AND b.block_type='table' AND s.kind<>'spec' ORDER BY s.id,b.ordinal",
            (project_id,),
        )
        for block in cur.fetchall():
            lines = [line.strip() for line in (block.get("content") or "").splitlines() if line.strip()]
            if len(lines) < 2:
                continue
            header = [cell.strip() for cell in lines[0].split("|")]
            if len(header) < 3 or not any("包名称" in cell for cell in header):
                continue
            name_idx = next(i for i, cell in enumerate(header) if "包名称" in cell)
            code_idx = next((i for i, cell in enumerate(header) if "技术细则" in cell), None)
            if code_idx is None:
                continue
            for line in lines[1:]:
                cells = [cell.strip() for cell in line.split("|")]
                if len(cells) != len(header) or _package_title_key(cells[name_idx]) != canonical:
                    continue
                value = cells[code_idx].strip()
                if re.fullmatch(r"[A-Za-z0-9_-]{3,40}", value):
                    return value
    return ""


def _retarget_scoring_requirements(conn, project_id: int, canonical_name: str) -> None:
    """Keep only the scoring table named by the target package.

    Procurement files bundle dozens of templates.  Classifying every table
    containing the word “评分” as applicable produced irrelevant scoring items
    and, more importantly, could steer the writer with another package's
    criteria.  The target row names one technical template; only the table
    immediately following its title is applicable.
    """
    code = _target_technical_template(conn, project_id, canonical_name)
    if not code:
        return
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id,source_id,ordinal,content FROM bp_source_blocks WHERE project_id=%s "
            "AND block_type='paragraph' ORDER BY source_id,ordinal",
            (project_id,),
        )
        marker = next(
            (
                row
                for row in cur.fetchall()
                if re.match(
                    rf"^{re.escape(code)}\s*[：:]",
                    re.sub(r"\s+", " ", row.get("content") or "").strip(),
                    re.I,
                )
            ),
            None,
        )
        target_block = None
        if marker:
            cur.execute(
                "SELECT id FROM bp_source_blocks WHERE source_id=%s AND ordinal>%s "
                "AND block_type='table' ORDER BY ordinal LIMIT 1",
                (marker["source_id"], marker["ordinal"]),
            )
            next_table = cur.fetchone()
            if next_table:
                target_block = next_table["id"]
        if not target_block:
            return
        cur.execute(
            "UPDATE bp_requirements SET status='dismissed' "
            "WHERE project_id=%s AND category='scoring' AND status='draft' "
            "AND (source_block_id IS NULL OR source_block_id<>%s)",
            (project_id, target_block),
        )
        cur.execute(
            "UPDATE bp_requirements SET title=%s,code=%s "
            "WHERE project_id=%s AND category='scoring' AND source_block_id=%s "
            "AND status='draft'",
            (
                f"适用技术评分细则（{code}）",
                f"SCORE-{code}",
                project_id,
                target_block,
            ),
        )


def retarget_baseline_facts(conn, project_id: int) -> None:
    """Prefer the uploaded specification and its target-package row.

    A framework announcement can include hundreds of unrelated packages, and a
    procurement cover can be a generic framework title rather than this
    package.  This deterministic pass runs after every parse:

    * use the specification cover as the canonical project name;
    * exclude contradictory non-specification project-name candidates;
    * pull budget/qualification facts only from the matching package row;
    * store the target row's qualification/performance/personnel cells as a
      qualification requirement, never the whole multi-package table.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT b.id,b.content,b.page_no FROM bp_source_blocks b JOIN bp_sources s ON s.id=b.source_id "
            "WHERE b.project_id=%s AND s.kind='spec' ORDER BY b.id,b.ordinal",
            (project_id,),
        )
        title_block = _project_name_from_spec(cur.fetchall())
        if not title_block:
            return
        canonical = _clean_fact(title_block.get("_title") or title_block["content"])
        if not _valid_fact("projectName", canonical):
            return
        now = utcnow()
        # Project name is taken from the technical specification cover.  Values
        # from a multi-project announcement or a procurement cover are excluded
        # rather than left as a fake conflict for the user to arbitrate.
        cur.execute(
            "SELECT f.id,f.value,s.kind FROM bp_facts f "
            "LEFT JOIN bp_source_blocks b ON b.id=f.source_block_id "
            "LEFT JOIN bp_sources s ON s.id=b.source_id "
            "WHERE f.project_id=%s AND f.field='projectName' AND f.status<>'dismissed'",
            (project_id,),
        )
        rows = cur.fetchall()
        for row in rows:
            if _package_title_key(row["value"]) != _package_title_key(canonical):
                cur.execute(
                    "UPDATE bp_facts SET status='dismissed',updated_at=%s WHERE id=%s AND status<>'confirmed'",
                    (now, row["id"]),
                )
        if not any(_package_title_key(row["value"]) == _package_title_key(canonical) for row in rows):
            digest = sha256_bytes(canonical.encode("utf-8"))
            cur.execute(
                "INSERT IGNORE INTO bp_facts"
                "(project_id,source_block_id,field,label,value,value_hash,quote,source_page,status,created_at,updated_at) "
                "VALUES(%s,%s,'projectName','项目名称',%s,%s,%s,%s,'candidate',%s,%s)",
                (
                    project_id, title_block["id"], canonical, digest,
                    title_block["content"][:4000], title_block.get("page_no"), now, now,
                ),
            )

        target = _target_package_row(conn, project_id, canonical)
        if not target:
            return
        block = target["block"]
        quote = target["line"][:4000]
        amount = _row_value(target, "计划金额", "预算金额", "最高限价", "预算")
        if amount and re.search(r"\d", amount):
            budget_value = _budget_display(amount)
            budget_key = _budget_amount_key(budget_value)
            cur.execute(
                "SELECT id,value,status FROM bp_facts WHERE project_id=%s AND field='budget' ORDER BY id",
                (project_id,),
            )
            budget_rows = cur.fetchall()
            same = next((row for row in budget_rows if _budget_amount_key(row["value"]) == budget_key), None)
            # Exclude aggregate/placeholder values but keep one row per amount.
            # Dismiss before reviving the same row would collide with
            # uk_fact_value because that unique key ignores status.
            for row in budget_rows:
                if row["id"] != (same["id"] if same else None) and row["status"] != "confirmed":
                    cur.execute(
                        "UPDATE bp_facts SET status='dismissed',updated_at=%s WHERE id=%s",
                        (now, row["id"]),
                    )
            if same:
                if same["status"] == "dismissed":
                    cur.execute(
                        "UPDATE bp_facts SET status='candidate',source_block_id=%s,value=%s,quote=%s,"
                        "source_page=%s,updated_at=%s WHERE id=%s",
                        (block["id"], budget_value, quote, block.get("page_no"), now, same["id"]),
                    )
                elif same["status"] == "candidate":
                    # Refresh provenance when the canonical target row changes.
                    cur.execute(
                        "UPDATE bp_facts SET source_block_id=%s,value=%s,quote=%s,source_page=%s,updated_at=%s "
                        "WHERE id=%s AND status='candidate'",
                        (block["id"], budget_value, quote, block.get("page_no"), now, same["id"]),
                    )
            else:
                cur.execute(
                    "INSERT INTO bp_facts"
                    "(project_id,source_block_id,field,label,value,value_hash,quote,source_page,status,created_at,updated_at) "
                    "VALUES(%s,%s,'budget','预算 / 最高限价',%s,%s,%s,%s,'candidate',%s,%s)",
                    (
                        project_id, block["id"], budget_value,
                        sha256_bytes(budget_value.encode("utf-8")), quote,
                        block.get("page_no"), now, now,
                    ),
                )
        # If the specification did not state a service period, use the target
        # package's planned start/finish dates (not those of other packages).
        cur.execute(
            "SELECT COUNT(*) n FROM bp_facts WHERE project_id=%s AND field='servicePeriod' AND status<>'dismissed'",
            (project_id,),
        )
        if not int(cur.fetchone()["n"]):
            period = _row_value(target, "协议期限", "服务期限")
            match = re.search(r"开工日期(\d{4}-\d{1,2}-\d{1,2}).{0,4}竣工日期(\d{4}-\d{1,2}-\d{1,2})", period)
            if match:
                start, end = match.groups()
                period_value = f"{start} 至 {end}"
                period_digest = sha256_bytes(period_value.encode("utf-8"))
                cur.execute(
                    "SELECT id,status FROM bp_facts WHERE project_id=%s AND field='servicePeriod' AND value_hash=%s",
                    (project_id, period_digest),
                )
                period_row = cur.fetchone()
                if period_row:
                    if period_row["status"] == "dismissed":
                        cur.execute(
                            "UPDATE bp_facts SET status='candidate',source_block_id=%s,quote=%s,source_page=%s,updated_at=%s "
                            "WHERE id=%s",
                            (block["id"], quote, block.get("page_no"), now, period_row["id"]),
                        )
                else:
                    cur.execute(
                        "INSERT INTO bp_facts"
                        "(project_id,source_block_id,field,label,value,value_hash,quote,source_page,status,created_at,updated_at) "
                        "VALUES(%s,%s,'servicePeriod','服务期限',%s,%s,%s,%s,'candidate',%s,%s)",
                        (
                            project_id, block["id"], period_value, period_digest, quote,
                            block.get("page_no"), now, now,
                        ),
                    )
        qualifications = []
        for keyword in ("资质要求", "业绩要求", "人员要求"):
            value = _row_value(target, keyword)
            if value:
                qualifications.append(f"{keyword}：{value}")
        if qualifications:
            body = "本目标包资格条件：\n" + "\n".join(qualifications)
            title = "目标包资格要求（资质/业绩/人员）"
            cur.execute(
                "INSERT INTO bp_requirements"
                "(project_id,source_block_id,code,category,title,body,source_quote,source_page,mandatory,status,created_at) "
                "VALUES(%s,%s,'TARGET-QUAL','qualification',%s,%s,%s,%s,1,'draft',%s) "
                "ON DUPLICATE KEY UPDATE title=VALUES(title),body=VALUES(body),source_quote=VALUES(source_quote)",
                (project_id, block["id"], title, body, quote, block.get("page_no"), now),
            )
        _retarget_scoring_requirements(conn, project_id, canonical)


def _required_status(sources: list[dict]) -> tuple[list[str], list[dict]]:
    parsed_kinds = {row["kind"] for row in sources if row["status"] == "parsed"}
    missing = [kind for kind in REQUIRED_KINDS if kind not in parsed_kinds]
    issues = [
        {
            "id": row["id"],
            "original_name": row["original_name"],
            "kind": row["kind"],
            "status": row["status"],
            "error": row.get("parse_error") or "尚未完成解析",
        }
        for row in sources
        if row["status"] != "parsed"
    ]
    return missing, issues


def _baseline_state(cur, project_id: int) -> dict:
    cur.execute("SELECT id,stage,updated_at FROM bp_projects WHERE id=%s", (project_id,))
    project = cur.fetchone()
    if not project:
        raise LookupError("项目不存在")
    cur.execute(
        "SELECT id,project_id,original_name,kind,status,parse_error,sha256,block_count "
        "FROM bp_sources WHERE project_id=%s ORDER BY id",
        (project_id,),
    )
    sources = cur.fetchall()
    missing, issues = _required_status(sources)
    cur.execute(
        "SELECT id,revision,confirmed_at,invalidated_at,snapshot_json FROM bp_baseline_revisions "
        "WHERE project_id=%s ORDER BY revision DESC LIMIT 1",
        (project_id,),
    )
    latest = cur.fetchone()
    active = latest if latest and not latest.get("invalidated_at") else None
    cur.execute(
        "SELECT status,COUNT(*) n FROM bp_requirements WHERE project_id=%s GROUP BY status",
        (project_id,),
    )
    req_status = {row["status"]: int(row["n"]) for row in cur.fetchall()}
    cur.execute(
        "SELECT category,COUNT(*) n FROM bp_requirements WHERE project_id=%s AND status<>'dismissed' GROUP BY category",
        (project_id,),
    )
    req_counts = {row["category"]: int(row["n"]) for row in cur.fetchall()}
    cur.execute(
        "SELECT f.id,f.project_id,f.source_block_id,f.field,f.label,f.value,f.original_value,f.quote,"
        "f.source_page,f.status,f.created_at,s.original_name "
        "FROM bp_facts f LEFT JOIN bp_source_blocks b ON b.id=f.source_block_id "
        "LEFT JOIN bp_sources s ON s.id=b.source_id "
        "WHERE f.project_id=%s ORDER BY f.field,f.id",
        (project_id,),
    )
    facts = cur.fetchall()
    # A manually added fact has no source block: its provenance is the explicit
    # operator note below, never a fabricated quotation from the tender.
    for fact in facts:
        fact["manual"] = fact.get("source_block_id") is None
    cur.execute(
        "SELECT b.id,b.ordinal,b.block_type,b.clause_no,b.page_no,b.content,s.original_name,s.kind "
        "FROM bp_source_blocks b JOIN bp_sources s ON s.id=b.source_id "
        "LEFT JOIN bp_requirements r ON r.source_block_id=b.id "
        "WHERE b.project_id=%s AND r.id IS NULL AND s.kind IN ('spec','procurement','notice','other') "
        "AND CHAR_LENGTH(TRIM(b.content))>=15 ORDER BY s.id,b.id LIMIT 80",
        (project_id,),
    )
    unclassified = [
        {**row, "content": (row["content"] or "")[:800]} for row in cur.fetchall()
    ]
    grouped: dict[str, list[dict]] = {}
    for fact in facts:
        if fact["status"] == "dismissed":
            continue
        grouped.setdefault(fact["field"], []).append(fact)
    conflicts = []
    for field, rows in grouped.items():
        values = []
        for row in rows:
            if row["value"] not in values:
                values.append(row["value"])
        if len(values) > 1:
            conflicts.append(
                {
                    "field": field,
                    "label": rows[0]["label"],
                    "values": values,
                    "facts": [
                        {
                            "id": row["id"],
                            "value": row["value"],
                            "source_block_id": row["source_block_id"],
                            "original_name": row["original_name"],
                            "quote": row["quote"],
                            "source_page": row["source_page"],
                        }
                        for row in rows
                    ],
                    "message": f"{rows[0]['label']}在来源文件中存在冲突，请人工裁决",
                }
            )
    gaps = []
    critical = CRITICAL_FACT_FIELDS
    labels = {field: label for field, label, _pattern in FACT_PATTERNS}
    for field in critical:
        if field not in grouped:
            gaps.append(
                {
                    "type": "missing_fact",
                    "field": field,
                    "label": labels[field],
                    "message": f"未从已解析来源抽取到「{labels[field]}」",
                }
            )
    for row in facts:
        if row["status"] != "dismissed" and UNCERTAIN_RE.search(row["value"] or ""):
            gaps.append(
                {
                    "type": "uncertain_fact",
                    "field": row["field"],
                    "label": row["label"],
                    "factId": row["id"],
                    "message": f"{row['label']}尚未确定：{row['value']}",
                }
            )
    cur.execute(
        "SELECT gap_key,gap_type,field,reason,waived_at FROM bp_baseline_gap_waivers "
        "WHERE project_id=%s AND revoked_at IS NULL ORDER BY id",
        (project_id,),
    )
    waived_lookup = {row["gap_key"]: row for row in cur.fetchall()}
    for gap in gaps:
        key = _gap_key(gap)
        gap["key"] = key
        waiver = waived_lookup.get(key)
        gap["waived"] = bool(waiver)
        if waiver:
            gap["waiver"] = {
                "reason": waiver["reason"],
                # Baseline revisions keep the whole state as JSON.  Normalize
                # the database timestamp here so a waived gap can be included
                # in the immutable snapshot when confirmation is recorded.
                "waivedAt": waiver["waived_at"].isoformat(timespec="seconds")
                if hasattr(waiver.get("waived_at"), "isoformat") else waiver.get("waived_at"),
            }
    blocking_gaps = [gap for gap in gaps if not gap.get("waived")]
    nonempty = bool(req_counts.get("technical", 0))
    can_confirm = not missing and not issues and nonempty and not conflicts and not blocking_gaps
    snapshot = None
    if active:
        try:
            snapshot = json.loads(active.get("snapshot_json") or "{}")
        except Exception:
            snapshot = None
    return {
        "confirmed": bool(active),
        "revision": int(active["revision"]) if active else 0,
        "latestRevision": int(latest["revision"]) if latest else 0,
        "confirmedAt": active["confirmed_at"] if active else None,
        "invalidatedAt": latest["invalidated_at"] if latest and not active else None,
        "stage": project["stage"],
        "requiredKinds": [
            {"kind": kind, "label": REQUIRED_LABELS[kind], "present": kind not in missing}
            for kind in REQUIRED_KINDS
        ],
        "missingRequired": [
            {"kind": kind, "label": REQUIRED_LABELS[kind]} for kind in missing
        ],
        "sourceIssues": issues,
        "counts": {
            "requirements": sum(req_counts.values()),
            # The API key is kept for compatibility with the existing UI, but
            # only technical items enter the response outline.  Veto/scoring
            # items remain constraints for checks, not writing chapters.
            "technicalAndVeto": int(req_counts.get("technical", 0)),
            "facts": len(facts),
            "unclassified": len(unclassified),
            "byCategory": req_counts,
            "byStatus": req_status,
        },
        "facts": facts,
        "conflicts": conflicts,
        "gaps": gaps,
        "blockingGaps": blocking_gaps,
        "waivedGaps": [gap for gap in gaps if gap.get("waived")],
        "unclassified": unclassified,
        "canConfirm": can_confirm,
        "snapshot": {
            "facts": len((snapshot or {}).get("facts", [])) if snapshot else 0,
            "requirements": len((snapshot or {}).get("requirements", [])) if snapshot else 0,
        },
    }


def baseline_state(project_id: int) -> dict:
    with transaction() as conn:
        with conn.cursor() as cur:
            return _baseline_state(cur, project_id)


def confirm_baseline(project_id: int) -> dict:
    now = utcnow()
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_projects WHERE id=%s FOR UPDATE", (project_id,))
            project = cur.fetchone()
            if not project:
                raise LookupError("项目不存在")
            cur.execute(
                "SELECT * FROM bp_baseline_revisions WHERE project_id=%s AND invalidated_at IS NULL "
                "ORDER BY revision DESC LIMIT 1 FOR UPDATE",
                (project_id,),
            )
            active = cur.fetchone()
            if active:
                return _baseline_state(cur, project_id)
            state = _baseline_state(cur, project_id)
            if state["missingRequired"]:
                names = "、".join(row["label"] for row in state["missingRequired"])
                raise BaselineBlocked(f"还缺少已成功解析的必需资料：{names}", 409)
            if state["sourceIssues"]:
                bad = "、".join(row["original_name"] for row in state["sourceIssues"][:5])
                raise BaselineBlocked(f"仍有未成功解析的来源文件：{bad}。请先处理失败原因或补传可读版本", 409)
            if not (state["counts"]["technicalAndVeto"]):
                raise BaselineBlocked("底册中没有技术或否决条款；请检查来源文件或抽取结果，不能确认空底册", 409)
            if state["conflicts"]:
                names = "、".join(row["label"] for row in state["conflicts"])
                raise BaselineBlocked(f"仍有关键事实冲突未裁决：{names}。请保留一条、排除其他或直接修正事实值", 409)
            blocking_gaps = [gap for gap in state["gaps"] if not gap.get("waived")]
            if blocking_gaps:
                messages = "；".join(row["message"] for row in blocking_gaps[:4])
                raise BaselineBlocked(f"关键项目事实尚未确定：{messages}。请先修正或补充事实", 409)
            cur.execute(
                "UPDATE bp_requirements SET status='verified' WHERE project_id=%s AND status='draft'",
                (project_id,),
            )
            cur.execute(
                "UPDATE bp_facts SET status='confirmed',updated_at=%s WHERE project_id=%s AND status IN ('candidate','corrected')",
                (now, project_id),
            )
            cur.execute(
                "SELECT id,code,category,title,body,status,source_quote,source_page FROM bp_requirements "
                "WHERE project_id=%s AND status<>'dismissed' ORDER BY id",
                (project_id,),
            )
            reqs = cur.fetchall()
            cur.execute(
                "SELECT id,field,label,value,original_value,quote,source_page,status FROM bp_facts "
                "WHERE project_id=%s AND status<>'dismissed' ORDER BY id",
                (project_id,),
            )
            facts = cur.fetchall()
            cur.execute(
                "SELECT kind,original_name,sha256,block_count FROM bp_sources WHERE project_id=%s AND status='parsed' ORDER BY id",
                (project_id,),
            )
            sources = cur.fetchall()
            cur.execute(
                "SELECT COALESCE(MAX(revision),0) r FROM bp_baseline_revisions WHERE project_id=%s",
                (project_id,),
            )
            revision = int(cur.fetchone()["r"]) + 1
            snapshot = {
                "requirements": reqs,
                "facts": facts,
                "sources": sources,
                "counts": state["counts"],
                # Waivers are part of the audited baseline decision, not hidden
                # client-only state. They do not change extracted fact values.
                "waivedGaps": state.get("waivedGaps", []),
            }
            cur.execute(
                "INSERT INTO bp_baseline_revisions(project_id,revision,snapshot_json,confirmed_at) VALUES(%s,%s,%s,%s)",
                (project_id, revision, json.dumps(snapshot, ensure_ascii=False), now),
            )
            cur.execute(
                "UPDATE bp_projects SET stage='baseline_confirmed',updated_at=%s WHERE id=%s",
                (now, project_id),
            )
            event(conn, project_id, "baseline_confirmed", f"人工已确认底册 v{revision}：条款与事实快照已固定")
            return _baseline_state(cur, project_id)


def invalidate_active_baseline(conn, project_id: int, reason: str) -> None:
    """Baseline is a version, not a permanent lock. Any material edit creates a new gate."""
    now = utcnow()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM bp_baseline_revisions WHERE project_id=%s AND invalidated_at IS NULL LIMIT 1",
            (project_id,),
        )
        if not cur.fetchone():
            return
        cur.execute("SELECT COUNT(*) n FROM bp_outline_items WHERE project_id=%s AND accepted_content IS NOT NULL AND accepted_content<>''", (project_id,))
        if int(cur.fetchone()["n"]):
            raise BaselineBlocked("本章已有已采纳正文；底册和目录已用于写作，不能直接改底册", 409)
        cur.execute(
            "UPDATE bp_baseline_revisions SET invalidated_at=%s WHERE project_id=%s AND invalidated_at IS NULL",
            (now, project_id),
        )
        if cur.rowcount:
            cur.execute("DELETE FROM bp_outline_items WHERE project_id=%s", (project_id,))
            cur.execute("UPDATE bp_projects SET stage='sources_ready',updated_at=%s WHERE id=%s", (now, project_id))
            event(conn, project_id, "baseline_invalidated", f"底册已变更：{reason}；需要重新确认底册并生成目录")


def reopen_baseline(project_id: int) -> dict:
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_projects WHERE id=%s FOR UPDATE", (project_id,))
            if not cur.fetchone():
                raise LookupError("项目不存在")
            cur.execute(
                "SELECT id FROM bp_baseline_revisions WHERE project_id=%s AND invalidated_at IS NULL FOR UPDATE",
                (project_id,),
            )
            if not cur.fetchone():
                raise BaselineBlocked("底册尚未确认，无需重新打开", 409)
            invalidate_active_baseline(conn, project_id, "用户重新打开底册")
            return _baseline_state(cur, project_id)


def resolve_conflict(project_id: int, field: str, value: str) -> dict:
    """Choose one fact value for a field; all other active values are excluded together."""
    if not field or not isinstance(value, str) or not value.strip():
        raise ValueError("字段和取值不能为空")
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM bp_projects WHERE id=%s FOR UPDATE", (project_id,))
            if not cur.fetchone():
                raise LookupError("项目不存在")
            cur.execute(
                "SELECT id,label,value,status,original_value FROM bp_facts "
                "WHERE project_id=%s AND field=%s ORDER BY id FOR UPDATE",
                (project_id, field),
            )
            facts = cur.fetchall()
            active = [row for row in facts if row["status"] != "dismissed"]
            active_values = list(dict.fromkeys(row["value"] for row in active))
            if len(active_values) < 2:
                raise BaselineBlocked("该字段当前没有待裁决冲突，请刷新后重试", 409)
            if value not in active_values:
                raise ValueError("所选取值已不在当前冲突中，请刷新后重试")
            label = active[0]["label"]
            invalidate_active_baseline(conn, project_id, f"人工裁决「{label}」取值冲突")
            cur.execute(
                "UPDATE bp_facts SET status='dismissed' "
                "WHERE project_id=%s AND field=%s AND status<>'dismissed' AND value<>%s",
                (project_id, field, value),
            )
            cur.execute(
                "UPDATE bp_facts SET status='confirmed' "
                "WHERE project_id=%s AND field=%s AND value=%s AND status='candidate'",
                (project_id, field, value),
            )
            event(conn, project_id, "fact_conflict_resolved", f"人工裁决「{label}」：采用“{value[:120]}”")
            return _baseline_state(cur, project_id)


def waive_baseline_gap(project_id: int, gap_key: str, reason: str) -> dict:
    """Mark one concrete baseline gap as explicitly accepted by a human.

    This is not a fact and is never written into the fact ledger. Missing
    materials or parser failures remain hard blockers and cannot be waived.
    """
    key = str(gap_key or "").strip()[:191]
    note = str(reason or "").strip()[:1000]
    if len(note) < 2:
        raise ValueError("请填写不阻断的依据或人工确认说明")
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM bp_projects WHERE id=%s FOR UPDATE", (project_id,))
            if not cur.fetchone():
                raise LookupError("项目不存在")
            state = _baseline_state(cur, project_id)
            target = next((gap for gap in state.get("gaps", []) if gap.get("key") == key and gap.get("key")), None)
            if not target:
                raise BaselineBlocked("这个缺口已不存在或已更新，请刷新底册后重试", 409)
            invalidate_active_baseline(conn, project_id, f"人工将缺口「{target.get('label') or key}」标记为不阻断")
            now = utcnow()
            cur.execute(
                "INSERT INTO bp_baseline_gap_waivers"
                "(project_id,gap_key,gap_type,field,reason,waived_at,revoked_at) "
                "VALUES(%s,%s,%s,%s,%s,%s,NULL) "
                "ON DUPLICATE KEY UPDATE gap_type=VALUES(gap_type),field=VALUES(field),"
                "reason=VALUES(reason),waived_at=VALUES(waived_at),revoked_at=NULL",
                (project_id, key, target.get("type") or "gap", target.get("field"), note, now),
            )
            event(conn, project_id, "baseline_gap_waived",
                  f"人工确认「{target.get('label') or key}」缺口不阻断：{note[:240]}")
    return baseline_state(project_id)


def revoke_baseline_gap_waiver(project_id: int, gap_key: str) -> dict:
    """Undo a waiver, restoring the gap as a real confirmation blocker."""
    key = str(gap_key or "").strip()[:191]
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM bp_projects WHERE id=%s FOR UPDATE", (project_id,))
            if not cur.fetchone():
                raise LookupError("项目不存在")
            cur.execute(
                "SELECT id,field FROM bp_baseline_gap_waivers "
                "WHERE project_id=%s AND gap_key=%s AND revoked_at IS NULL FOR UPDATE",
                (project_id, key),
            )
            row = cur.fetchone()
            if not row:
                raise BaselineBlocked("该缺口没有生效中的不阻断标记，请刷新后重试", 409)
            invalidate_active_baseline(conn, project_id, "人工撤销缺口不阻断标记")
            cur.execute(
                "UPDATE bp_baseline_gap_waivers SET revoked_at=%s WHERE id=%s",
                (utcnow(), row["id"]),
            )
            event(conn, project_id, "baseline_gap_waiver_revoked",
                  f"人工已撤销「{key}」不阻断标记，该缺口重新成为确认条件")
    return baseline_state(project_id)


def add_manual_fact(project_id: int, field: str, value: str, basis: str) -> dict:
    """Add a missing fact by explicit operator input, without inventing a source."""
    field = str(field or "").strip()
    label = FACT_FIELD_LABELS.get(field)
    if not label:
        raise ValueError("不支持补全该项目事实字段")
    cleaned = _clean_fact(str(value or ""))
    if not _valid_fact(field, cleaned):
        raise ValueError("事实取值无效：请填写实际内容，不要填写字段名、空白或占位词")
    note = str(basis or "").strip()[:1000]
    if len(note) < 2:
        raise ValueError("请填写人工补全的依据或来源说明，例如采购人澄清、合同文本或人工确认")
    digest = sha256_bytes(cleaned.encode("utf-8"))
    now = utcnow()
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM bp_projects WHERE id=%s FOR UPDATE", (project_id,))
            if not cur.fetchone():
                raise LookupError("项目不存在")
            cur.execute(
                "SELECT id,value FROM bp_facts WHERE project_id=%s AND field=%s "
                "AND status<>'dismissed' LIMIT 1",
                (project_id, field),
            )
            active = cur.fetchone()
            if active:
                if active["value"] == cleaned:
                    raise BaselineBlocked("该字段已有相同取值；如需调整请直接修正已有事实", 409)
                raise BaselineBlocked(
                    f"「{label}」已有有效取值，不能直接补录第二条。请先修正或排除已有事实，或完成冲突裁决", 409,
                )
            invalidate_active_baseline(conn, project_id, f"人工补全事实「{label}」")
            cur.execute(
                "SELECT id FROM bp_facts WHERE project_id=%s AND field=%s AND value_hash=%s FOR UPDATE",
                (project_id, field, digest),
            )
            existing = cur.fetchone()
            if existing:
                cur.execute(
                    "UPDATE bp_facts SET source_block_id=NULL,label=%s,value=%s,quote=%s,source_page=NULL,"
                    "status='corrected',updated_at=%s WHERE id=%s",
                    (label, cleaned, note, now, existing["id"]),
                )
                fact_id = existing["id"]
            else:
                cur.execute(
                    "INSERT INTO bp_facts(project_id,source_block_id,field,label,value,value_hash,original_value,"
                    "quote,source_page,status,created_at,updated_at) "
                    "VALUES(%s,NULL,%s,%s,%s,%s,NULL,%s,NULL,'corrected',%s,%s)",
                    (project_id, field, label, cleaned, digest, note, now, now),
                )
                fact_id = cur.lastrowid
            event(conn, project_id, "fact_manually_added",
                  f"人工补全「{label}」：{cleaned[:120]}（非原文抽取；依据：{note[:240]}）")
    state = baseline_state(project_id)
    state["manualFactId"] = int(fact_id)
    return state
