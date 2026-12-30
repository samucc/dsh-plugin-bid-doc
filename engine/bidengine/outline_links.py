"""Links between an outline branch and a reusable template/asset.

M17 deliberately keeps links at levels 2 and 3 only.  A link on a branch is
inherited by every leaf below it, so a lower-level prompt receives a stable,
server-rendered directory reference block without copying it into the saved
custom prompt text.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from .config import settings
from .db import event, transaction, utcnow


LINK_KINDS = {"template": "模板", "asset": "素材"}
DIRECTORY_BLOCK_TITLE = "【目录关联资料（按所属二级/三级目录自动附加；只读）】"


def _safe_rel_exists(rel: str | None) -> bool:
    if not rel:
        return False
    root = settings.data_root.resolve()
    path = (settings.data_root / rel).resolve()
    return root in path.parents and path.is_file()


def _ref_name(value, kind: str, resource_id: int) -> str:
    name = str(value or "").replace("\r", " ").replace("\n", " ").replace("[", "（").replace("]", "）").strip()
    return name or f"已删除{LINK_KINDS.get(kind, '资料')} #{resource_id}"


def _resource_rows(conn, project_id: int, kind: str, ids: set[int]) -> dict[int, dict]:
    if not ids:
        return {}
    marks = ",".join(["%s"] * len(ids))
    with conn.cursor() as cur:
        if kind == "template":
            cur.execute(
                f"SELECT id,project_id,original_name,stored_rel,status,role FROM bp_templates "
                f"WHERE id IN ({marks}) AND project_id IN (%s,0)",
                (*sorted(ids), project_id),
            )
        else:
            cur.execute(
                f"SELECT id,project_id,title,kind,original_name,stored_rel,status,valid_until "
                f"FROM bp_enterprise_assets WHERE id IN ({marks}) AND project_id IN (%s,0)",
                (*sorted(ids), project_id),
            )
        return {int(r["id"]): dict(r) for r in cur.fetchall()}


def _link_row(link: dict, resource: dict | None, project_id: int) -> dict:
    kind = str(link.get("resource_kind") or "")
    rid = int(link.get("resource_id") or 0)
    row = resource or {}
    raw_name = row.get("original_name") if kind == "template" else (row.get("title") or row.get("original_name"))
    name = _ref_name(raw_name, kind, rid)
    exists = bool(row) and _safe_rel_exists(row.get("stored_rel"))
    expired = False
    if kind == "asset" and row.get("valid_until"):
        valid = row["valid_until"]
        expired = str(valid) < str(date.today())
    active = row.get("status") == "active"
    usable = bool(row) and exists and active and not expired
    if not row:
        note = "资料记录已删除"
    elif not exists:
        note = "原件文件缺失"
    elif not active:
        note = "已停用"
    elif expired:
        note = "已过期"
    else:
        note = ""
    return {
        "id": int(link["id"]) if link.get("id") is not None else None,
        "projectId": int(link.get("project_id") or project_id),
        "outlineId": int(link.get("outline_id") or link.get("outlineId") or 0),
        "outlineCode": str(link.get("outline_code") or ""),
        "outlineTitle": str(link.get("outline_title") or ""),
        "outlineLevel": int(link.get("outline_level") or 0),
        "resourceKind": kind,
        "resourceId": rid,
        "category": kind,
        "categoryLabel": LINK_KINDS.get(kind, "资料"),
        "name": name,
        "ref": f"{LINK_KINDS.get(kind, '资料')}[{name}]",
        "exists": exists,
        "usable": usable,
        "note": note,
        "isGlobal": bool(row) and not bool(row.get("project_id")),
        "createdAt": str(link.get("created_at") or ""),
    }


def _chain_ids(conn, project_id: int, outline_id: int) -> list[int]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id,parent_id,level FROM bp_outline_items WHERE project_id=%s",
            (project_id,),
        )
        rows = {int(r["id"]): dict(r) for r in cur.fetchall()}
    current = rows.get(int(outline_id))
    if not current:
        raise LookupError("目录节点不存在")
    result: list[int] = []
    seen: set[int] = set()
    while current and int(current["id"]) not in seen:
        seen.add(int(current["id"]))
        if int(current.get("level") or 0) in {2, 3}:
            result.append(int(current["id"]))
        parent = current.get("parent_id")
        current = rows.get(int(parent)) if parent is not None else None
    return result


def inherited_links(conn, project_id: int, outline_id: int) -> list[dict]:
    ids = _chain_ids(conn, project_id, outline_id)
    if not ids:
        return []
    marks = ",".join(["%s"] * len(ids))
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT l.id,l.project_id,l.outline_id,l.resource_kind,l.resource_id,l.created_at,"
            f"o.code outline_code,o.title outline_title,o.level outline_level "
            f"FROM bp_outline_links l JOIN bp_outline_items o ON o.id=l.outline_id "
            f"WHERE l.project_id=%s AND l.outline_id IN ({marks}) ORDER BY o.level DESC,l.id",
            (project_id, *ids),
        )
        rows = [dict(r) for r in cur.fetchall()]
    by_kind: dict[str, set[int]] = {"template": set(), "asset": set()}
    for row in rows:
        if row.get("resource_kind") in by_kind:
            by_kind[row["resource_kind"]].add(int(row["resource_id"]))
    resources = {kind: _resource_rows(conn, project_id, kind, ids_) for kind, ids_ in by_kind.items()}
    return [_link_row(row, resources.get(str(row.get("resource_kind")), {}).get(int(row["resource_id"])), project_id) for row in rows]


def links_by_outline(conn, project_id: int) -> dict[int, list[dict]]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT l.id,l.project_id,l.outline_id,l.resource_kind,l.resource_id,l.created_at,"
            "o.code outline_code,o.title outline_title,o.level outline_level "
            "FROM bp_outline_links l JOIN bp_outline_items o ON o.id=l.outline_id "
            "WHERE l.project_id=%s ORDER BY o.level,l.id",
            (project_id,),
        )
        rows = [dict(r) for r in cur.fetchall()]
    ids = {"template": set(), "asset": set()}
    for row in rows:
        if row.get("resource_kind") in ids:
            ids[row["resource_kind"]].add(int(row["resource_id"]))
    resources = {kind: _resource_rows(conn, project_id, kind, values) for kind, values in ids.items()}
    out: dict[int, list[dict]] = {}
    for row in rows:
        link = _link_row(row, resources.get(str(row.get("resource_kind")), {}).get(int(row["resource_id"])), project_id)
        out.setdefault(int(row["outline_id"]), []).append(link)
    return out


def directory_block(links: list[dict]) -> str:
    if not links:
        return ""
    lines = [DIRECTORY_BLOCK_TITLE]
    for link in links:
        label = link.get("categoryLabel") or "资料"
        state = f"；当前不可用：{link['note']}" if not link.get("usable") else ""
        location = f"（来自目录 {link.get('outlineCode') or ''} {link.get('outlineTitle') or ''}".rstrip() + "）"
        lines.append(f"- @{label}[{link.get('name')}]{location}{state}")
    lines.append("以上为所属二级/三级目录固定关联的资料。生成本章时必须实际查阅并在正文中用于相关承诺、方案或证据；提示词缺口指出的缺失/停用/过期资料，请到“素材与证据”补充或修复。")
    return "\n".join(lines)


def _require_editor(conn, project_id: int) -> None:
    """Directory structure follows confirmation and cannot change after adoption."""
    with conn.cursor() as cur:
        cur.execute("SELECT stage FROM bp_projects WHERE id=%s", (project_id,))
        project = cur.fetchone()
        if not project:
            raise LookupError("项目不存在")
        if project["stage"] not in {"outline_candidate", "outline_confirmed", "writing", "review"}:
            raise ValueError("当前阶段不能修改目录结构")
        cur.execute(
            "SELECT COUNT(*) n FROM bp_outline_items WHERE project_id=%s AND accepted_version>0",
            (project_id,),
        )
        if int(cur.fetchone()["n"] or 0) > 0:
            raise ValueError("当前仍有已采纳章节，请先否决全部已采纳章节，再增删改目录")
        cur.execute(
            "SELECT id FROM bp_jobs WHERE project_id=%s AND status IN ('queued','running','paused') LIMIT 1",
            (project_id,),
        )
        if cur.fetchone():
            raise ValueError("有后台任务运行中或已暂停，请等待完成或在“任务管理”中取消后再修改目录")


def _outline_children(conn, project_id: int) -> tuple[list[dict], dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id,parent_id,code,title,level,order_index,requirement_id FROM bp_outline_items "
            "WHERE project_id=%s ORDER BY order_index,id FOR UPDATE",
            (project_id,),
        )
        rows = [dict(r) for r in cur.fetchall()]
    by_id = {int(r["id"]): r for r in rows}
    children: dict[int | None, list[dict]] = {}
    for row in rows:
        children.setdefault(row.get("parent_id"), []).append(row)
    for values in children.values():
        values.sort(key=lambda r: (int(r.get("order_index") or 0), int(r["id"])))
    return rows, by_id, children


def resequence_outline(conn, project_id: int) -> None:
    """Renumber codes from the actual parent tree and sibling order."""
    rows, by_id, children = _outline_children(conn, project_id)
    counter = 0

    def visit(parent: int | None, prefix: str) -> None:
        nonlocal counter
        for index, row in enumerate(children.get(parent, []), 1):
            counter += 1
            code = str(index) if parent is None else f"{prefix}.{index}"
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE bp_outline_items SET code=%s,order_index=%s WHERE id=%s AND project_id=%s",
                    (code, counter, row["id"], project_id),
                )
            visit(int(row["id"]), code)

    visit(None, "")


def add_outline_item(project_id: int, parent_id: int | None, title: str) -> dict:
    title = str(title or "").strip()
    if not title:
        raise ValueError("章节标题不能为空")
    if len(title) > 500:
        raise ValueError("章节标题不能超过 500 字")
    with transaction() as conn:
        _require_editor(conn, project_id)
        rows, by_id, children = _outline_children(conn, project_id)
        if parent_id is not None:
            parent = by_id.get(int(parent_id))
            if not parent:
                raise LookupError("上级目录不存在")
            level = int(parent["level"]) + 1
            if level > 5:
                raise ValueError("目录最多支持五级，五级章节下不能再添加子章节")
            siblings = children.get(int(parent_id), [])
        else:
            level = 1
            siblings = children.get(None, [])
        order = max([int(r.get("order_index") or 0) for r in siblings] or [0]) + 1
        now = utcnow()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO bp_outline_items(project_id,parent_id,requirement_id,code,title,level,"
                "order_index,origin,status,accepted_version,created_at,updated_at) "
                "VALUES(%s,%s,NULL,'待编号',%s,%s,%s,'human','candidate',0,%s,%s)",
                (project_id, parent_id, title, level, order, now, now),
            )
            item_id = int(cur.lastrowid)
        resequence_outline(conn, project_id)
        # Structural changes after a confirmed skeleton require re-confirmation.
        with conn.cursor() as cur:
            cur.execute("UPDATE bp_projects SET stage='outline_candidate',updated_at=%s WHERE id=%s", (now, project_id))
        event(conn, project_id, "outline_edited", f"已新增目录：{title}")
    return next(x for x in outline_snapshot(project_id) if int(x["id"]) == item_id)


def _descendants(children: dict, root_id: int) -> list[int]:
    out, stack = [], [int(root_id)]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        out.append(current)
        for child in children.get(current, []):
            stack.append(int(child["id"]))
    return out


def remove_outline_item(project_id: int, item_id: int) -> dict:
    with transaction() as conn:
        _require_editor(conn, project_id)
        rows, by_id, children = _outline_children(conn, project_id)
        item = by_id.get(int(item_id))
        if not item:
            raise LookupError("目录节点不存在")
        ids = _descendants(children, int(item_id))
        if any(by_id[i].get("requirement_id") is not None for i in ids if i in by_id):
            raise ValueError("该分支承载技术规范书条款，不能删除；请保留以维持技术条款映射")
        marks = ",".join(["%s"] * len(ids))
        with conn.cursor() as cur:
            # There is intentionally no FK from candidates to the outline tree
            # (history must survive when an outline is rebuilt). Remove a
            # discarded draft branch explicitly while it is still unadopted.
            cur.execute(f"DELETE FROM bp_candidates WHERE project_id=%s AND section_id IN ({marks})", (project_id, *ids))
            cur.execute(f"DELETE FROM bp_outline_items WHERE project_id=%s AND id IN ({marks})", (project_id, *ids))
        resequence_outline(conn, project_id)
        with conn.cursor() as cur:
            cur.execute("UPDATE bp_projects SET stage='outline_candidate',updated_at=%s WHERE id=%s", (utcnow(), project_id))
        event(conn, project_id, "outline_edited", f"已删除未采纳目录分支：{item['title']}（{len(ids)} 个节点）")
    return {"deleted": True, "deletedNodes": len(ids)}


def move_outline_item(project_id: int, item_id: int, direction: str) -> dict:
    if direction not in {"up", "down"}:
        raise ValueError("移动方向只能是上移或下移")
    with transaction() as conn:
        _require_editor(conn, project_id)
        rows, by_id, children = _outline_children(conn, project_id)
        item = by_id.get(int(item_id))
        if not item:
            raise LookupError("目录节点不存在")
        siblings = children.get(item.get("parent_id"), [])
        index = next((i for i, row in enumerate(siblings) if int(row["id"]) == int(item_id)), -1)
        target = index - 1 if direction == "up" else index + 1
        if index < 0 or target < 0 or target >= len(siblings):
            raise ValueError("已经到可移动边界")
        now = utcnow()
        with conn.cursor() as cur:
            cur.execute("UPDATE bp_outline_items SET order_index=%s,updated_at=%s WHERE id=%s", (int(siblings[target].get("order_index") or 0), now, siblings[index]["id"]))
            cur.execute("UPDATE bp_outline_items SET order_index=%s,updated_at=%s WHERE id=%s", (int(siblings[index].get("order_index") or 0), now, siblings[target]["id"]))
        resequence_outline(conn, project_id)
        with conn.cursor() as cur:
            cur.execute("UPDATE bp_projects SET stage='outline_candidate',updated_at=%s WHERE id=%s", (now, project_id))
        event(conn, project_id, "outline_edited", f"已调整目录顺序：{item['title']}")
    return next(x for x in outline_snapshot(project_id) if int(x["id"]) == int(item_id))


def reparent_outline_item(
    project_id: int, item_id: int, parent_id: int | None, before_id: int | None
) -> dict:
    """Move a directory subtree under a new parent and optionally before a sibling.

    The directory is the authoring skeleton: moving an item must preserve all
    existing requirement mappings and never change candidate/export history.
    Only linked template/asset constraints (levels 2 and 3) can reject a move;
    the user can unlink then move.  A moved subtree is renumbered from its real
    parent links and the stage returns to outline_candidate for re-confirmation.
    """
    with transaction() as conn:
        _require_editor(conn, project_id)
        rows, by_id, children = _outline_children(conn, project_id)
        item = by_id.get(int(item_id))
        if not item:
            raise LookupError("目录节点不存在")
        new_parent = by_id.get(int(parent_id)) if parent_id is not None else None
        if parent_id is not None and not new_parent:
            raise LookupError("目标上级目录不存在")
        if parent_id is not None and int(parent_id) == int(item_id):
            raise ValueError("不能把章节目录移动到自身之下")
        descendants = _descendants(children, int(item_id))
        if parent_id is not None and int(parent_id) in descendants:
            raise ValueError("不能把章节目录移动到自己的子章节之下")
        old_level = int(item["level"])
        new_level = 1 if new_parent is None else int(new_parent["level"]) + 1
        depth_under = max((int(by_id[i]["level"]) - old_level for i in descendants if i in by_id), default=0)
        if new_level + depth_under > 5:
            raise ValueError("移动后目录将超过五级，请先压缩子章节结构")
        with conn.cursor() as cur:
            cur.execute(
                "SELECT outline_id FROM bp_outline_links WHERE project_id=%s",
                (project_id,),
            )
            linked_ids = {int(r["outline_id"]) for r in cur.fetchall()}
        for node_id in descendants:
            node = by_id.get(node_id)
            if not node:
                continue
            resulting = new_level + (int(node["level"]) - old_level)
            if node_id in linked_ids and resulting not in {2, 3}:
                raise ValueError(
                    f"章节 {node.get('code') or ''} 带有模板/素材关联；关联仅适用于二级、三级目录。请先解除关联再调整层级"
                )

        new_siblings = [r for r in children.get(parent_id, []) if int(r["id"]) != int(item_id)]
        if before_id is not None:
            target = by_id.get(int(before_id))
            if not target or target.get("parent_id") != parent_id:
                raise ValueError("拖放位置与目标目录不在同一级，请刷新后重试")
            insert_at = next((i for i, row in enumerate(new_siblings) if int(row["id"]) == int(before_id)), None)
            if insert_at is None:
                raise ValueError("拖放目标不存在，请刷新后重试")
        else:
            insert_at = len(new_siblings)
        new_siblings.insert(insert_at, item)
        now = utcnow()
        with conn.cursor() as cur:
            # First make the relative sibling ordering explicit, then rewrite
            # every code/order from the real tree.  There is no unique index
            # on order_index, so the intermediate values are safe.
            for pos, sibling in enumerate(new_siblings, 1):
                cur.execute(
                    "UPDATE bp_outline_items SET order_index=%s,updated_at=%s WHERE id=%s AND project_id=%s",
                    (pos, now, sibling["id"], project_id),
                )
            cur.execute(
                "UPDATE bp_outline_items SET parent_id=%s,level=%s,updated_at=%s WHERE id=%s AND project_id=%s",
                (parent_id, new_level, now, item_id, project_id),
            )
            for node_id in descendants:
                node = by_id.get(node_id)
                if not node:
                    continue
                resulting = new_level + (int(node["level"]) - old_level)
                cur.execute(
                    "UPDATE bp_outline_items SET level=%s,updated_at=%s WHERE id=%s AND project_id=%s",
                    (resulting, now, node_id, project_id),
                )
        resequence_outline(conn, project_id)
        with conn.cursor() as cur:
            cur.execute("UPDATE bp_projects SET stage='outline_candidate',updated_at=%s WHERE id=%s", (now, project_id))
        event(conn, project_id, "outline_edited", f"已拖动目录：{item['title']} → 父章节 #{parent_id if parent_id is not None else '顶层'}")
    return next(x for x in outline_snapshot(project_id) if int(x["id"]) == int(item_id))


def outline_snapshot(project_id: int) -> list[dict]:
    from .outline import list_outline
    return list_outline(project_id)


def add_outline_link(project_id: int, outline_id: int, resource_kind: str, resource_id: int) -> dict:
    if resource_kind not in LINK_KINDS:
        raise ValueError("只能关联参考模板或企业素材")
    rid = int(resource_id)
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id,level,code,title FROM bp_outline_items WHERE id=%s AND project_id=%s", (outline_id, project_id))
            outline = cur.fetchone()
            if not outline:
                raise LookupError("目录节点不存在")
            if int(outline["level"]) not in {2, 3}:
                raise ValueError("只允许二级、三级目录关联参考模板或企业素材")
        resources = _resource_rows(conn, project_id, resource_kind, {rid})
        resource = resources.get(rid)
        if not resource:
            raise LookupError("要关联的模板或素材不存在")
        if resource.get("status") != "active":
            raise ValueError("已停用的资料不能新增关联")
        if not _safe_rel_exists(resource.get("stored_rel")):
            raise ValueError("资料原件缺失，不能建立关联；请先补传文件")
        if resource_kind == "asset" and resource.get("valid_until") and str(resource["valid_until"]) < str(date.today()):
            raise ValueError("已过期的素材不能新增关联")
        now = utcnow()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO bp_outline_links(project_id,outline_id,resource_kind,resource_id,created_at) "
                "VALUES(%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE created_at=VALUES(created_at)",
                (project_id, outline_id, resource_kind, rid, now),
            )
            cur.execute(
                "SELECT id FROM bp_outline_links WHERE outline_id=%s AND resource_kind=%s AND resource_id=%s",
                (outline_id, resource_kind, rid),
            )
            link_id = int(cur.fetchone()["id"])
        event(conn, project_id, "outline_link_changed", f"目录 {outline['code']} 已关联{LINK_KINDS[resource_kind]}：{_ref_name(resource.get('title') or resource.get('original_name'), resource_kind, rid)}")
        link = next(l for l in inherited_links(conn, project_id, outline_id) if int(l["id"]) == link_id)
    return link


def remove_outline_link(project_id: int, outline_id: int, link_id: int) -> dict:
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_outline_links WHERE id=%s AND project_id=%s AND outline_id=%s", (link_id, project_id, outline_id))
            row = cur.fetchone()
            if not row:
                raise LookupError("目录关联不存在")
            cur.execute("DELETE FROM bp_outline_links WHERE id=%s", (link_id,))
        event(conn, project_id, "outline_link_changed", f"已移除目录 {outline_id} 的资料关联")
    return {"deleted": True}


def remove_links_for_resource(conn, resource_kind: str, resource_id: int) -> None:
    if resource_kind not in LINK_KINDS:
        return
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM bp_outline_links WHERE resource_kind=%s AND resource_id=%s",
            (resource_kind, int(resource_id)),
        )
