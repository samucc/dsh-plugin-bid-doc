"""Reusable review-policy templates (M23).

The built-in library is a starting point distilled from ``bid-doc-writer`` v22.
It is deliberately NOT applied to any project automatically.  A reviewer must
copy/apply a template, check thresholds against the actual tender document,
record the source and save.  Editing/deleting a template never rewrites an
already-saved project policy (that policy is a snapshot).
"""
from __future__ import annotations

import json
from typing import Any

from .db import event, iso, transaction, utcnow
from .governance import MAX_POLICY_BYTES, get_policy, normalize_policy, save_policy


SKILL_SOURCE = (
    "默认建议来自 bid-doc-writer 技能 v22 的附录G/I与 G19/G20/G23/G31/G32/G33/G34 说明；"
    "不是采购文件本身，使用前须按本项目评分办法、规范书和投标人制度复核并改写依据。"
)


def _builtin(key: str, name: str, description: str, policy: dict, source_note: str) -> dict:
    return {
        "builtin_key": key,
        "name": name,
        "description": description,
        "policy": policy,
        "source_note": source_note,
        "scope": "global",
        "builtin": 1,
        "enabled": 1,
        "created_by": "系统预置",
    }


# ---------------------------------------------------------------------------
# 默认策略：只采用技能中写明门禁口径的阈值；不替项目猜“评分要素/标准节名/禁用旧词”。
# ---------------------------------------------------------------------------
DEFAULT_POLICY_TEMPLATES: list[dict] = [
    _builtin(
        "bid-doc-v22-response-baseline",
        "服务类 v22 · 起稿质量推荐基线",
        "推荐起点：应答 120–350 字且四类线索（人/岗、工具/产出、时点/频次、后果）；"
        "紧凑响应≤120 字、短条目≤100 字；二级条目≤90；先拦截通用占位词。"
        "适用于数据服务/运维/维保等按条应答服务类项目，不要盲目用于采购平台的格式条款。",
        {
            "version": 1,
            "G5": {
                "forbidden": [
                    {"name": "待补充", "scope": "all"},
                    {"name": "待填写", "scope": "all"},
                    {"name": "待定", "scope": "all"},
                    {"name": "TODO", "scope": "all"},
                ]
            },
            "G19": {"enforce": True, "minChars": 120, "maxChars": 350, "minCues": 4},
            "G32": {"maxChars": 120},
            "G33": {"maxChars": 100},
            "G34": {"maxLeafSections": 90},
        },
        SKILL_SOURCE + " 词表仅列通用占位词，旧项目人名/地名/编号仍须人工补到禁用词。",
    ),
    _builtin(
        "bid-doc-v22-scoring-strength",
        "服务类 v22 · 评分要素与篇幅强审",
        "按评分要素原名/别名核对目录落点（命中率≥90%），评分要素节≥800字、"
        "内容表≥1、核心节≥3000字；根章字表数按技能强审口径（≥15000字/≥15表，核心≥30000字）汇总。"
        "系统尚不能按不同根章设置不同阈值，也不单列图片数；启用后请逐项配置/复核。",
        {
            "version": 1,
            "G17": {"elements": [], "minMatchRatio": 0.9},
            "G20": {"minChars": 800, "minTables": 1, "coreMinChars": 3000, "coreMinTables": 1},
            "G26": {"minChars": 15000, "minTables": 15, "coreMinChars": 30000},
        },
        SKILL_SOURCE + " 本模板启用 G17/G20/G26 的阈值建议，要素名单先从采购文件评分表核对后确认。",
    ),
    _builtin(
        "bid-doc-v22-evidence-chain",
        "服务类 v22 · 证据链与素材继承",
        "适合有往期同题成稿、软著和自主产品证据的投标人。建议往期同题成稿节级继承率≥70%；"
        "软著/知识产权至少1项成节、自主产品至少1项成节。需先上传往期成稿并登记结构化证据才可判定。",
        {
            "version": 1,
            "G23": {"minInheritanceRatio": 0.7},
            "G31": {"minIpSections": 1, "minProductSections": 1},
        },
        SKILL_SOURCE + " G31 的最低节数为保守起点，采购文件要求的数量/页数须另行设置并核对；系统只做台账核对，不认证权属。",
    ),
    _builtin(
        "bid-doc-v22-internal-similarity",
        "服务类 v22 · 内部近重复辅助检查",
        "辅助质检：已采纳长章节两两局部三元组相似度阈值0.72。只查本系统内相似，"
        "不是外部查重库，不检查设备/IP/制作机器；不得把自动通过当作无雷同证明。",
        {"version": 1, "G6": {"maxPairSimilarity": 0.72}},
        SKILL_SOURCE + " 内部相似度是系统实现口径而非外部查重阈值，仅作自查线索。",
    ),
]


