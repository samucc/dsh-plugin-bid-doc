"""Structured, project-scoped bidder evidence (M7).

The tables here hold declarations: a certificate number, a contract, an
invoice, a software copyright or a product.  The system can prove arithmetic
and literal cross-presence.  It cannot prove that a certificate was issued,
that an invoice was paid, or that a project was actually delivered.  Those
remain human review responsibilities and are labelled as such in every rule.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .config import settings
from .db import event, iso, transaction, utcnow


KINDS = {
    "personnel": "人员证书",
    "contract": "业绩合同",
    "invoice": "结算发票",
    "ip": "软件著作权/知识产权",
    "patent": "专利",
    "product": "自主软件/硬件产品",
    "qualification": "企业资质证书",
    "employee": "人员一览",
}

MAX_RICH_HTML = 64_000_000
RICH_INLINE_LIMIT = 1_000_000


def _rich_path(rel: str | None) -> Path | None:
    """Resolve an evidence snapshot below the data root, never outside it."""
    raw = str(rel or "").strip()
    if not raw:
        return None
    root = (settings.data_root / "evidence-rich").resolve()
    path = (settings.data_root / raw).resolve()
    if root not in path.parents:
        return None
    return path


def _read_rich_file(rel: str | None) -> str:
    path = _rich_path(rel)
    if not path or not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _remove_rich_file(rel: str | None) -> None:
    path = _rich_path(rel)
    if path and path.is_file():
        try:
            path.unlink()
        except OSError:
            pass


def _clean_rich_html(value) -> str:
    """Keep a system-generated evidence excerpt view-safe before storage.

    The interactive viewer uses ``dangerouslySetInnerHTML``.  Word/PDF parsing
    produces the markup, but the save endpoint must not turn a hand-crafted
    request into a script injection.  Strip executable containers, event
    attributes and javascript URLs while preserving tables, text styles and
    data-URI evidence images.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("原始证明文件富文本格式不正确")
    if len(value) > MAX_RICH_HTML:
        raise ValueError("原始证明文件富文本预览超过单条容量，请拆分文件或仅保留表单字段后登记")
    value = re.sub(
        r"(?is)<(?P<tag>script|style|iframe|object|embed|link|meta)\b[^>]*>.*?</(?P=tag)\s*>",
        "", value,
    )
    value = re.sub(r"(?is)</?(?:script|style|iframe|object|embed|link|meta)\b[^>]*>", "", value)
    value = re.sub(r"""(?is)\son\w+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", "", value)
    value = re.sub(r"""(?is)(href|src)\s*=\s*(["'])\s*javascript:[^"']*\2""", r"\1=\2#\2", value)
    return value.strip()

CERT_REQUIRED = ("name", "certName", "certNo", "level", "major", "issuer")
CONTRACT_REQUIRED = ("name", "amount")
INVOICE_REQUIRED = ("contractKey", "date", "amount")
IP_REQUIRED = ("name", "regNo", "type")
PATENT_REQUIRED = ("name", "regNo")
PRODUCT_REQUIRED = ("name", "category")
QUALIFICATION_REQUIRED = ("name", "certNo")
EMPLOYEE_REQUIRED = ("name",)

CERT_DELEGATE_RE = re.compile(
    r"(?:证书|证照|证件|证号|资质)[^。\n]{0,18}(?:详见|见)\s*(?:附件|后附|证书|扫描件|复印件|原件)"
    r"|详见\s*(?:证书|资质|人员证书|证书扫描件|证件扫描件|证书复印件|附件)"
    r"|证号\s*[：:]?\s*(?:见|详见)"
)
_NORM_RE = re.compile(r"[\s\u3000，,。；;：:“”\"'‘’（）()《》【】\[\]<>/\\.\-—_]+")
_TEXT_KEYS = (
    "name", "certName", "certNo", "level", "major", "issuer", "type",
    "category", "overview", "contractKey", "invoiceNo", "regNo",
)


def _norm(value) -> str:
    return _NORM_RE.sub("", str(value or "")).lower()


def _default_record_key(kind: str, payload: dict) -> str:
    """Derive the stable human-facing key for a declaration kind."""
    if kind == "invoice":
        key = str(payload.get("invoiceNo") or "").strip()
    elif kind in {"ip", "patent"}:
        key = str(payload.get("regNo") or payload.get("name") or "").strip()
    elif kind == "personnel":
        key = (str(payload.get("name") or "").strip() + "|" + str(payload.get("certNo") or "").strip()).strip("|")
    elif kind == "qualification":
        key = "|".join(v for v in (str(payload.get("certNo") or "").strip(), str(payload.get("name") or "").strip()) if v)
    elif kind == "employee":
        key = str(payload.get("name") or "").strip()
    else:
        key = str(payload.get("name") or payload.get("contractKey") or "").strip()
    return key[:240]


def _clean(value, depth=0):
    """Keep persisted structured data bounded and JSON-safe."""
    if depth > 6:
        raise ValueError("结构化字段嵌套过深")
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:12000]
    if isinstance(value, (list, tuple)):
        if len(value) > 200:
            raise ValueError("结构化字段数组过长")
        return [_clean(v, depth + 1) for v in value]
    if isinstance(value, dict):
        if len(value) > 100:
            raise ValueError("结构化字段过多")
        out = {}
        for k, v in value.items():
            key = str(k)[:100]
            out[key] = _clean(v, depth + 1)
        return out
    raise ValueError("结构化字段只支持文本、数字、布尔、对象和数组")


def _public(row: dict, *, include_rich: bool = False) -> dict:
    item = {k: v for k, v in row.items() if k not in {"payload_json", "rich_html", "rich_name", "rich_sha", "rich_rel"}}
    try:
        item["payload"] = json.loads(row.get("payload_json") or "{}")
    except (TypeError, ValueError):
        item["payload"] = {}
    owner = item.pop("project_id", None)
    item["projectId"] = owner or None
    item["isGlobal"] = not bool(owner)
    item["scope"] = "global" if not owner else "project"
    item["hasRich"] = bool(row.get("rich_html") or row.get("rich_rel"))
    item["richName"] = row.get("rich_name")
    item["richSha"] = row.get("rich_sha")
    if include_rich:
        item["richHtml"] = row.get("rich_html") or _read_rich_file(row.get("rich_rel"))
    item["recordKey"] = item.pop("record_key", None)
    item["createdAt"] = iso(item.get("created_at"))
    item["updatedAt"] = iso(item.get("updated_at"))
    return item


def list_evidence(project_id: int, *, include_inactive: bool = False) -> list[dict]:
    sql = "SELECT * FROM bp_structured_evidence WHERE project_id IN (%s,0)"
    args = [project_id]
    if not include_inactive:
        sql += " AND status='active'"
    sql += " ORDER BY project_id=0 DESC, kind, id"
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return [_public(dict(r)) for r in cur.fetchall()]


def get_evidence(project_id: int, evidence_id: int) -> dict:
    """Return one declaration, optionally including its rich source snapshot."""
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_structured_evidence WHERE id=%s", (int(evidence_id),))
            row = cur.fetchone()
            if not row or int(row.get("project_id") or 0) not in {0, int(project_id or 0)}:
                raise LookupError("结构化证据不存在")
            return _public(dict(row), include_rich=True)


def save_evidence(project_id: int, body: dict) -> dict:
    if not isinstance(body, dict):
        raise ValueError("结构化证据请求体必须是对象")
    kind = str(body.get("kind") or "").strip()
    if kind not in KINDS:
        raise ValueError("证据类型只支持：" + "、".join(KINDS))
    payload = body.get("payload")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload or "{}")
        except ValueError as exc:
            raise ValueError("结构化字段 payload 不是有效 JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("结构化字段 payload 必须是 JSON 对象")
    payload = _clean(payload)
    key = str(body.get("recordKey") or "").strip()
    if not key:
        key = _default_record_key(kind, payload)
    if not key:
        raise ValueError("请填写记录唯一标识或必要的姓名/名称/编号")
    status = str(body.get("status") or "active").strip()
    if status not in {"active", "rejected"}:
        raise ValueError("证据状态只支持 active 或 rejected")
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > 300_000:
        raise ValueError("单条结构化证据超过 300KB，请拆分")
    now = utcnow()
    item_id = body.get("id")
    rich_supplied = "richHtml" in body
    rich_html = _clean_rich_html(body.get("richHtml")) if rich_supplied else None
    rich_name = str(body.get("richName") or "").strip()[:500] or None
    rich_sha = str(body.get("richSha") or "").strip()[:64] or None
    # Rich source snapshots of full Word records (pages plus embedded images)
    # can exceed MySQL's max_allowed_packet.  Keep small snapshots in the row
    # for backwards compatibility and move large ones next to the data root.
    new_rel = None
    if rich_supplied and rich_html and len(rich_html.encode("utf-8")) > RICH_INLINE_LIMIT:
        new_rel = f"evidence-rich/{uuid.uuid4().hex}.html"
        path = _rich_path(new_rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rich_html, encoding="utf-8")
        rich_html = None
    shared = str(body.get("scope") or "").lower() == "global"
    actor_project_id = int(project_id or 0)
    old_rel = None
    try:
        with transaction() as conn:
            with conn.cursor() as cur:
                if project_id:
                    cur.execute("SELECT id FROM bp_projects WHERE id=%s", (project_id,))
                    if not cur.fetchone():
                        raise LookupError("项目不存在")
                if item_id:
                    cur.execute(
                        "SELECT * FROM bp_structured_evidence WHERE id=%s FOR UPDATE",
                        (int(item_id),),
                    )
                    existing = cur.fetchone()
                    if not existing or int(existing["project_id"] or 0) not in {0, int(project_id or 0)}:
                        raise LookupError("结构化证据不存在")
                    owner_id = int(existing["project_id"] or 0)
                    new_owner_id = owner_id
                    if "scope" in body:
                        wanted_scope = str(body.get("scope") or "").strip().lower()
                        if wanted_scope not in {"project", "global"}:
                            raise ValueError("结构化证据范围只支持 project 或 global")
                        if wanted_scope == "global" and owner_id:
                            cur.execute(
                                "SELECT id FROM bp_structured_evidence WHERE project_id=0 AND kind=%s AND record_key=%s AND id<>%s",
                                (kind, key, int(item_id)),
                            )
                            if cur.fetchone():
                                raise ValueError("证据库已存在相同标识的全局共享记录，无需重复提升")
                            new_owner_id = 0
                        elif wanted_scope == "project" and not owner_id:
                            raise ValueError("全局共享结构化证据已被多个项目使用，不能退回单个项目")
                    if existing["kind"] != kind:
                        raise ValueError("不能更改已登记记录的类型")
                    if not rich_supplied:
                        rich_html = existing.get("rich_html")
                        if "rich_rel" in existing:
                            new_rel = existing.get("rich_rel")
                        rich_name = existing.get("rich_name")
                        rich_sha = existing.get("rich_sha")
                    else:
                        old_rel = existing.get("rich_rel")
                        if not rich_html and not new_rel:
                            rich_name = None
                            rich_sha = None
                    if "rich_rel" in existing:
                        cur.execute(
                            "UPDATE bp_structured_evidence SET project_id=%s,record_key=%s,payload_json=%s,status=%s,updated_at=%s,"
                            "rich_html=%s,rich_name=%s,rich_sha=%s,rich_rel=%s "
                            "WHERE id=%s",
                            (new_owner_id, key, encoded, status, now, rich_html, rich_name, rich_sha, new_rel, int(item_id)),
                        )
                    else:
                        cur.execute(
                            "UPDATE bp_structured_evidence SET project_id=%s,record_key=%s,payload_json=%s,status=%s,updated_at=%s,"
                            "rich_html=%s,rich_name=%s,rich_sha=%s "
                            "WHERE id=%s",
                            (new_owner_id, key, encoded, status, now, rich_html, rich_name, rich_sha, int(item_id)),
                        )
                    saved_id = int(item_id)
                    if actor_project_id:
                        scope_label = "全局" if not owner_id else ""
                        event(conn, actor_project_id, "structured_evidence_updated", f"已更新{scope_label}结构化证据 {KINDS[kind]}：{key}")
                else:
                    owner_id = 0 if shared else int(project_id or 0)
                    cur.execute(
                        "SELECT id FROM bp_structured_evidence WHERE project_id=%s AND kind=%s AND record_key=%s",
                        (owner_id, kind, key),
                    )
                    if cur.fetchone():
                        raise ValueError("同类型同编号的结构化证据已存在，请编辑原记录")
                    has_rich = bool(rich_html or new_rel)
                    cur.execute(
                        "INSERT INTO bp_structured_evidence(project_id,kind,record_key,payload_json,status,created_at,updated_at,rich_html,rich_name,rich_sha,rich_rel) "
                        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (owner_id, kind, key, encoded, status, now, now, rich_html,
                         rich_name if has_rich else None, rich_sha if has_rich else None, new_rel),
                    )
                    saved_id = int(cur.lastrowid)
                    if actor_project_id:
                        scope_label = "【全局】" if shared else ""
                        event(conn, actor_project_id, "structured_evidence_added", f"已登记{scope_label}结构化证据 {KINDS[kind]}：{key}")
                cur.execute("SELECT * FROM bp_structured_evidence WHERE id=%s", (saved_id,))
                saved = _public(dict(cur.fetchone()))
        if old_rel and old_rel != new_rel:
            _remove_rich_file(old_rel)
        return saved
    except Exception:
        if new_rel and new_rel != old_rel:
            _remove_rich_file(new_rel)
        raise


def delete_evidence(project_id: int, evidence_id: int) -> dict:
    """Permanently remove a structured declaration owned by this project or shared.

    Deleting is intentionally different from disabling: historical check runs
    keep their frozen JSON snapshot, while the next check no longer sees this
    declaration.  A shared row may be removed from any project, so callers
    must confirm that the deletion affects every project.
    """
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM bp_structured_evidence WHERE id=%s FOR UPDATE",
                (int(evidence_id),),
            )
            row = cur.fetchone()
            if not row or int(row.get("project_id") or 0) not in {0, int(project_id or 0)}:
                raise LookupError("结构化证据不存在")
            is_global = not bool(int(row.get("project_id") or 0))
            cur.execute("DELETE FROM bp_structured_evidence WHERE id=%s", (int(evidence_id),))
            if project_id:
                scope_label = "【全局】" if is_global else ""
                event(
                    conn,
                    int(project_id),
                    "structured_evidence_deleted",
                    f"已删除{scope_label}结构化证据 {KINDS.get(row.get('kind'), row.get('kind'))}：{row.get('record_key')}",
                )
    _remove_rich_file(row.get("rich_rel"))
    return {"deleted": True, "id": int(evidence_id), "recordKey": row.get("record_key"), "isGlobal": is_global}


def _normalise_bulk_ids(ids) -> list[int]:
    """Validate a selected-id list for the bulk evidence operations."""
    if not isinstance(ids, list) or not ids:
        raise ValueError("请选择至少一条结构化证据")
    if len(ids) > 500:
        raise ValueError("单次最多操作 500 条结构化证据，请缩小选择范围")
    normalised: list[int] = []
    for value in ids:
        try:
            item_id = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("所选结构化证据中存在无效标识") from exc
        if item_id <= 0:
            raise ValueError("所选结构化证据中存在无效标识")
        if item_id not in normalised:
            normalised.append(item_id)
    return normalised


def delete_evidence_many(project_id: int, ids: list) -> dict:
    """Atomically delete selected declarations owned by this project or shared.

    The whole selection is validated before any row is removed.  Files are
    unlinked only after the database transaction commits, and previously
    generated exports/check snapshots remain untouched.
    """
    wanted = _normalise_bulk_ids(ids)
    placeholders = ",".join(["%s"] * len(wanted))
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT * FROM bp_structured_evidence WHERE id IN ({placeholders}) FOR UPDATE",
                tuple(wanted),
            )
            rows = cur.fetchall()
            if len(rows) != len(wanted):
                raise LookupError("所选结构化证据中有记录不存在，请刷新后重试")
            for row in rows:
                if int(row.get("project_id") or 0) not in {0, int(project_id or 0)}:
                    raise LookupError("所选结构化证据中有记录不属于当前项目，已取消删除")
            cur.execute(
                f"DELETE FROM bp_structured_evidence WHERE id IN ({placeholders})",
                tuple(wanted),
            )
            if project_id:
                event(
                    conn,
                    int(project_id),
                    "structured_evidence_bulk_deleted",
                    f"已批量删除结构化证据 {len(rows)} 条",
                )
    for row in rows:
        _remove_rich_file(row.get("rich_rel"))
    return {
        "deleted": len(rows),
        "ids": [int(row["id"]) for row in rows],
        "records": [
            {"id": int(row["id"]), "recordKey": row.get("record_key"), "kind": row.get("kind"),
             "isGlobal": not bool(int(row.get("project_id") or 0))}
            for row in rows
        ],
    }


