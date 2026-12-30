"""M22 task diagnostics, per-unit progress, and context compression metadata.

The WYSIWYG task center must explain *where* a generation task stopped and
what the model was actually asked to process.  These values are derived from
the durable job plan, candidate rows and model-call journal, so a page refresh
or an engine restart does not lose the diagnosis.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from .config import settings
from .db import iso, utcnow

GENERATION_KINDS = {"generate_sections", "generate_all"}
UNIT_LABELS = {
    "done": "已生成任务内候选",
    "running": "正在生成",
    "pending": "待生成",
    "failed": "生成失败",
    "cancelled": "已取消",
    "skipped": "此前已完成，跳过",
    "interrupted": "执行中断",
    "missing": "未找到任务内候选",
}
STATUS_LABELS = {
    "queued": "排队中", "running": "运行中", "paused": "已暂停", "succeeded": "已完成",
    "failed": "失败", "cancelled": "已取消",
}
CONTEXT_ROUND_LABEL = {1: "首次压缩", 2: "进一步压缩", 3: "深度压缩"}


def _json_obj(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        result = json.loads(value)
        return result if isinstance(result, dict) else {}
    except Exception:
        return {}


def clamp_scale(value: Any) -> float:
    try:
        scale = float(value)
    except (TypeError, ValueError):
        scale = 0.55
    return max(0.30, min(0.95, round(scale, 2)))


def request_context_compaction(payload: dict, requested_scale: Any = None) -> dict:
    """Return updated compaction metadata for the *next* run of this job.

    Repeating a compact retry must make the request tighter rather than reusing
    an already-failed budget.  At most 0.30 of the peripheral reference budgets
    remains, so mandatory facts, requirements and confirmed names stay intact.
    """
    payload = payload if isinstance(payload, dict) else {}
    previous = _json_obj(payload.get("contextCompaction"))
    base = clamp_scale(requested_scale) if requested_scale not in (None, "") else 0.55
    old_scale = previous.get("scale")
    try:
        old_value = float(old_scale) if old_scale is not None else None
    except (TypeError, ValueError):
        old_value = None
    if old_value is not None and base >= old_value:
        base = max(0.30, round(old_value * 0.75, 2))
    now = iso(utcnow())
    info = {
        "mode": "extractive_reference_budget",
        "scale": round(base, 2),
        "percent": int(round(base * 100)),
        "round": int(previous.get("round") or 0) + 1,
        "previousScale": old_value,
        "requestedAt": now,
        "appliedAt": None,
        "keeps": ["已确认底册事实", "强制技术条款", "已确认写作名单", "已成功生成的候选"],
        "reduces": ["企业素材与模板节选", "结构化证据节选", "OCR证据节选", "写作提示词与模板参考节选"],
    }
    info["label"] = CONTEXT_ROUND_LABEL.get(info["round"], "再次压缩")
    payload["contextCompaction"] = info
    return info


def _plan_ids(row: dict) -> list[int]:
    payload = _json_obj(row.get("input_json"))
    raw = payload.get("plannedSectionIds")
    if not isinstance(raw, list):
        raw = payload.get("sectionIds") or []
    out: list[int] = []
    for value in raw:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number not in out:
            out.append(number)
    return out


def _job_payload(row: dict) -> dict:
    return _json_obj(row.get("input_json"))


def _elapsed(start: Any, end: Any) -> float | None:
    if not start or not end:
        return None
    try:
        return round(max(0.0, (end - start).total_seconds()), 2)
    except Exception:
        return None


def _candidate_map(conn, job_ids: list[int]) -> dict[tuple[int, int], dict]:
    if not job_ids:
        return {}
    marks = ",".join(["%s"] * len(job_ids))
    with conn.cursor() as cur:
        cur.execute(
            "SELECT job_id,section_id,MAX(version) version,"
            "SUBSTRING_INDEX(GROUP_CONCAT(status ORDER BY version DESC),',',1) status "
            "FROM bp_candidates WHERE job_id IN (" + marks + ") GROUP BY job_id,section_id",
            tuple(job_ids),
        )
        return {
            (int(row["job_id"]), int(row["section_id"])): {
                "version": int(row.get("version") or 0), "status": row.get("status") or "candidate",
            }
            for row in cur.fetchall()
        }


def _outline_map(conn, ids: set[int]) -> dict[int, dict]:
    ids = {int(value) for value in ids if int(value) > 0}
    if not ids:
        return {}
    marks = ",".join(["%s"] * len(ids))
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id,code,title,level FROM bp_outline_items WHERE id IN (" + marks + ")",
            tuple(sorted(ids)),
        )
        return {
            int(row["id"]): {"id": int(row["id"]), "code": row.get("code") or "", "title": row.get("title") or ""}
            for row in cur.fetchall()
        }


def _unit_status(job_status: str, resume_index: int, index: int, has_candidate: bool,
                 stale: bool, error: str = "") -> str:
    # A saved candidate is stronger evidence than the coarse numeric progress.
    if has_candidate:
        return "done"
    if job_status == "succeeded":
        return "missing"
    if job_status == "failed":
        return "failed" if index == resume_index else ("pending" if index > resume_index else "skipped")
    if job_status == "cancelled":
        return "cancelled" if index == resume_index else ("pending" if index > resume_index else "skipped")
    if job_status == "running":
        if stale:
            return "interrupted" if index == resume_index else ("pending" if index > resume_index else "skipped")
        return "running" if index == resume_index else ("pending" if index > resume_index else "skipped")
    if index < resume_index:
        return "skipped"
    if job_status == "paused":
        return "pending"
    if job_status == "succeeded":
        return "skipped"
    return "pending"


def _unit_rows(job: dict, plan: list[int], outline: dict[int, dict], candidates: dict[tuple[int, int], dict], stale: bool,
               *, max_rows: int | None = None) -> tuple[list[dict], dict]:
    resume_index = max(0, int(job.get("resume_index") or 0))
    job_status = str(job.get("status") or "")
    total = len(plan)
    units: list[dict] = []
    counts = {"done": 0, "running": 0, "pending": 0, "failed": 0, "cancelled": 0, "skipped": 0, "missing": 0}
    for index, section_id in enumerate(plan):
        candidate = candidates.get((int(job.get("id") or 0), int(section_id)))
        meta = outline.get(int(section_id), {})
        status = _unit_status(job_status, resume_index, index, bool(candidate), stale, str(job.get("error_text") or ""))
        counts[status] = counts.get(status, 0) + 1
        row = {
            "index": index,
            "ordinal": index + 1,
            "sectionId": int(section_id),
            "code": meta.get("code") or f"章节#{section_id}",
            "title": meta.get("title") or "章节不存在或已删除",
            "status": status,
            "statusLabel": UNIT_LABELS.get(status, status),
        }
        if candidate:
            row["candidateVersion"] = candidate.get("version")
            row["candidateStatus"] = candidate.get("status")
        if status == "failed":
            row["error"] = str(job.get("error_text") or "任务执行失败")
        units.append(row)
    if max_rows is not None and len(units) > max_rows:
        # The detailed view is capped for rendering; the summary still covers all.
        units = units[:max_rows]
    return units, counts


def _next_index(job: dict, plan: list[int], units: list[dict]) -> int | None:
    """First unit that actually still needs work (not just the numeric cursor).

    A worker can stop after a candidate was committed but before it updated
    ``resume_index``.  Saved candidates are stronger evidence than that cursor,
    so skip completed units and point at the first unfinished one.  This is
    also exactly where a retry / compressed retry will continue.
    """
    if str(job.get("status") or "") == "succeeded" or not plan:
        return None
    for unit in units:
        if unit["status"] not in {"done", "missing"}:
            return int(unit["index"])
    return None


def _decorate_one(job: dict, outline: dict[int, dict], candidates: dict[tuple[int, int], dict], *, now: datetime | None = None, full: bool = False) -> dict:
    plan = _plan_ids(job)
    if not plan:
        return job
    now = now or utcnow()
    resume_index = max(0, int(job.get("resume_index") or 0))
    stale = bool(job.get("status") == "running" and (not job.get("lease_until") or job.get("lease_until") <= now))
    decorated = dict(job)
    decorated["_stale"] = stale
    units, counts = _unit_rows(decorated, plan, outline, candidates, stale, max_rows=None if full else None)
    total = len(plan)
    done = counts.get("done", 0)
    next_index = _next_index(decorated, plan, units)
    next_unit = next((u for u in units if next_index is not None and u["index"] == next_index), None)
    payload = _job_payload(job)
    compaction = _json_obj(payload.get("contextCompaction"))
    decorated.update({
        "unitTotal": total,
        "unitDone": done,
        "unitFailed": counts.get("failed", 0),
        "unitPending": counts.get("pending", 0),
        "unitCounts": counts,
        "progressPercent": int(round(done * 100 / total)) if total else 0,
        "nextUnitIndex": next_index,
        "nextUnit": next_unit,
        "savedResumeIndex": resume_index,
        "resumeIndex": next_index,
        "resumeOrdinal": (next_index + 1) if next_index is not None else None,
        "contextScale": float(compaction.get("scale") or 1.0),
        "contextCompaction": compaction or None,
    })
    decorated.pop("_stale", None)
    return decorated


def decorate_jobs(conn, rows: list[dict], *, now: datetime | None = None) -> list[dict]:
    """Attach compact unit progress, resume point and active compression to rows.

    Called inside the existing request transaction.  Collection is batched by
    job/outline ids: no per-job queries and no large prompt payload is loaded.
    """
    rows = [dict(row) for row in (rows or [])]
    if not rows:
        return rows
    now = now or utcnow()
    plans = {int(row.get("id") or 0): _plan_ids(row) for row in rows}
    all_plan_ids = {sid for values in plans.values() for sid in values}
    outline = _outline_map(conn, all_plan_ids)
    candidates = _candidate_map(conn, [int(row.get("id") or 0) for row in rows])
    for row in rows:
        if int(row.get("id") or 0) not in plans or not plans[int(row.get("id") or 0)]:
            row.pop("input_json", None)
            continue
        decorated = _decorate_one(row, outline, candidates, now=now)
        row.update(decorated)
        row.pop("input_json", None)
    return rows


def _message_text(messages: Any) -> str:
    if isinstance(messages, str):
        try:
            messages = json.loads(messages)
        except Exception:
            return messages
    if not isinstance(messages, list):
        return ""
    chunks: list[str] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, str):
            chunks.append(content)
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    chunks.append(str(item.get("text") or ""))
    return "\n\n".join(chunk for chunk in chunks if chunk)


def _prompt_segments(system_prompt: str, user_prompt: str) -> list[dict]:
    """Split the user prompt into human-readable budget groups with real sizes."""
    text = str(user_prompt or "")
    markers: list[tuple[int, str, str]] = [(0, "project", "项目与底册")]
    for needle, key, label in (
        ("章节写作提示词", "instruction", "章节写作提示词"),
        ("来源材料与企业素材", "sources", "来源材料与企业素材"),
        ("模板参考内容（来自", "template", "模板参考内容"),
        ("写作任务：", "task", "写作任务与系统要求"),
    ):
        position = text.find(needle)
        if position >= 0 and all(position != existing[0] for existing in markers):
            markers.append((position, key, label))
    markers.sort()
    segments: list[dict] = []
    for index, (start, key, label) in enumerate(markers):
        end = markers[index + 1][0] if index + 1 < len(markers) else len(text)
        chunk = text[start:end].strip()
        if not chunk:
            continue
        segments.append({
            "key": key, "label": label, "chars": len(chunk),
            "approxTokens": max(1, int(round(len(chunk) / 1.7))),
            "preview": chunk[:260],
        })
    if system_prompt:
        segments.insert(0, {
            "key": "system", "label": "系统规则", "chars": len(system_prompt),
            "approxTokens": max(1, int(round(len(system_prompt) / 1.7))),
            "preview": system_prompt[:260],
        })
    return segments


def _model_calls(conn, job_id: int, limit: int = 20) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id,job_id,provider,model,system_prompt,messages_json,max_tokens,status,"
            "result_text,usage_json,finish_reason,error_text,created_at,started_at,finished_at "
            "FROM bp_model_calls WHERE job_id=%s ORDER BY id DESC LIMIT %s",
            (job_id, max(1, min(int(limit or 20), 40))),
        )
        return [dict(row) for row in cur.fetchall()]


def _usage(value: Any) -> dict:
    obj = _json_obj(value)
    safe = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens", "input_tokens", "output_tokens"):
        if key in obj:
            try:
                safe[key] = int(obj[key])
            except (TypeError, ValueError):
                pass
    return safe


def _diagnosis(job: dict, units: list[dict], counts: dict, latest_call: dict | None) -> dict:
    raw = str(job.get("error_text") or (latest_call or {}).get("error_text") or "").strip()
    if not raw and job.get("status") == "running" and job.get("_stale"):
        raw = "执行租约已过期，后台执行进程可能已中断"
    if not raw and job.get("status") in {"failed", "cancelled"}:
        raw = "任务执行失败，未返回详细错误"
    low = raw.lower()
    code, title = "unknown", "任务未正常完成"
    detail = raw or "尚未失败；可展开查看当前执行到的章节和上下文预算。"
    suggestions = ["先查看失败单元与调用时间；如上下文过大，可用下方“压缩上下文并重试”，从失败单元继续，已生成的候选不会重复生成。"]
    if any(part in raw for part in ("未返回可用正文", "空响应", "empty response", "未返回正文")):
        code, title = "empty_response", "模型没有返回可用正文"
        detail = ("后台已收到模型请求的空正文响应（不是超时、也不是没有保存候选）。本次上下文过长或模型服务波动都可能导致空响应；"
                  "已成功生成的章节候选仍保留，重试会从失败单元继续。")
        suggestions = [
            "优先点击“压缩上下文并重试”：只压缩企业素材、模板节选、结构化证据节选和 OCR 证据节选；底册事实、强制条款、已确认写作名单、已成功章节不动。",
            "如果第一次压缩后仍为空正文，再点“进一步压缩并重试”（预算逐轮降低，最低约30%），不要清空当前任务。",
            "若多轮压缩仍失败，再检查项目模型路由或在“写作与采纳”单章重写；不要删除已有候选和原始素材。",
        ]
    elif any(part in low for part in ("timeout", "timed out", "超时")):
        code, title = "timeout", "模型请求超时"
        detail = "模型在等待时限内没有完成。已生成的前序候选不受影响；可先压缩上下文减少输入等待，再重试。"
        suggestions = ["点击“压缩上下文并重试”；若网关持续超时，请检查模型路由与网络。"]
    elif any(part in raw for part in ("未选择模型", "model_route", "模型路由")):
        code, title = "model_route", "未设置可用模型路由"
        detail = raw
        suggestions = ["到“项目设置”选择可用的写作用模型路由，再回到本任务点击重试；已有进度不会丢失。"]
    elif any(part in raw for part in ("max-tokens", "输出上限", "截断", "未写完")):
        code, title = "truncated", "模型输出达到上限"
        detail = raw
        suggestions = ["压缩上下文后重试，并检查模型的最大输出长度。"]
    elif job.get("status") == "running" and job.get("_stale"):
        code, title = "interrupted", "执行进程疑似中断"
        detail = "任务租约已过期，后台执行器可能已重启或中断。系统不会假装成功；可从保存的检查点重试，已完成单元不会重复生成。"
        suggestions = ["点击重新排队或压缩上下文并重试。"]
    elif job.get("status") == "cancelled":
        code, title = "cancelled", "任务已取消"
        detail = "任务由人工取消，已成功生成的候选仍保留。"
        suggestions = ["如需继续，可从保存的检查点重试或压缩上下文后重试。"]
    next_index = job.get("nextUnitIndex")
    next_unit = next(iter([u for u in units if u["index"] == next_index]), None)
    where = f"恢复起点：第 {next_index + 1} / {len(units)} 个单元（{next_unit['code']} {next_unit['title']}）。" if next_unit else ""
    return {
        "code": code, "title": title, "detail": detail, "raw": raw, "suggestions": suggestions,
        "where": where,
        "progress": {
            "done": counts.get("done", 0), "total": len(units),
            "failed": counts.get("failed", 0), "pending": len(units) - counts.get("done", 0) - counts.get("failed", 0),
            "running": 1 if job.get("status") == "running" and not job.get("_stale") else 0,
        },
    }


def job_detail(conn, job_id: int) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT j.*,p.name project_name,p.tender_no project_code "
            "FROM bp_jobs j JOIN bp_projects p ON p.id=j.project_id WHERE j.id=%s",
            (job_id,),
        )
        raw_job = cur.fetchone()
    if not raw_job:
        raise LookupError("任务不存在")
    job = dict(raw_job)
    now = utcnow()
    plan = _plan_ids(job)
    outline = _outline_map(conn, set(plan))
    candidates = _candidate_map(conn, [job_id])
    stale = bool(job.get("status") == "running" and (not job.get("lease_until") or job.get("lease_until") <= now))
    job["_stale"] = stale
    units, counts = _unit_rows(job, plan, outline, candidates, stale)
    next_index = _next_index(job, plan, units)
    decorated = _decorate_one(job, outline, candidates, now=now, full=True)
    decorated.pop("_stale", None)
    # Do not ship private prompt text through the list endpoint; details are explicit.
    payload = _job_payload(job)
    calls = _model_calls(conn, job_id, 12)
    compaction = _json_obj(payload.get("contextCompaction"))
    applied_at = compaction.get("appliedAt") or compaction.get("requestedAt")
    call_summaries: list[dict] = []
    for call in calls:
        user_prompt = _message_text(call.get("messages_json"))
        system_prompt = call.get("system_prompt") or ""
        call_summaries.append({
            "id": call.get("id"),
            "status": call.get("status"),
            "provider": call.get("provider"), "model": call.get("model"),
            "finishReason": call.get("finish_reason"),
            "errorText": call.get("error_text") or "",
            "maxTokens": int(call.get("max_tokens") or 0),
            "systemChars": len(system_prompt),
            "userChars": len(user_prompt),
            "totalChars": len(system_prompt) + len(user_prompt),
            "usage": _usage(call.get("usage_json")),
            "createdAt": iso(call.get("created_at")),
            "startedAt": iso(call.get("started_at")),
            "finishedAt": iso(call.get("finished_at")),
            "durationSeconds": _elapsed(call.get("started_at"), call.get("finished_at")),
        })
    latest_call = calls[0] if calls else None
    latest_user = _message_text(latest_call.get("messages_json")) if latest_call else ""
    latest_system = latest_call.get("system_prompt") if latest_call else ""
    context = {
        "available": bool(latest_call),
        "callId": latest_call.get("id") if latest_call else None,
        "status": latest_call.get("status") if latest_call else None,
        "provider": latest_call.get("provider") if latest_call else None,
        "model": latest_call.get("model") if latest_call else None,
        "maxTokens": int(latest_call.get("max_tokens") or 0) if latest_call else 0,
        "systemChars": len(latest_system or ""),
        "userChars": len(latest_user or ""),
        "totalChars": len(latest_user or "") + len(latest_system or ""),
        "approxTokens": int(round((len(latest_user or "") + len(latest_system or "")) / 1.7)),
        "segments": _prompt_segments(latest_system or "", latest_user or "") if latest_call else [],
        "systemPrompt": latest_system or "",
        "userPrompt": latest_user or "",
        "messages": [{
            "role": "system", "text": latest_system or "",
        }, {
            "role": "user", "text": latest_user or "",
        }] if latest_call else [],
        "history": call_summaries,
        "compaction": compaction or None,
        "compressedCalls": [
            item["id"] for item in call_summaries
            if applied_at and item.get("createdAt") and item["createdAt"] >= str(applied_at)
        ],
    }
    if compaction and not compaction.get("appliedAt"):
        # The next run will apply this request; keep it visible truthfully.
        context["pendingCompaction"] = True
    diagnosis = _diagnosis({**decorated, "_stale": stale}, units, counts, latest_call)
    return {
        **decorated,
        "payload": payload,
        "units": units,
        "unitCounts": counts,
        "resumeIndex": next_index,
        "resumeOrdinal": (next_index + 1) if next_index is not None else None,
        "nextUnit": next(iter([u for u in units if next_index is not None and u["index"] == next_index]), None),
        "context": context,
        "diagnosis": diagnosis,
        "retryScales": _retry_scales(compaction),
    }


def _retry_scales(compaction: dict) -> list[dict]:
    current = None
    try:
        current = float(compaction.get("scale")) if compaction else None
    except (TypeError, ValueError):
        current = None
    first = max(0.30, round((current or 0.55) * 0.75, 2)) if current and current > 0.55 else 0.55
    second = max(0.30, round(first * 0.70, 2))
    if second >= first:
        second = 0.30
    return [
        {"scale": first, "label": "压缩上下文并重试" if not current else "进一步压缩并重试",
         "hint": f"外围参考资料约保留 {int(round(first * 100))}%；保留底册/条款/名单/已完成候选"},
        {"scale": second, "label": "深度压缩并重试",
         "hint": f"外围参考资料约保留 {int(round(second * 100))}%；仍不够时再排查模型"},
    ]