def _text(value: Any, name: str, limit: int, *, required: bool = True) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{name} 必须是字符串")
    value = value.strip()
    if required and not value:
        raise ValueError(f"{name} 不能为空")
    if len(value) > limit:
        raise ValueError(f"{name} 不能超过 {limit} 字")
    return value


def _policy(value: Any) -> tuple[dict, str]:
    try:
        policy = normalize_policy(value if value is not None else {})
    except ValueError as exc:
        raise ValueError(f"策略配置：{exc}") from exc
    rendered = json.dumps(policy, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if len(rendered.encode("utf-8")) > MAX_POLICY_BYTES:
        raise ValueError("规则策略超过大小上限")
    return policy, rendered


def _note_for(policy: dict, source_note: str) -> str:
    if len(policy) > 1 and not source_note:
        raise ValueError("模板包含规则阈值/词表，必须填写依据出处（sourceNote）")
    return source_note


def _row(row: dict) -> dict:
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "description": row.get("description") or "",
        "policy": json.loads(row.get("policy_json") or "{}"),
        "sourceNote": row.get("source_note") or "",
        "scope": row.get("scope") or "project",
        "global": (row.get("scope") or "") == "global",
        "projectId": row.get("project_id"),
        "builtin": bool(row.get("builtin")),
        "enabled": bool(row.get("enabled")),
        "builtinKey": row.get("builtin_key") or "",
        "createdBy": row.get("created_by") or "",
        "createdAt": iso(row.get("created_at")),
        "updatedAt": iso(row.get("updated_at")),
    }


def seed_builtin_policy_templates() -> None:
    """Install the initial library once; later user edits/deletes survive restart."""
    seed_key = "bid-doc-v22-defaults-1"
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT seed_key FROM bp_policy_template_seeds WHERE seed_key=%s", (seed_key,))
            if cur.fetchone():
                return
            now = utcnow()
            for item in DEFAULT_POLICY_TEMPLATES:
                policy, rendered = _policy(item["policy"])
                _note_for(policy, item["source_note"])
                cur.execute(
                    "INSERT IGNORE INTO bp_policy_templates "
                    "(builtin_key,name,description,policy_json,source_note,scope,project_id,builtin,enabled,created_by,created_at,updated_at) "
                    "VALUES (%s,%s,%s,%s,%s,'global',NULL,1,1,%s,%s,%s)",
                    (item["builtin_key"], item["name"], item["description"], rendered,
                     item["source_note"], item["created_by"], now, now),
                )
            cur.execute(
                "INSERT INTO bp_policy_template_seeds(seed_key,applied_at) VALUES(%s,%s)",
                (seed_key, now),
            )


def list_policy_templates(project_id: int | None = None, *, include_disabled: bool = True) -> list[dict]:
    with transaction() as conn:
        with conn.cursor() as cur:
            if project_id is not None:
                sql = "SELECT * FROM bp_policy_templates WHERE (scope='global' OR project_id=%s)"
                args: list[Any] = [int(project_id)]
            else:
                sql = "SELECT * FROM bp_policy_templates WHERE scope='global'"
                args = []
            if not include_disabled:
                sql += " AND enabled=1"
            sql += " ORDER BY enabled DESC, builtin DESC, scope='global' DESC, updated_at DESC, id DESC"
            cur.execute(sql, args)
            return [_row(row) for row in cur.fetchall()]


def get_policy_template(template_id: int) -> dict | None:
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_policy_templates WHERE id=%s", (int(template_id),))
            row = cur.fetchone()
            return _row(row) if row else None


def _validate_scope(body: dict, *, existing: dict | None = None) -> tuple[str, int | None]:
    scope = str(body.get("scope") or (existing["scope"] if existing else "project"))
    if scope not in {"project", "global"}:
        raise ValueError("scope 只支持 project 或 global")
    raw_project = body.get("projectId")
    if raw_project in (None, ""):
        raw_project = existing.get("projectId") if existing else None
    if scope == "global":
        return "global", None
    if raw_project in (None, ""):
        raise ValueError("项目专用模板必须指定 projectId")
    project_id = int(raw_project)
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM bp_projects WHERE id=%s", (project_id,))
            if not cur.fetchone():
                raise ValueError("模板所属项目不存在")
    return "project", project_id