def update_evidence_kinds_many(project_id: int, ids: list, kind: str) -> dict:
    """Atomically re-classify selected declarations without touching payloads.

    Record keys are derived from the destination kind so the ledger's
    uniqueness contract is preserved.  Ambiguous selections and collisions are
    rejected before any row is changed; the caller can then edit records one by
    one.
    """
    target = str(kind or "").strip()
    if target not in KINDS:
        raise ValueError("目标证据类型只支持：" + "、".join(KINDS))
    wanted = _normalise_bulk_ids(ids)
    placeholders = ",".join(["%s"] * len(wanted))
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT * FROM bp_structured_evidence WHERE id IN ({placeholders}) ORDER BY id FOR UPDATE",
                tuple(wanted),
            )
            rows = cur.fetchall()
            if len(rows) != len(wanted):
                raise LookupError("所选结构化证据中有记录不存在，请刷新后重试")
            for row in rows:
                if int(row.get("project_id") or 0) not in {0, int(project_id or 0)}:
                    raise LookupError("所选结构化证据中有记录不属于当前项目，已取消改类")

            changes: list[tuple[int, int, str]] = []
            final_by_id: dict[int, tuple[int, str]] = {}
            for row in rows:
                item_id = int(row["id"])
                owner = int(row.get("project_id") or 0)
                if row.get("kind") == target:
                    final_by_id[item_id] = (owner, str(row.get("record_key") or ""))
                    continue
                try:
                    payload = json.loads(row.get("payload_json") or "{}")
                except (TypeError, ValueError):
                    payload = {}
                new_key = _default_record_key(target, payload if isinstance(payload, dict) else {})
                if not new_key:
                    raise ValueError(
                        f"「{row.get('record_key') or item_id}」缺少生成{KINDS[target]}标识所需字段，"
                        "无法批量改类；请先编辑该记录"
                    )
                final_by_id[item_id] = (owner, new_key)
                changes.append((item_id, owner, new_key))

            owners = sorted({owner for owner, _ in final_by_id.values()})
            existing_rows: list[dict] = []
            if owners:
                owner_placeholders = ",".join(["%s"] * len(owners))
                cur.execute(
                    f"SELECT id,project_id,record_key FROM bp_structured_evidence "
                    f"WHERE kind=%s AND project_id IN ({owner_placeholders}) FOR UPDATE",
                    (target, *owners),
                )
                existing_rows = [dict(r) for r in cur.fetchall()]
            final_map: dict[tuple[int, str], int] = {}
            for existing in existing_rows:
                existing_id = int(existing["id"])
                if existing_id in final_by_id:
                    continue
                final_map[(int(existing["project_id"] or 0), str(existing["record_key"]))] = existing_id
            # Include unchanged selected rows in the occupancy map as well: a
            # changed row must not collide with a row that was already of the
            # destination kind, nor may two changed rows derive the same key.
            for item_id, (owner, new_key) in sorted(final_by_id.items()):
                if (owner, new_key) in final_map:
                    raise ValueError(
                        f"批量改类会与已有{KINDS[target]}「{new_key}」重复，已取消；"
                        "请先处理同标识记录"
                    )
                final_map[(owner, new_key)] = item_id

            now = utcnow()
            for item_id, _owner, new_key in changes:
                cur.execute(
                    "UPDATE bp_structured_evidence SET kind=%s,record_key=%s,updated_at=%s WHERE id=%s",
                    (target, new_key, now, item_id),
                )
            if project_id:
                event(
                    conn,
                    int(project_id),
                    "structured_evidence_bulk_rekinded",
                    f"已将 {len(changes)} 条结构化证据改为 {KINDS[target]}",
                )
            cur.execute(
                f"SELECT * FROM bp_structured_evidence WHERE id IN ({placeholders}) ORDER BY id",
                tuple(wanted),
            )
            updated_rows = [dict(r) for r in cur.fetchall()]
    return {
        "updated": len(changes),
        "unchanged": len(rows) - len(changes),
        "kind": target,
        "kindLabel": KINDS[target],
        "items": [_public(row) for row in updated_rows],
    }


