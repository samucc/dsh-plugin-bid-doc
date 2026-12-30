"""Project-scoped writing model profiles (M28).

DSH owns provider accounts and secrets.  This module only stores safe
public route identifiers plus generation parameters that are copied into each
new model-call row.  Credentials must never be written to the bid database or
sent to the browser.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from .db import event, iso, utcnow


DEFAULT_CONFIG_NAME = "默认写作配置"
DEFAULT_MAX_TOKENS = 16000
MIN_MAX_TOKENS = 1024
MAX_MAX_TOKENS = 65536
REASONING_EFFORTS = ("auto", "off", "low", "medium", "high")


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


def _max_tokens(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("最大输出 token 必须是整数")
    if value in (None, ""):
        raise ValueError("最大输出 token 不能为空")
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError("最大输出 token 必须是整数")
        number = int(value)
    elif isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().lstrip("+-").isdigit():
        number = int(value.strip())
    else:
        raise ValueError("最大输出 token 必须是整数")
    if number < MIN_MAX_TOKENS or number > MAX_MAX_TOKENS:
        raise ValueError(f"最大输出 token 须在 {MIN_MAX_TOKENS}–{MAX_MAX_TOKENS} 之间")
    return number


def _temperature(value: Any) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ValueError("温度必须是数字或留空")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("温度必须是数字或留空") from exc
    if number != number or number < 0 or number > 2:
        raise ValueError("温度须在 0–2 之间，或留空使用平台默认值")
    return round(number, 2)


def _reasoning(value: Any) -> str:
    text = str(value or "auto").strip().lower()
    if text not in REASONING_EFFORTS:
        raise ValueError("思考强度只能是自动、关闭、低、中、高")
    return text


def _row(row: dict) -> dict:
    return {
        "id": int(row["id"]),
        "projectId": int(row["project_id"]),
        "name": row["name"],
        "provider": row["provider"],
        "model": row["model"],
        "maxTokens": int(row["max_tokens"]),
        "temperature": None if row.get("temperature") is None else float(row["temperature"]),
        "reasoningEffort": row.get("reasoning_effort") or "auto",
        "active": bool(row.get("is_active")),
        "createdAt": iso(row.get("created_at")),
        "updatedAt": iso(row.get("updated_at")),
    }


def list_model_configs(cur, project_id: int) -> list[dict]:
    cur.execute(
        "SELECT * FROM bp_model_configs WHERE project_id=%s ORDER BY is_active DESC,id",
        (project_id,),
    )
    return [_row(row) for row in cur.fetchall()]


def active_model_config(conn_or_cur, project_id: int) -> dict | None:
    cur = conn_or_cur.cursor() if hasattr(conn_or_cur, "cursor") else conn_or_cur
    cur.execute(
        "SELECT * FROM bp_model_configs WHERE project_id=%s AND is_active=1 ORDER BY id LIMIT 1",
        (project_id,),
    )
    row = cur.fetchone()
    return _row(row) if row else None


def seed_default_config(cur, project_id: int) -> None:
    """Create one active profile from legacy project route when none exists."""
    cur.execute("SELECT * FROM bp_projects WHERE id=%s", (project_id,))
    project = cur.fetchone()
    if not project:
        return
    cur.execute("SELECT COUNT(*) n FROM bp_model_configs WHERE project_id=%s", (project_id,))
    if int(cur.fetchone()["n"]):
        return
    provider = str(project.get("model_provider") or "").strip()
    model = str(project.get("model_id") or "").strip()
    if not provider or not model:
        return
    now = utcnow()
    cur.execute(
        "INSERT INTO bp_model_configs(project_id,name,provider,model,max_tokens,temperature,"
        "reasoning_effort,is_active,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,NULL,'auto',1,%s,%s)",
        (project_id, DEFAULT_CONFIG_NAME, provider, model, DEFAULT_MAX_TOKENS, now, now),
    )


def _config_for(cur, project_id: int, config_id: int, *, lock: bool = False) -> dict:
    cur.execute(
        "SELECT * FROM bp_model_configs WHERE id=%s AND project_id=%s" + (" FOR UPDATE" if lock else ""),
        (config_id, project_id),
    )
    row = cur.fetchone()
    if not row:
        raise LookupError("模型配置不存在或不属于当前项目")
    return row


def _ensure_unique_name(cur, project_id: int, name: str, *, exclude_id: int | None = None) -> None:
    sql = "SELECT id FROM bp_model_configs WHERE project_id=%s AND name=%s"
    params: list[Any] = [project_id, name]
    if exclude_id is not None:
        sql += " AND id<>%s"
        params.append(exclude_id)
    cur.execute(sql, params)
    if cur.fetchone():
        raise ValueError("同名模型配置已存在，请换一个名称")


def _mirror_project(cur, project_id: int, config: dict | None, *, now) -> None:
    cur.execute(
        "UPDATE bp_projects SET model_provider=%s,model_id=%s,updated_at=%s WHERE id=%s",
        ((config or {}).get("provider") or "", (config or {}).get("model") or "", now, project_id),
    )


def create_model_config(cur, project_id: int, body: dict) -> dict:
    name = _text(body.get("name"), "配置名称", 120)
    provider = _text(body.get("provider"), "模型供应商", 80)
    model = _text(body.get("model"), "模型标识", 160)
    max_tokens = _max_tokens(body.get("maxTokens", DEFAULT_MAX_TOKENS))
    temperature = _temperature(body.get("temperature"))
    reasoning = _reasoning(body.get("reasoningEffort"))
    _ensure_unique_name(cur, project_id, name)
    cur.execute("SELECT COUNT(*) n FROM bp_model_configs WHERE project_id=%s", (project_id,))
    first = int(cur.fetchone()["n"]) == 0
    now = utcnow()
    cur.execute(
        "INSERT INTO bp_model_configs(project_id,name,provider,model,max_tokens,temperature,"
        "reasoning_effort,is_active,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (project_id, name, provider, model, max_tokens, temperature, reasoning, 1 if first else 0, now, now),
    )
    config_id = cur.lastrowid
    if first or bool(body.get("activate")):
        cur.execute("UPDATE bp_model_configs SET is_active=0 WHERE project_id=%s AND id<>%s", (project_id, config_id))
        cur.execute("UPDATE bp_model_configs SET is_active=1 WHERE id=%s", (config_id,))
        _mirror_project(cur, project_id, {"provider": provider, "model": model}, now=now)
    event(cur.connection, project_id, "model_config_created",
          f"已新增写作模型配置「{name}」" + ("并启用" if first or bool(body.get("activate")) else ""))
    return _row(_config_for(cur, project_id, config_id))


def update_model_config(cur, project_id: int, config_id: int, body: dict) -> dict:
    row = _config_for(cur, project_id, config_id, lock=True)
    name = _text(body["name"], "配置名称", 120) if "name" in body else row["name"]
    provider = _text(body["provider"], "模型供应商", 80) if "provider" in body else row["provider"]
    model = _text(body["model"], "模型标识", 160) if "model" in body else row["model"]
    max_tokens = _max_tokens(body["maxTokens"]) if "maxTokens" in body else int(row["max_tokens"])
    temperature = _temperature(body["temperature"]) if "temperature" in body else (
        None if row.get("temperature") is None else float(row["temperature"]))
    reasoning = _reasoning(body["reasoningEffort"]) if "reasoningEffort" in body else (
        row.get("reasoning_effort") or "auto")
    _ensure_unique_name(cur, project_id, name, exclude_id=config_id)
    now = utcnow()
    cur.execute(
        "UPDATE bp_model_configs SET name=%s,provider=%s,model=%s,max_tokens=%s,temperature=%s,"
        "reasoning_effort=%s,updated_at=%s WHERE id=%s AND project_id=%s",
        (name, provider, model, max_tokens, temperature, reasoning, now, config_id, project_id),
    )
    if bool(row["is_active"]):
        _mirror_project(cur, project_id, {"provider": provider, "model": model}, now=now)
    event(cur.connection, project_id, "model_config_updated", f"已修改写作模型配置「{name}」")
    return _row(_config_for(cur, project_id, config_id))


def activate_model_config(cur, project_id: int, config_id: int) -> dict:
    row = _config_for(cur, project_id, config_id, lock=True)
    now = utcnow()
    cur.execute("UPDATE bp_model_configs SET is_active=0 WHERE project_id=%s AND id<>%s", (project_id, config_id))
    cur.execute("UPDATE bp_model_configs SET is_active=1,updated_at=%s WHERE id=%s", (now, config_id))
    _mirror_project(cur, project_id, row, now=now)
    event(cur.connection, project_id, "model_config_activated", f"已启用写作模型配置「{row['name']}」")
    return _row(_config_for(cur, project_id, config_id))


def delete_model_config(cur, project_id: int, config_id: int) -> dict | None:
    row = _config_for(cur, project_id, config_id, lock=True)
    was_active = bool(row["is_active"])
    now = utcnow()
    cur.execute("DELETE FROM bp_model_configs WHERE id=%s AND project_id=%s", (config_id, project_id))
    replacement = None
    if was_active:
        cur.execute(
            "SELECT * FROM bp_model_configs WHERE project_id=%s ORDER BY id LIMIT 1 FOR UPDATE",
            (project_id,),
        )
        replacement = cur.fetchone()
        if replacement:
            cur.execute("UPDATE bp_model_configs SET is_active=1,updated_at=%s WHERE id=%s",
                        (now, replacement["id"]))
            _mirror_project(cur, project_id, replacement, now=now)
        else:
            _mirror_project(cur, project_id, None, now=now)
    event(cur.connection, project_id, "model_config_deleted", f"已删除写作模型配置「{row['name']}」")
    return _row(replacement) if replacement else None


def sync_active_config_from_project(cur, project_id: int, provider: str, model: str) -> None:
    """Keep the active profile consistent with the legacy project settings."""
    cur.execute(
        "SELECT * FROM bp_model_configs WHERE project_id=%s AND is_active=1 ORDER BY id LIMIT 1 FOR UPDATE",
        (project_id,),
    )
    active = cur.fetchone()
    now = utcnow()
    if active:
        if provider and model:
            cur.execute("UPDATE bp_model_configs SET provider=%s,model=%s,updated_at=%s WHERE id=%s",
                        (provider, model, now, active["id"]))
        else:
            cur.execute("UPDATE bp_model_configs SET is_active=0,updated_at=%s WHERE id=%s",
                        (now, active["id"]))
    elif provider and model:
        cur.execute("SELECT COUNT(*) n FROM bp_model_configs WHERE project_id=%s", (project_id,))
        if int(cur.fetchone()["n"]) == 0:
            seed_default_config(cur, project_id)
