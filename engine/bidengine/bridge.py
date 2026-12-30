from __future__ import annotations

import json
from datetime import timedelta
from uuid import uuid4

from .db import event, transaction, utcnow


def enqueue_model_call(
    conn,
    *,
    project_id: int,
    job_id: int | None,
    provider: str,
    model: str,
    system_prompt: str | None,
    messages: list[dict],
    max_tokens: int = 5000,
    temperature: float | None = None,
    reasoning_effort: str = "auto",
) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO bp_model_calls"
            "(project_id,job_id,provider,model,system_prompt,messages_json,max_tokens,temperature,"
            "reasoning_effort,status,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued',%s)",
            (
                project_id,
                job_id,
                provider,
                model,
                system_prompt,
                json.dumps(messages, ensure_ascii=False),
                max_tokens,
                temperature,
                reasoning_effort,
                utcnow(),
            ),
        )
        return cur.lastrowid


def cancel_model_calls(cur, job_id: int) -> None:
    """随任务在同一事务中终止模型调用，防止迟到的结果重新入账。"""
    cur.execute(
        "UPDATE bp_model_calls SET status='cancelled',cancel_requested=1,finished_at=%s,"
        "lease_until=NULL,claim_token=NULL WHERE job_id=%s AND status IN ('queued','running')",
        (utcnow(), job_id),
    )


def claim_next_model_call() -> dict | None:
    """领取一个排队请求，并为本次执行分配独立的回写凭据。"""
    now = utcnow()
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE bp_model_calls SET status='queued',lease_until=NULL,claim_token=NULL "
                "WHERE status='running' AND lease_until IS NOT NULL AND lease_until<=%s",
                (now,),
            )
            cur.execute(
                "SELECT * FROM bp_model_calls WHERE status='queued' AND cancel_requested=0 "
                "ORDER BY id LIMIT 1 FOR UPDATE"
            )
            row = cur.fetchone()
            if not row:
                return None
            claim_token = uuid4().hex
            cur.execute(
                "UPDATE bp_model_calls SET status='running',started_at=%s,lease_until=%s,claim_token=%s WHERE id=%s",
                (now, now + timedelta(minutes=10), claim_token, row["id"]),
            )
            row["claim_token"] = claim_token
            row["messages"] = json.loads(row.pop("messages_json"))
            return row


def complete_model_call(
    call_id: int, text: str, finish_reason: str, usage: dict | None, *, claim_token: str | None = None,
) -> bool:
    now = utcnow()
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_model_calls WHERE id=%s FOR UPDATE", (call_id,))
            call = cur.fetchone()
            if not call or call["status"] != "running":
                return False
            if not call["lease_until"] or call["lease_until"] <= utcnow():
                return False
            if claim_token is not None and call["claim_token"] != claim_token:
                return False
            if call["cancel_requested"]:
                cur.execute(
                    "UPDATE bp_model_calls SET status='cancelled',finished_at=%s,lease_until=NULL,claim_token=NULL WHERE id=%s",
                    (now, call_id),
                )
                return False
            cur.execute(
                "UPDATE bp_model_calls SET status='succeeded',result_text=%s,finish_reason=%s,"
                "usage_json=%s,finished_at=%s,lease_until=NULL,claim_token=NULL WHERE id=%s",
                (
                    text,
                    finish_reason[:32],
                    json.dumps(usage or {}, ensure_ascii=False),
                    now,
                    call_id,
                ),
            )
            if usage:
                cur.execute(
                    "INSERT INTO bp_model_usage"
                    "(project_id,job_id,provider,model,input_tokens,output_tokens,cache_read_tokens,"
                    "cache_write_tokens,reasoning_tokens,finish_reason,created_at) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        call["project_id"],
                        call["job_id"],
                        call["provider"],
                        call["model"],
                        int(usage.get("inputTokens") or 0),
                        int(usage.get("outputTokens") or 0),
                        int(usage.get("cacheReadTokens") or 0),
                        int(usage.get("cacheWriteTokens") or 0),
                        int(usage.get("reasoningTokens") or 0),
                        finish_reason[:32],
                        now,
                    ),
                )
            event(
                conn,
                call["project_id"],
                "model_call_finished",
                f"模型调用 #{call_id} 已返回（{finish_reason}）",
            )
            return True


def fail_model_call(call_id: int, error: str, *, claim_token: str | None = None) -> bool:
    now = utcnow()
    with transaction() as conn:
        with conn.cursor() as cur:
            sql = (
                "UPDATE bp_model_calls SET status=IF(cancel_requested,'cancelled','failed'),"
                "error_text=%s,finished_at=%s,lease_until=NULL,claim_token=NULL "
                "WHERE id=%s AND status='running' AND lease_until>%s"
            )
            parameters = (error[:2000], now, call_id, now)
            if claim_token is not None:
                sql += " AND claim_token=%s"
                parameters += (claim_token,)
            cur.execute(sql, parameters)
            return cur.rowcount == 1