def update_evidence_scope_many(project_id: int, ids: list, scope: str) -> dict:
    """Promote selected project-owned declarations to the shared library.

    Global rows are already shared; they are returned as unchanged.  Demotion
    is deliberately refused because another project may already depend on the
    shared declaration.  A whole batch rolls back if any item or identifier
    collision is detected.
    """
    target_scope = str(scope or "").strip().lower()
    if target_scope != "global":
        raise ValueError("批量范围仅支持设为全局共享；已共享记录可继续保留")
    wanted = _normalise_bulk_ids(ids)
    placeholders = ",".join(["%s"] * len(wanted))
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT * FROM bp_structured_evidence WHERE id IN ({placeholders}) FOR UPDATE",
                tuple(wanted),
            )
            rows = [dict(r) for r in cur.fetchall()]
            if len(rows) != len(wanted):
                raise LookupError("所选结构化证据中有记录不存在，请刷新后重试")
            for row in rows:
                if int(row.get("project_id") or 0) not in {0, int(project_id or 0)}:
                    raise LookupError("所选结构化证据中有记录不属于当前项目，已取消共享")
            owners = sorted({int(r.get("project_id") or 0) for r in rows if int(r.get("project_id") or 0)})
            selected_ids = {int(r["id"]) for r in rows}
            for row in rows:
                if not int(row.get("project_id") or 0):
                    continue
                cur.execute(
                    "SELECT id FROM bp_structured_evidence WHERE project_id=0 AND kind=%s AND record_key=%s",
                    (row["kind"], row["record_key"]),
                )
                collision = cur.fetchone()
                if collision and int(collision["id"]) not in selected_ids:
                    raise ValueError(
                        f"证据库已存在相同的全局{KINDS.get(row['kind'], row['kind'])}「{row['record_key']}」，"
                        "无法批量提升，请先处理重复记录"
                    )
            promotable = [int(r["id"]) for r in rows if int(r.get("project_id") or 0)]
            if promotable:
                marks = ",".join(["%s"] * len(promotable))
                cur.execute(
                    f"UPDATE bp_structured_evidence SET project_id=0,updated_at=%s WHERE id IN ({marks}) AND project_id<>0",
                    (utcnow(), *promotable),
                )
            event(conn, int(project_id), "structured_evidence_bulk_shared",
                  f"已将 {len(promotable)} 条结构化证据设为全局共享")
            cur.execute(
                f"SELECT * FROM bp_structured_evidence WHERE id IN ({placeholders}) ORDER BY id",
                tuple(wanted),
            )
            updated = [dict(r) for r in cur.fetchall()]
    return {"updated": len(promotable), "unchanged": len(rows) - len(promotable),
            "items": [_public(row) for row in updated]}


