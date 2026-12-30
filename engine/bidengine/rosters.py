"""M20: confirmed writing roster shared by every generated chapter."""
from __future__ import annotations

import json

from . import evidence
from .db import event, iso, transaction, utcnow


KINDS = ("employee", "personnel", "contract", "invoice", "ip", "patent", "product", "qualification")
LABELS = {
    "employee": "人员", "personnel": "人员证书", "contract": "业绩合同", "invoice": "发票",
    "ip": "软件著作权与知识产权", "patent": "专利", "product": "自主产品", "qualification": "资质证书",
}


def _normalise(selection) -> dict[str, list[int]]:
    if not isinstance(selection, dict):
        raise ValueError("写作名单必须是按证据类型分组的对象")
    out: dict[str, list[int]] = {}
    for kind in KINDS:
        values = selection.get(kind) or []
        if not isinstance(values, list):
            raise ValueError("写作名单中的标识列表格式无效")
        ids: list[int] = []
        for value in values:
            try:
                item = int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError("写作名单中存在无效标识") from exc
            if item > 0 and item not in ids:
                ids.append(item)
        out[kind] = ids
    return out


def get_roster(project_id: int, conn=None) -> dict:
    if conn is None:
        with transaction() as own_conn:
            return get_roster(project_id, own_conn)
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM bp_writing_rosters WHERE project_id=%s", (project_id,))
        row = cur.fetchone()
        catalogue = evidence.list_evidence(project_id)
    chosen = {}
    if row:
        try:
            chosen = _normalise(json.loads(row.get("selection_json") or "{}"))
        except Exception:
            chosen = {}
    available_ids = {int(item["id"]) for item in catalogue}
    missing = sorted({item for ids in chosen.values() for item in ids} - available_ids)
    status = row.get("status") if row else "draft"
    if missing and status == "confirmed":
        status = "draft"
    return {
        "projectId": project_id, "selection": chosen, "status": status,
        "confirmed": status == "confirmed", "confirmedBy": row.get("confirmed_by") if row else None,
        "confirmedAt": iso(row.get("confirmed_at")) if row else None,
        "updatedAt": iso(row.get("updated_at")) if row else None, "missingIds": missing,
        "categories": [
            {"kind": kind, "label": LABELS[kind], "items": [x for x in catalogue if x["kind"] == kind]}
            for kind in KINDS
        ],
    }


def save_roster(project_id: int, selection, *, confirm: bool = False, actor: str = "") -> dict:
    chosen = _normalise(selection)
    wanted = {item for ids in chosen.values() for item in ids}
    actor = str(actor or "").strip()[:120]
    now = utcnow()
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM bp_projects WHERE id=%s FOR UPDATE", (project_id,))
            if not cur.fetchone():
                raise LookupError("项目不存在")
            rows = {int(x["id"]): x for x in evidence.list_evidence(project_id) if x["status"] == "active"}
            unknown = sorted(wanted - set(rows))
            if unknown:
                raise ValueError("写作名单包含已停用或不属于本项目的记录，请刷新后重选")
            for kind, ids in chosen.items():
                for item in ids:
                    if rows[item]["kind"] != kind:
                        raise ValueError("写作名单的分类与证据台账不一致，请刷新后重选")
            if confirm and not wanted:
                raise ValueError("请至少选择一项人员、业绩或证据记录后再确认")
            if confirm and not actor:
                raise ValueError("请填写确认人姓名")
            status = "confirmed" if confirm else "draft"
            cur.execute(
                "INSERT INTO bp_writing_rosters(project_id,selection_json,status,confirmed_by,confirmed_at,updated_at) "
                "VALUES(%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE selection_json=VALUES(selection_json),"
                "status=VALUES(status),confirmed_by=VALUES(confirmed_by),confirmed_at=VALUES(confirmed_at),"
                "updated_at=VALUES(updated_at)",
                (project_id, json.dumps(chosen, ensure_ascii=False), status, actor if confirm else None, now if confirm else None, now),
            )
            event(conn, project_id, "writing_roster_confirmed" if confirm else "writing_roster_saved",
                  f"已确认写作名单（{sum(len(v) for v in chosen.values())} 条）" if confirm else "已保存写作名单草稿")
    return get_roster(project_id)


def _payload_text(payload: dict) -> str:
    out = []
    for key, value in payload.items():
        if value in (None, "", [], {}):
            continue
        if isinstance(value, (list, dict)):
            value = json.dumps(value, ensure_ascii=False)
        out.append(f"{key}：{str(value)[:600]}")
    return "；".join(out)


def roster_gate_error(conn, project_id: int) -> str | None:
    """Require human confirmation when the project has usable roster records."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) n FROM bp_structured_evidence WHERE project_id IN (%s,0) "
            "AND status='active' AND kind IN (" + ",".join(["%s"] * len(KINDS)) + ")",
            (project_id, *KINDS),
        )
        if not int(cur.fetchone()["n"]):
            return None
        cur.execute(
            "SELECT selection_json FROM bp_writing_rosters WHERE project_id=%s AND status='confirmed'",
            (project_id,),
        )
        row = cur.fetchone()
        if not row:
            return "请先在写作页选择并确认本轮写作名单（业绩、人员等清单）后再开始写作"
        try:
            chosen = _normalise(json.loads(row.get("selection_json") or "{}"))
        except Exception:
            return "写作名单无效，请重新选择并确认后再开始写作"
        if not any(chosen.values()):
            return "写作名单为空，请选择本轮要使用的业绩、人员等记录并确认"
    return None


def invalidate_roster(conn, project_id: int) -> None:
    """Called when evidence changes; a previously confirmed roster needs review."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE bp_writing_rosters SET status='draft',confirmed_at=NULL,updated_at=%s "
            "WHERE project_id=%s AND status='confirmed'",
            (utcnow(), project_id),
        )


def confirmed_context(conn, project_id: int, budget: int = 9000) -> tuple[str, dict]:
    """Return the per-project confirmed roster summary and chosen id map."""
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM bp_writing_rosters WHERE project_id=%s AND status='confirmed'", (project_id,))
        row = cur.fetchone()
    if not row:
        return "", {}
    try:
        chosen = _normalise(json.loads(row["selection_json"] or "{}"))
    except Exception:
        return "", {}
    wanted = {item for ids in chosen.values() for item in ids}
    if not wanted:
        return "", {}
    rows = {int(item["id"]): item for item in evidence.list_evidence(project_id) if item["status"] == "active"}
    picked = [rows[i] for i in sorted(wanted) if i in rows]
    if not picked:
        return "", chosen
    lines = ["【已确认写作名单（全稿共享，已由人工确认，必须据此写作）】",
             f"确认人：{row.get('confirmed_by') or '人工'}；确认时间：{iso(row.get('confirmed_at'))}；共 {len(picked)} 条。",
             "使用要求：下列人选、业绩及证据是本项目本轮写作的统一口径；需要在正文中体现人员配置、业绩案例、实施能力和服务承诺时，应直接结合这些记录和对应素材原文，不得写成泛化说明或要求另行填写。引用具体事实时保留来源与边界，不把声明当作外部认证。"]
    for item in picked:
        payload = item.get("payload") or {}
        body = _payload_text(payload)
        lines.append(f"- [{LABELS.get(item['kind'], item['kind'])}] {item['recordKey']}：{body[:900]}")
    text = "\n".join(lines)
    return text[:budget], chosen