def _name(value: Any, *, required: bool = True) -> str:
    return _text(value, "模板名称", 200, required=required)


def create_policy_template(body: dict) -> dict:
    body = body or {}
    name = _name(body.get("name"))
    description = _text(body.get("description"), "模板说明", 2000, required=False)
    scope, project_id = _validate_scope(body)
    policy, rendered = _policy(body.get("policy") if "policy" in body else body)
    note = _note_for(policy, _text(body.get("sourceNote"), "依据出处", 800, required=False))
    created_by = _text(body.get("createdBy") or body.get("updatedBy") or "项目复核人", "创建人", 120, required=False)
    now = utcnow()
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO bp_policy_templates "
                "(name,description,policy_json,source_note,scope,project_id,builtin,enabled,created_by,created_at,updated_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,0,1,%s,%s,%s)",
                (name, description, rendered, note, scope, project_id, created_by, now, now),
            )
            new_id = int(cur.lastrowid)
            if project_id:
                event(conn, project_id, "policy_template_created", f"新建评审策略模板《{name}》")
            cur.execute("SELECT * FROM bp_policy_templates WHERE id=%s", (new_id,))
            return _row(cur.fetchone())


def update_policy_template(template_id: int, body: dict) -> dict:
    body = body or {}
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_policy_templates WHERE id=%s", (int(template_id),))
            row = cur.fetchone()
            if not row:
                raise LookupError("策略模板不存在")
            existing = _row(row)
    name = _name(body.get("name"), required=False) or existing["name"]
    description = _text(body.get("description", existing["description"]), "模板说明", 2000, required=False)
    source = body.get("sourceNote", existing["sourceNote"])
    source = _text(source, "依据出处", 800, required=False)
    raw_policy = body.get("policy", existing["policy"])
    policy, rendered = _policy(raw_policy)
    note = _note_for(policy, source)
    scope, project_id = _validate_scope(body, existing=existing)
    enabled = existing["enabled"] if "enabled" not in body else bool(body["enabled"])
    builtin = 1 if existing["builtin"] else 0
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE bp_policy_templates SET name=%s,description=%s,policy_json=%s,source_note=%s,"
                "scope=%s,project_id=%s,builtin=%s,enabled=%s,updated_at=%s WHERE id=%s",
                (name, description, rendered, note, scope, project_id, builtin, 1 if enabled else 0, utcnow(), int(template_id)),
            )
            if project_id:
                event(conn, project_id, "policy_template_updated", f"修改评审策略模板《{name}》")
            cur.execute("SELECT * FROM bp_policy_templates WHERE id=%s", (int(template_id),))
            return _row(cur.fetchone())


def delete_policy_template(template_id: int) -> dict:
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_policy_templates WHERE id=%s", (int(template_id),))
            row = cur.fetchone()
            if not row:
                raise LookupError("策略模板不存在")
            cur.execute("DELETE FROM bp_policy_templates WHERE id=%s", (int(template_id),))
            if row.get("project_id"):
                event(conn, int(row["project_id"]), "policy_template_deleted", f"删除评审策略模板《{row['name']}》")
            return {"id": int(template_id), "deleted": True}


def apply_policy_template(template_id: int, project_id: int, body: dict | None = None) -> dict:
    body = body or {}
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_policy_templates WHERE id=%s", (int(template_id),))
            row = cur.fetchone()
            if not row:
                raise LookupError("策略模板不存在")
            if not row.get("enabled"):
                raise ValueError("该模板已停用，请先启用再应用")
            if row.get("scope") != "global" and int(row.get("project_id") or 0) != int(project_id):
                raise PermissionError("该模板属于其他项目，不能应用到当前项目")
            cur.execute("SELECT name FROM bp_projects WHERE id=%s", (int(project_id),))
            project = cur.fetchone()
            if not project:
                raise LookupError("项目不存在")
            item = _row(row)
    note = item["sourceNote"]
    applied_note = (note + " ｜ 已应用模板《" + item["name"] + "》，请核对并补充本项目依据。")[:800]
    saved = save_policy(
        int(project_id),
        {"policy": item["policy"], "sourceNote": applied_note,
         "updatedBy": body.get("updatedBy") or body.get("actor") or "项目复核人"},
    )
    with transaction() as conn:
        event(conn, int(project_id), "review_policy_applied",
              f"已从策略模板《{item['name']}》应用到项目评审策略")
    return saved