def _dec(value) -> Decimal | None:
    raw = str(value if value is not None else "").strip().replace("，", "").replace(",", "")
    raw = raw.replace("￥", "").replace("¥", "").replace(" ", "")
    if not raw:
        return None
    mult = Decimal(1)
    if raw.endswith("万元"):
        mult = Decimal(10000)
        raw = raw[:-2]
    elif raw.endswith("万"):
        mult = Decimal(10000)
        raw = raw[:-1]
    elif raw.endswith("元"):
        raw = raw[:-1]
    try:
        number = Decimal(raw) * mult
    except InvalidOperation as exc:
        raise ValueError(f"无法识别的金额：{value}") from exc
    if not number.is_finite() or number < 0:
        raise ValueError(f"金额必须是非负有限数字：{value}")
    return number


def _money(number: Decimal | None) -> str:
    return "0.00" if number is None else f"{number.quantize(Decimal('0.01'))}"


def _materials_by_id(assets: list[dict]) -> dict[int, dict]:
    return {int(a["id"]): a for a in assets}


def _find_matching_material(payload: dict, assets: list[dict], text_keys: tuple[str, ...]) -> dict | None:
    by_id = _materials_by_id(assets)
    for field in ("sourceMaterialId", "materialId"):
        if payload.get(field) is not None:
            try:
                return by_id.get(int(payload[field]))
            except (TypeError, ValueError):
                return None
    needles = [_norm(payload.get(k)) for k in text_keys if len(_norm(payload.get(k))) >= 4]
    for asset in assets:
        haystack = _norm(asset.get("text_content") or "")
        if any(n in haystack for n in needles):
            return asset
    return None


def _find_media(payload: dict, media: list[dict], needles: list[str]) -> dict | None:
    by_id = {int(m["id"]): m for m in media}
    for field in ("mediaId", "certificateMediaId", "screenshotMediaId"):
        if payload.get(field) is not None:
            try:
                return by_id.get(int(payload[field]))
            except (TypeError, ValueError):
                return None
    for m in media:
        title = _norm(m.get("title") or "")
        if any(n and n in title for n in needles):
            return m
    return None


def _people_evidence(records: list[dict], accepted: list[dict], assets: list[dict]) -> dict:
    findings: list[dict] = []
    rows: list[dict] = []
    accepted_text = [(leaf, leaf.get("accepted_content") or "") for leaf in accepted]
    for rec in records:
        p = rec["payload"]
        missing = [k for k in CERT_REQUIRED if not str(p.get(k) or "").strip()]
        if missing:
            findings.append({"rule": "G28", "kind": "fields", "record": rec["recordKey"],
                             "message": "人员证书字段不全：" + "、".join(missing)})
        cert_no = str(p.get("certNo") or "").strip()
        norm_no = _norm(cert_no)
        source = _find_matching_material(p, assets, ("certNo", "regNo"))
        if source:
            backed = bool(norm_no and norm_no in _norm(source.get("text_content") or ""))
        else:
            backed = bool(norm_no and any(norm_no in _norm(a.get("text_content") or "") for a in assets))
        in_text = bool(norm_no and any(norm_no in _norm(text) for _, text in accepted_text))
        if not backed:
            findings.append({"rule": "G28", "kind": "source", "record": rec["recordKey"],
                             "message": "证书编号没有出现在有效的企业素材原文中（需上传证书并人工核对生效状态）"})
        if accepted and not in_text:
            findings.append({"rule": "G28", "kind": "not-in-text", "record": rec["recordKey"],
                             "message": "已采纳正文未回填该完整证书编号"})
        rows.append({"key": rec["recordKey"], "name": p.get("name"), "certName": p.get("certName"),
                     "certNo": cert_no, "complete": not missing, "sourceBacked": backed,
                     "inAcceptedText": in_text,
                     "sourceMaterialId": source.get("id") if source else None,
                     "sourceTitle": source.get("title") if source else None})
    placeholders: list[dict] = []
    for leaf, text in accepted_text:
        match = CERT_DELEGATE_RE.search(text or "")
        if match:
            placeholders.append({"rule": "G28", "kind": "delegated-certificate", "location": leaf.get("code"),
                                 "message": f"正文将证书信息交给附件：{match.group(0)[:80]}",
                                 "snippet": (text or "")[max(0, match.start() - 20):match.end() + 20]})
    findings.extend(placeholders)
    return {"records": len(records), "rows": rows, "findings": findings,
            "complete": len([r for r in rows if r["complete"]]),
            "sourceBacked": len([r for r in rows if r["sourceBacked"]]),
            "inAcceptedText": len([r for r in rows if r["inAcceptedText"]]),
            "placeholderSections": len(placeholders)}


def _contracts_and_invoices(contracts: list[dict], invoices: list[dict], policy: dict) -> dict:
    findings: list[dict] = []
    notes: list[dict] = []
    cfg = policy.get("G29") or {}
    allow_over = Decimal(str(cfg.get("allowOverrunPct") or 0))
    if allow_over < 0:
        allow_over = Decimal(0)
    expected = cfg.get("expectedContracts")
    if expected is not None:
        try:
            if int(expected) != len(contracts):
                findings.append({"rule": "G29", "kind": "population", "location": "contract",
                                 "message": f"政策要求业绩合同 {int(expected)} 项，实际登记 {len(contracts)} 项"})
        except (TypeError, ValueError):
            findings.append({"rule": "G29", "kind": "policy", "location": "G29", "message": "expectedContracts 必须是整数"})
    by_key: dict[str, list[dict]] = defaultdict(list)
    for inv in invoices:
        key = str(inv["payload"].get("contractKey") or "").strip()
        by_key[_norm(key)].append(inv)
    contract_keys: set[str] = set()
    rows: list[dict] = []
    contract_total = Decimal(0)
    for rec in contracts:
        p = rec["payload"]
        key_norm = _norm(rec["recordKey"])
        contract_keys.add(key_norm)
        missing = [k for k in CONTRACT_REQUIRED if p.get(k) in (None, "")]
        if missing:
            findings.append({"rule": "G29", "kind": "fields", "record": rec["recordKey"],
                             "message": "业绩合同字段不全：" + "、".join(missing)})
        amount = None
        try:
            amount = _dec(p.get("amount"))
            if amount is None or amount <= 0:
                findings.append({"rule": "G29", "kind": "amount", "record": rec["recordKey"],
                                 "message": "合同金额缺失或不是正数，无法汇算"})
                amount = None
        except ValueError as exc:
            findings.append({"rule": "G29", "kind": "amount", "record": rec["recordKey"], "message": str(exc)})
        if amount is not None:
            contract_total += amount
        invs = by_key.get(key_norm, [])
        total = Decimal(0)
        detail = []
        if not invs:
            notes.append({"rule": "G29", "kind": "no-invoices", "record": rec["recordKey"],
                          "message": "该合同尚无发票记录；可能未结算，不能当作已足额结算"})
        for inv in invs:
            ip = inv["payload"]
            try:
                val = _dec(ip.get("amount"))
                if val is None:
                    raise ValueError("发票金额缺失")
                total += val
            except ValueError as exc:
                val = None
                findings.append({"rule": "G29", "kind": "invoice-amount", "record": inv["recordKey"], "message": str(exc)})
            if not str(ip.get("date") or "").strip():
                findings.append({"rule": "G29", "kind": "invoice-date", "record": inv["recordKey"], "message": "发票日期缺失"})
            detail.append({"invoiceNo": ip.get("invoiceNo") or inv["recordKey"], "date": ip.get("date"),
                           "amount": _money(val), "recordId": inv["id"]})
        ratio = None
        if amount is not None and amount > 0:
            ratio = (total / amount * Decimal(100)).quantize(Decimal("0.1"))
            limit = amount * (Decimal(1) + allow_over)
            if total > limit:
                findings.append({"rule": "G29", "kind": "overrun", "record": rec["recordKey"],
                                 "message": f"逐票合计 {_money(total)} 超过合同额 {_money(amount)} 的允许上限 {_money(limit)}"})
        rows.append({"key": rec["recordKey"], "name": p.get("name"), "amount": _money(amount) if amount is not None else None,
                     "invoiceTotal": _money(total), "settlementRatioPct": float(ratio) if ratio is not None else None,
                     "invoices": sorted(detail, key=lambda x: str(x.get("date") or "")),
                     "invoiceCount": len(detail), "start": p.get("start"), "end": p.get("end"),
                     "status": p.get("status"), "direction": p.get("direction"),
                     "requirementCode": p.get("requirementCode")})
    for key_norm, invs in by_key.items():
        if key_norm not in contract_keys:
            for inv in invs:
                findings.append({"rule": "G29", "kind": "orphan-invoice", "record": inv["recordKey"],
                                 "message": f"发票指向不存在的合同：{inv['payload'].get('contractKey') or '（空）'}"})
    return {"contracts": len(contracts), "invoices": len(invoices), "rows": rows,
            "findings": findings, "notes": notes,
            "contractTotal": _money(contract_total),
            "invoiceTotal": _money(sum(((_dec((r.get("payload") or {}).get("amount")) or Decimal(0))
                                         for r in invoices if _safe_amount(r)), Decimal(0)))}


def _safe_amount(rec: dict) -> bool:
    try:
        return _dec(rec["payload"].get("amount")) is not None
    except ValueError:
        return False


def _direction_table(contracts: list[dict], g29: dict) -> dict:
    findings: list[dict] = []
    rows = []
    totals = {r["key"]: r for r in g29.get("rows", [])}
    for rec in contracts:
        p = rec["payload"]
        missing = [k for k in ("direction", "requirementCode") if not str(p.get(k) or "").strip()]
        if missing:
            findings.append({"rule": "G30", "kind": "mapping", "record": rec["recordKey"],
                             "message": "业绩方向化对比缺少字段：" + "、".join(missing)})
        totals_row = totals.get(rec["recordKey"], {})
        rows.append({
            "key": rec["recordKey"], "direction": str(p.get("direction") or "未分类"),
            "name": p.get("name"), "amount": totals_row.get("amount"),
            "period": " ~ ".join(str(x) for x in [p.get("start"), p.get("end")] if x),
            "status": p.get("status"), "invoiceTotal": totals_row.get("invoiceTotal"),
            "settlementRatioPct": totals_row.get("settlementRatioPct"),
            "requirementCode": p.get("requirementCode"),
        })
    lines = [
        "## 业绩方向化对比表（结构化记录自动汇总）",
        "",
        "> 本表仅按登记的业绩记录与发票计算，金额以元计；未核实合同、发票真实性及付款，须人工回查原件。",
        "",
    ]
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        groups[row["direction"]].append(row)
    for direction in sorted(groups):
        lines += [f"### 方向：{direction}", "",
                  "| 序号 | 项目/合同 | 合同额 | 服务期 | 状态 | 发票结算额 | 结算率 | 对应规范书条款 |",
                  "| --- | --- | ---: | --- | --- | ---: | ---: | --- |"]
        for i, row in enumerate(groups[direction], 1):
            ratio = row["settlementRatioPct"]
            line = (f"| {i} | {row['name'] or row['key']} | {row['amount'] or '—'} | {row['period'] or '—'} | "
                    f"{row['status'] or '—'} | {row['invoiceTotal'] or '0.00'} | "
                    f"{str(ratio) + '%' if ratio is not None else '—'} | {row['requirementCode'] or '—'} |")
            lines.append(line)
        lines.append("")
    return {"findings": findings, "rows": rows, "markdown": "\n".join(lines).strip(),
            "directions": sorted(groups)}


def _ip_product_evidence(records: list[dict], accepted: list[dict], assets: list[dict],
                         media: list[dict], policy: dict) -> dict:
    findings: list[dict] = []
    rows: list[dict] = []
    cfg = policy.get("G31") or {}
    leaf_titles = [(leaf, _norm(leaf.get("title") or "")) for leaf in accepted]
    for rec in records:
        kind = rec["kind"]
        p = rec["payload"]
        required = (PATENT_REQUIRED if kind == "patent"
                    else IP_REQUIRED if kind == "ip" else PRODUCT_REQUIRED)
        missing = [k for k in required if not str(p.get(k) or "").strip()]
        if missing:
            kind_word = {"ip": "软著/知识产权", "patent": "专利", "product": "产品"}.get(kind, kind)
            findings.append({"rule": "G31", "kind": "fields", "record": rec["recordKey"],
                             "message": kind_word + "字段不全：" + "、".join(missing)})
        name_norm = _norm(p.get("name"))
        reg_norm = _norm(p.get("regNo"))
        matched = None
        if name_norm:
            for leaf, title in leaf_titles:
                if name_norm in title or (title and title in name_norm) or (reg_norm and reg_norm in title):
                    matched = leaf
                    break
        if not matched:
            findings.append({"rule": "G31", "kind": "no-section", "record": rec["recordKey"],
                             "message": "已采纳目录没有该条目的独立命名章节"})
        asset = _find_matching_material(p, assets, ("name", "regNo", "productName"))
        media_row = _find_media(p, media, [name_norm, reg_norm])
        if not asset:
            findings.append({"rule": "G31", "kind": "no-source", "record": rec["recordKey"],
                             "message": "未关联到有效企业原始素材"})
        if not media_row:
            findings.append({"rule": "G31", "kind": "no-image", "record": rec["recordKey"],
                             "message": "未关联到登记证书页/产品截图等启用影像证据"})
        rows.append({"kind": kind, "key": rec["recordKey"], "name": p.get("name"),
                     "regNo": p.get("regNo"), "section": (matched or {}).get("code"),
                     "sectionTitle": (matched or {}).get("title"),
                     "assetId": asset.get("id") if asset else None,
                     "mediaId": media_row.get("id") if media_row else None})
    for kind, key in (("ip", "minIpSections"), ("product", "minProductSections")):
        if cfg.get(key) is not None:
            try:
                minimum = int(cfg[key])
            except (TypeError, ValueError):
                findings.append({"rule": "G31", "kind": "policy", "location": key, "message": f"{key} 必须是整数"})
                continue
            actual = len([r for r in rows if r["kind"] in ({"ip", "patent"} if kind == "ip" else {kind})])
            if actual < minimum:
                findings.append({"rule": "G31", "kind": "population", "location": key,
                                 "message": f"政策要求 {'软著/知识产权' if kind == 'ip' else '产品'} 至少 {minimum} 项，实际登记 {actual} 项"})
    return {"records": len(records),
            "patent": len([r for r in rows if r["kind"] == "patent"]),
            "ip": len([r for r in rows if r["kind"] == "ip"]),
            "product": len([r for r in rows if r["kind"] == "product"]),
            "rows": rows, "findings": findings}


def similarity_pairs(accepted: list[dict], threshold: float = 0.72) -> dict:
    """Local character-shingle overlap; it cannot query an external corpus."""
    texts = []
    for leaf in accepted:
        raw = re.sub(r"[^\w\u4e00-\u9fff]+", "", str(leaf.get("accepted_content") or ""))
        raw = re.sub(r"^#+", "", raw)
        texts.append((leaf, raw))
    pairs = []
    max_seen = 0.0
    for i in range(len(texts)):
        leaf_a, a = texts[i]
        if len(a) < 120:
            continue
        sa = {a[j:j + 3] for j in range(len(a) - 2)}
        for j in range(i + 1, len(texts)):
            leaf_b, b = texts[j]
            if len(b) < 120:
                continue
            sb = {b[k:k + 3] for k in range(len(b) - 2)}
            union = len(sa | sb)
            if not union:
                continue
            score = len(sa & sb) / union
            if score > max_seen:
                max_seen = score
            if score >= threshold:
                pairs.append({"rule": "G6", "kind": "local-similarity",
                              "left": leaf_a.get("code"), "right": leaf_b.get("code"),
                              "score": round(score, 4),
                              "message": f"已采纳章节 {leaf_a.get('code')} 与 {leaf_b.get('code')} 的字符三元组重合度 {score:.1%}，达到项目阈值 {threshold:.0%}"})
    return {"pairs": pairs, "maxPairSimilarity": round(max_seen, 4), "threshold": threshold,
            "checked": len([x for x in texts if len(x[1]) >= 120]),
            "scope": "仅比较本系统已采纳章节的字符三元组；不查询外部雷同库，也不采集设备/IP/制作机器。"}


def analyze_evidence(cur, project_id: int, accepted: list[dict], assets: list[dict], policy: dict) -> dict:
    """Pure-read analysis for the current check transaction snapshot."""
    cur.execute(
        "SELECT * FROM bp_structured_evidence WHERE project_id IN (%s,0) AND status='active' ORDER BY kind,id",
        (project_id,),
    )
    records = []
    for row in cur.fetchall():
        item = _public(dict(row))
        records.append(item)
    by_kind: dict[str, list[dict]] = defaultdict(list)
    for rec in records:
        by_kind[rec["kind"]].append(rec)
    cur.execute(
        "SELECT id,title,kind,status,include_in_export,ocr_status FROM bp_media "
        "WHERE project_id IN (%s,0) AND status='active' ORDER BY id",
        (project_id,),
    )
    media_rows = [dict(r) for r in cur.fetchall()]
    g28 = _people_evidence(by_kind["personnel"], accepted, assets)
    g29 = _contracts_and_invoices(by_kind["contract"], by_kind["invoice"], policy)
    g30 = _direction_table(by_kind["contract"], g29)
    g31 = _ip_product_evidence(by_kind["ip"] + by_kind["patent"] + by_kind["product"], accepted, assets, media_rows, policy)
    cfg6 = policy.get("G6") or {}
    try:
        threshold = float(cfg6.get("maxPairSimilarity", 0.72))
        if not 0 < threshold <= 1:
            raise ValueError
    except (TypeError, ValueError):
        threshold = 0.72
    g6 = similarity_pairs(accepted, threshold)
    return {"records": len(records), "kinds": {k: len(v) for k, v in by_kind.items()},
            "G28": g28, "G29": g29, "G30": g30, "G31": g31, "G6": g6}
