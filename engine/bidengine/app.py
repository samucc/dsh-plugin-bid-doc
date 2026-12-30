from __future__ import annotations

import json
import re
import shutil
import time
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_file, stream_with_context
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

from . import __version__
from .baseline import (
    BaselineBlocked,
    REQUIRED_KINDS,
    add_manual_fact,
    baseline_state,
    confirm_baseline,
    invalidate_active_baseline,
    reopen_baseline,
    revoke_baseline_gap_waiver,
    resolve_conflict,
    waive_baseline_gap,
)
from .bridge import cancel_model_calls, claim_next_model_call, complete_model_call, fail_model_call
from .config import settings
from .db import event, init_database, iso, transaction, utcnow
from .evidence import (
    KINDS as EVIDENCE_KINDS,
    delete_evidence,
    delete_evidence_many,
    get_evidence,
    list_evidence,
    save_evidence,
    update_evidence_scope_many,
    update_evidence_kinds_many,
)
from .evidence_intake import (
    consume_rich_draft,
    parse_evidence_rich,
    parse_evidence_upload,
    read_rich_draft,
)
from .exporter import build_export
from .export_jobs import ExportBlocked, build_export_from_request, prepare_export_payload
from .filejobs import enqueue_source, enqueue_upload
from .governance import get_policy, save_policy
from .policy_library import (
    apply_policy_template,
    create_policy_template,
    delete_policy_template,
    get_policy_template,
    list_policy_templates,
    update_policy_template,
)
from .ingest import (
    UPLOAD_SUFFIXES,
    backfill_source_rich_blocks,
    delete_source,
    infer_source_kind,
    ingest_file,
    mark_source_failed,
    refresh_legacy_requirement_titles,
    requirement_review_guide,
    reparse_source,
)
from .media import (
    delete_media,
    delete_media_many,
    get_media_file,
    import_media,
    list_media,
    media_stats,
    media_stats_for_project,
    update_media,
    update_media_scope_many,
)
from .model_configs import (
    activate_model_config,
    active_model_config,
    create_model_config,
    delete_model_config,
    list_model_configs,
    seed_default_config,
    sync_active_config_from_project,
    update_model_config,
)
from .materials import (
    bulk_set_material_scope,
    delete_asset,
    delete_template,
    get_asset_file,
    get_asset_detail,
    get_template_file,
    list_assets,
    list_templates,
    save_asset,
    save_template,
    set_template_status,
    set_template_scope,
    update_asset,
)
from .outline import build_outline, list_outline, refresh_requirement_sections, requirement_leaf_index
from .outline_links import (
    _require_editor,
    add_outline_item,
    add_outline_link,
    links_by_outline,
    move_outline_item,
    reparent_outline_item,
    remove_outline_item,
    remove_outline_link,
)
from .previews import document_preview
from .prompting import build_prompt_audit, get_section_prompt, save_section_prompt
from .rosters import get_roster, invalidate_roster, roster_gate_error, save_roster
from .task_details import clamp_scale, decorate_jobs, job_detail, request_context_compaction
from .template_refs import template_image_from_path
from .renderer import find_word, latest_render, render_export
from .rulepack import rulepack_public
from .review import (
    SignoffBlocked,
    acknowledge_issue,
    acknowledge_issues,
    create_signoff,
    latest_current_signoff,
    list_signoffs,
    revoke_signoff,
    run_checks,
    run_checks_if_stale,
)
from .util import safe_filename, sha256_file
from .worker import WorkerThread


def _jsonable(value):
    if isinstance(value, datetime):
        return iso(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    return value


def ok(data=None, **extra):
    payload = {"ok": True}
    if data is not None:
        payload["data"] = _jsonable(data)
    payload.update(_jsonable(extra))
    return jsonify(payload)


def fail(message: str, code: int = 400, **extra):
    payload = {"ok": False, "error": message}
    payload.update(_jsonable(extra))
    return jsonify(payload), code


def _project_or_404(cur, project_id: int):
    cur.execute("SELECT * FROM bp_projects WHERE id=%s", (project_id,))
    row = cur.fetchone()
    if not row:
        raise LookupError("项目不存在")
    return row


def _project_summary(cur, project):
    pid = project["id"]
    # 一次读取来源类别与状态，避免把反复上传同一类文件算成资料已齐。
    cur.execute("SELECT kind,status FROM bp_sources WHERE project_id=%s", (pid,))
    source_rows = cur.fetchall()
    sources = len(source_rows)
    parsed_kinds = [row["kind"] for row in source_rows if row["status"] == "parsed"]
    parsed_sources = len(parsed_kinds)
    failed_sources = sum(row["status"] == "failed" for row in source_rows)
    sources_ready = sources == parsed_sources and set(REQUIRED_KINDS).issubset(parsed_kinds)
    cur.execute(
        "SELECT invalidated_at FROM bp_baseline_revisions WHERE project_id=%s ORDER BY revision DESC LIMIT 1",
        (pid,),
    )
    latest_baseline = cur.fetchone()
    baseline_confirmed = bool(latest_baseline and latest_baseline["invalidated_at"] is None)
    cur.execute(
        "SELECT COUNT(*) n,SUM(category='veto') vetoes FROM bp_requirements "
        "WHERE project_id=%s AND category IN ('technical','veto')",
        (pid,),
    )
    requirement_counts = cur.fetchone()
    required = int(requirement_counts["n"])
    vetoes = int(requirement_counts["vetoes"] or 0)
    leaf_predicate = "o.level BETWEEN 2 AND 5 AND NOT EXISTS (SELECT 1 FROM bp_outline_items c WHERE c.parent_id=o.id)"
    cur.execute(
        "SELECT o.id,o.requirement_id,(o.accepted_content IS NOT NULL AND o.accepted_content<>'') accepted "
        "FROM bp_outline_items o WHERE o.project_id=%s AND " + leaf_predicate,
        (pid,),
    )
    leaf_rows = list(cur.fetchall())
    leaf_sections = len(leaf_rows)
    accepted_sections = sum(row["accepted"] for row in leaf_rows)
    leaf_index = requirement_leaf_index(cur.connection, pid, leaf_rows)
    cur.execute(
        "SELECT id FROM bp_requirements WHERE project_id=%s AND category='technical' AND status<>'dismissed'",
        (pid,),
    )
    covered_requirements = sum(1 for row in cur.fetchall() if leaf_index.get(int(row["id"])))
    cur.execute(
        "SELECT id,kind,status,progress,error_text,created_at,finished_at FROM bp_jobs WHERE project_id=%s ORDER BY id DESC LIMIT 1",
        (pid,),
    )
    latest_job = cur.fetchone()
    cur.execute(
        "SELECT COALESCE(SUM(input_tokens),0) input_tokens,COALESCE(SUM(output_tokens),0) output_tokens,"
        "COALESCE(SUM(cache_read_tokens),0) cache_read_tokens,COUNT(*) calls FROM bp_model_usage WHERE project_id=%s",
        (pid,),
    )
    usage = cur.fetchone()
    result = dict(project)
    result.update(
        {
            "counts": {
                "sources": sources,
                "parsedSources": parsed_sources,
                "failedSources": failed_sources,
                "requiredSourcesReady": sources_ready,
                "baselineConfirmed": baseline_confirmed,
                "technicalRequirements": required,
                "vetoes": vetoes,
                "leafSections": leaf_sections,
                "acceptedSections": accepted_sections,
                "coveredRequirements": covered_requirements,
            },
            "latestJob": latest_job,
            "modelUsage": usage,
        }
    )
    return result


def create_app(start_worker: bool = True) -> Flask:
    init_database()
    # M27: old extraction stored the first 240 characters as a title.  At
    # startup, upgrade only those machine-generated prefixes; a human-edited
    # title and the immutable source/body are never touched.
    refresh_legacy_requirement_titles()
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = settings.max_upload_bytes
    app.config["JSON_AS_ASCII"] = False
    worker = WorkerThread()

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_error):
        mb = max(1, settings.max_upload_bytes // (1024 * 1024))
        return fail(f"文件超过全局大小上限（{mb} MB）", 413)

    @app.errorhandler(LookupError)
    def not_found(error):
        return fail(str(error), 404)

    @app.errorhandler(BaselineBlocked)
    def baseline_blocked(error):
        return fail(str(error), error.status)

    @app.errorhandler(SignoffBlocked)
    def signoff_blocked(error):
        return fail(str(error), error.status)

    @app.errorhandler(ExportBlocked)
    def export_blocked(error):
        return fail(str(error), error.status)

    @app.errorhandler(ValueError)
    def invalid_value(error):
        return fail(str(error), 400)

    @app.errorhandler(Exception)
    def exception(error):
        if isinstance(error, HTTPException):
            return fail(error.description or error.name, error.code or 500)
        app.logger.exception("bid-doc engine request failed")
        return fail(str(error), 500)

    @app.get("/api/health")
    def health():
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 ok")
                cur.fetchone()
                cur.execute(
                    "SELECT COUNT(*) n FROM bp_schema_migrations"
                )
                migrations = int(cur.fetchone()["n"])
                cur.execute(
                    "SELECT COUNT(*) n FROM bp_jobs WHERE status IN ('queued','running')"
                )
                active_jobs = int(cur.fetchone()["n"])
                cur.execute("SELECT COUNT(*) n FROM bp_jobs WHERE status='paused'")
                paused_jobs = int(cur.fetchone()["n"])
                cur.execute(
                    "SELECT COUNT(*) n FROM bp_model_calls WHERE status IN ('queued','running')"
                )
                model_calls = int(cur.fetchone()["n"])
                cur.execute(
                    "SELECT COUNT(*) n FROM bp_sources WHERE status IN ('uploaded','parsed')"
                )
                sources = int(cur.fetchone()["n"])
        worker_alive = worker.is_alive()
        free_bytes = None
        try:
            free_bytes = shutil.disk_usage(settings.data_root).free
        except OSError:
            pass
        word_path = find_word()
        return ok(
            {
                "version": __version__,
                "database": "ready",
                "dataRoot": str(settings.data_root),
                "maxUploadBytes": settings.max_upload_bytes,
                "maxUploadMB": max(1, settings.max_upload_bytes // (1024 * 1024)),
                "migrations": migrations,
                "worker": {
                    "status": "ready" if worker_alive else "standby",
                    "alive": worker_alive,
                    "heartbeat": iso(worker.heartbeat),
                    "activeJobs": active_jobs,
                    "pausedJobs": paused_jobs,
                },
                "gateway": {
                    "status": "ready",
                    "pendingModelCalls": model_calls,
                },
                "sources": {"parsedOrUploaded": sources},
                "disk": {
                    "freeBytes": free_bytes,
                    "status": "ready" if free_bytes is None or free_bytes > 200 * 1024 * 1024 else "low",
                },
                "renderer": {
                    "docx": "ready",
                    "pdf": "word-com" if word_path else "not-detected",
                    "word": "detected" if word_path else "not-detected",
                    "wordPath": str(word_path) if word_path else None,
                },
                "sse": "ready",
            }
        )

    @app.get("/api/rulepack")
    def api_rulepack():
        return ok(rulepack_public())

    @app.get("/api/projects")
    def projects():
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_projects ORDER BY updated_at DESC,id DESC")
                rows = cur.fetchall()
                result = [_project_summary(cur, row) for row in rows]
        return ok(result)

    @app.post("/api/projects")
    def create_project():
        body = request.get_json(silent=True) or {}
        name = str(body.get("name") or "").strip()
        if not name:
            return fail("请填写项目名称")
        if len(name) > 255:
            return fail("项目名称过长")
        now = utcnow()
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO bp_projects(public_id,name,tender_no,package_name,owner_name,"
                    "model_provider,model_id,stage,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,%s,'created',%s,%s)",
                    (
                        str(uuid.uuid4()),
                        name,
                        str(body.get("tenderNo") or "").strip()[:160],
                        str(body.get("packageName") or "").strip()[:255],
                        str(body.get("ownerName") or "").strip()[:255],
                        str(body.get("provider") or "").strip()[:80],
                        str(body.get("model") or "").strip()[:160],
                        now,
                        now,
                    ),
                )
                pid = cur.lastrowid
                seed_default_config(cur, pid)
                event(conn, pid, "project_created", "已建立项目；请上传采购公告、采购文件、技术规范书")
                cur.execute("SELECT * FROM bp_projects WHERE id=%s", (pid,))
                project = _project_summary(cur, cur.fetchone())
        return ok(project), 201

    @app.get("/api/projects/<int:project_id>")
    def get_project(project_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                project = _project_summary(cur, _project_or_404(cur, project_id))
        return ok(project)

    @app.patch("/api/projects/<int:project_id>")
    def update_project(project_id):
        body = request.get_json(silent=True) or {}
        allowed = {
            "name": ("name", 255),
            "tenderNo": ("tender_no", 160),
            "packageName": ("package_name", 255),
            "ownerName": ("owner_name", 255),
            "provider": ("model_provider", 80),
            "model": ("model_id", 160),
        }
        updates, params = [], []
        for key, (column, max_length) in allowed.items():
            if key in body:
                value = str(body[key] or "").strip()[:max_length]
                if key == "name" and not value:
                    return fail("项目名称不能为空")
                updates.append(f"{column}=%s")
                params.append(value)
        if not updates:
            return fail("没有可保存的字段")
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
                updates.append("updated_at=%s")
                params.extend([utcnow(), project_id])
                cur.execute(f"UPDATE bp_projects SET {','.join(updates)} WHERE id=%s", params)
                if "provider" in body or "model" in body:
                    cur.execute("SELECT model_provider,model_id FROM bp_projects WHERE id=%s", (project_id,))
                    route = cur.fetchone()
                    sync_active_config_from_project(
                        cur,
                        project_id,
                        str(route.get("model_provider") or "").strip(),
                        str(route.get("model_id") or "").strip(),
                    )
                event(conn, project_id, "project_updated", "项目信息或模型路由已更新")
                cur.execute("SELECT * FROM bp_projects WHERE id=%s", (project_id,))
                project = _project_summary(cur, cur.fetchone())
        return ok(project)

    def _model_configs_payload(project_id: int) -> dict:
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
                seed_default_config(cur, project_id)
                items = list_model_configs(cur, project_id)
                active = active_model_config(cur, project_id)
        return {"items": items, "active": active}

    @app.get("/api/projects/<int:project_id>/model-configs")
    def get_model_configs(project_id):
        return ok(_model_configs_payload(project_id))

    @app.post("/api/projects/<int:project_id>/model-configs")
    def post_model_config(project_id):
        body = request.get_json(silent=True) or {}
        try:
            with transaction() as conn:
                with conn.cursor() as cur:
                    _project_or_404(cur, project_id)
                    create_model_config(cur, project_id, body)
            return ok(_model_configs_payload(project_id)), 201
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.patch("/api/projects/<int:project_id>/model-configs/<int:config_id>")
    def patch_model_config(project_id, config_id):
        body = request.get_json(silent=True) or {}
        try:
            with transaction() as conn:
                with conn.cursor() as cur:
                    _project_or_404(cur, project_id)
                    update_model_config(cur, project_id, config_id, body)
            return ok(_model_configs_payload(project_id))
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.post("/api/projects/<int:project_id>/model-configs/<int:config_id>/activate")
    def post_activate_model_config(project_id, config_id):
        try:
            with transaction() as conn:
                with conn.cursor() as cur:
                    _project_or_404(cur, project_id)
                    activate_model_config(cur, project_id, config_id)
            return ok(_model_configs_payload(project_id))
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.delete("/api/projects/<int:project_id>/model-configs/<int:config_id>")
    def remove_model_config(project_id, config_id):
        try:
            with transaction() as conn:
                with conn.cursor() as cur:
                    _project_or_404(cur, project_id)
                    delete_model_config(cur, project_id, config_id)
            return ok(_model_configs_payload(project_id))
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.get("/api/projects/<int:project_id>/baseline")
    def get_baseline(project_id):
        return ok(baseline_state(project_id))

    @app.get("/api/projects/<int:project_id>/policy")
    def get_review_policy(project_id):
        try:
            return ok(get_policy(project_id))
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.patch("/api/projects/<int:project_id>/policy")
    def update_review_policy(project_id):
        body = request.get_json(silent=True) or {}
        try:
            return ok(save_policy(project_id, body))
        except ValueError as exc:
            return fail(str(exc), 400)
        except LookupError as exc:
            return fail(str(exc), 404)

    def _visible_policy_template_or_error(project_id: int, template_id: int) -> dict:
        template = get_policy_template(template_id)
        if not template:
            raise LookupError("策略模板不存在")
        if not template.get("global") and int(template.get("projectId") or 0) != int(project_id):
            raise PermissionError("该模板属于其他项目，不能在当前项目操作")
        return template

    @app.get("/api/projects/<int:project_id>/policy-templates")
    def get_review_policy_templates(project_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        include_disabled = str(request.args.get("includeDisabled") or "1").lower() not in {"0", "false", "no"}
        return ok({"items": list_policy_templates(project_id, include_disabled=include_disabled)})

    @app.post("/api/projects/<int:project_id>/policy-templates")
    def post_review_policy_template(project_id):
        body = dict(request.get_json(silent=True) or {})
        if str(body.get("scope") or "project") == "project":
            body.setdefault("projectId", project_id)
        try:
            with transaction() as conn:
                with conn.cursor() as cur:
                    _project_or_404(cur, project_id)
            return ok(create_policy_template(body)), 201
        except ValueError as exc:
            return fail(str(exc), 400)
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.patch("/api/projects/<int:project_id>/policy-templates/<int:template_id>")
    def patch_review_policy_template(project_id, template_id):
        body = request.get_json(silent=True) or {}
        try:
            with transaction() as conn:
                with conn.cursor() as cur:
                    _project_or_404(cur, project_id)
            _visible_policy_template_or_error(project_id, template_id)
            return ok(update_policy_template(template_id, body))
        except PermissionError as exc:
            return fail(str(exc), 403)
        except ValueError as exc:
            return fail(str(exc), 400)
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.delete("/api/projects/<int:project_id>/policy-templates/<int:template_id>")
    def remove_review_policy_template(project_id, template_id):
        try:
            with transaction() as conn:
                with conn.cursor() as cur:
                    _project_or_404(cur, project_id)
            _visible_policy_template_or_error(project_id, template_id)
            return ok(delete_policy_template(template_id))
        except PermissionError as exc:
            return fail(str(exc), 403)
        except ValueError as exc:
            return fail(str(exc), 400)
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.post("/api/projects/<int:project_id>/policy-templates/<int:template_id>/apply")
    def apply_review_policy_template(project_id, template_id):
        body = request.get_json(silent=True) or {}
        try:
            with transaction() as conn:
                with conn.cursor() as cur:
                    _project_or_404(cur, project_id)
            return ok(apply_policy_template(template_id, project_id, body))
        except PermissionError as exc:
            return fail(str(exc), 403)
        except ValueError as exc:
            return fail(str(exc), 400)
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.get("/api/projects/<int:project_id>/evidence")
    def get_project_evidence(project_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        include_inactive = str(request.args.get("includeInactive") or "").lower() in {"1", "true", "yes"}
        return ok({
            "items": list_evidence(project_id, include_inactive=include_inactive),
            "kinds": EVIDENCE_KINDS,
        })

    @app.post("/api/projects/<int:project_id>/evidence")
    def upsert_project_evidence(project_id):
        body = request.get_json(silent=True) or {}
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        target = (project_id if body.get("id") else (0 if str(body.get("scope") or "project").lower() == "global" else project_id))
        rich_token = str(body.get("richToken") or "").strip()
        try:
            if rich_token:
                # Batch DOCX records keep their large original-format snapshot
                # under data_root until the human confirms and saves that row.
                body["richHtml"] = read_rich_draft(rich_token)
                body.setdefault("richName", "")
            result = save_evidence(target, body)
            with transaction() as roster_conn:
                invalidate_roster(roster_conn, project_id)
            if rich_token:
                consume_rich_draft(rich_token)
            return ok(result)
        except ValueError as exc:
            return fail(str(exc), 400)
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.get("/api/projects/<int:project_id>/evidence/draft-rich")
    def get_project_evidence_draft_rich(project_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        try:
            return ok({"richHtml": read_rich_draft(str(request.args.get("token") or ""))})
        except ValueError as exc:
            return fail(str(exc), 404)

    @app.get("/api/projects/<int:project_id>/evidence/<int:evidence_id>")
    def get_project_evidence_rich(project_id, evidence_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        try:
            return ok(get_evidence(project_id, evidence_id))
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.delete("/api/projects/<int:project_id>/evidence/<int:evidence_id>")
    def delete_project_evidence(project_id, evidence_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        try:
            result = delete_evidence(project_id, evidence_id)
            with transaction() as roster_conn:
                invalidate_roster(roster_conn, project_id)
            return ok(result)
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.post("/api/projects/<int:project_id>/evidence/bulk-delete")
    def delete_project_evidence_many(project_id):
        """Delete selected project/global structured records atomically."""
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        body = request.get_json(silent=True) or {}
        try:
            result = delete_evidence_many(project_id, body.get("ids"))
            with transaction() as roster_conn:
                invalidate_roster(roster_conn, project_id)
            return ok(result)
        except ValueError as exc:
            return fail(str(exc), 400)
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.post("/api/projects/<int:project_id>/evidence/bulk-kind")
    def rekind_project_evidence_many(project_id):
        """Re-classify selected structured records after a human confirmation."""
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        body = request.get_json(silent=True) or {}
        try:
            result = update_evidence_kinds_many(project_id, body.get("ids"), body.get("kind"))
            with transaction() as roster_conn:
                invalidate_roster(roster_conn, project_id)
            return ok(result)
        except ValueError as exc:
            return fail(str(exc), 400)
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.post("/api/projects/<int:project_id>/evidence/bulk-scope")
    def share_project_evidence_many(project_id):
        """Promote selected structured evidence to the global library."""
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        body = request.get_json(silent=True) or {}
        try:
            result = update_evidence_scope_many(project_id, body.get("ids"), body.get("scope"))
            with transaction() as roster_conn:
                invalidate_roster(roster_conn, project_id)
            return ok(result)
        except ValueError as exc:
            return fail(str(exc), 400)
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.get("/api/projects/<int:project_id>/writing-roster")
    def project_writing_roster(project_id):
        try:
            return ok(get_roster(project_id))
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.post("/api/projects/<int:project_id>/writing-roster")
    def save_project_writing_roster(project_id):
        body = request.get_json(silent=True) or {}
        try:
            with transaction() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT id FROM bp_projects WHERE id=%s", (project_id,))
                    if not cur.fetchone():
                        raise LookupError("项目不存在")
            result = save_roster(
                project_id,
                body.get("selection") if isinstance(body.get("selection"), dict) else {},
                confirm=bool(body.get("confirm")),
                actor=str(body.get("actor") or "").strip(),
            )
            return ok(result)
        except LookupError as exc:
            return fail(str(exc), 404)
        except ValueError as exc:
            return fail(str(exc), 400)

    @app.post("/api/projects/<int:project_id>/evidence/parse")
    def parse_project_evidence_file(project_id):
        """Extract draft structured fields from a file; the human still saves it."""
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        file = request.files.get("file")
        if not file or not file.filename:
            return fail("请选择待解析的证书、合同、发票、知识产权或产品材料")
        kind = str(request.form.get("kind") or "personnel").strip()
        if str(request.form.get("background") or "") == "1":
            try:
                job = enqueue_upload(project_id, "parse_evidence", file, {"kind": kind})
            except ValueError as exc:
                return fail(str(exc), 422)
            return ok(job, message="文件已交由后台解析，可继续切换页面；完成后将刷新表单草稿"), 202
        try:
            return ok(parse_evidence_upload(file, kind))
        except ValueError as exc:
            return fail(str(exc), 422)

    @app.post("/api/projects/<int:project_id>/evidence/parse-rich")
    def parse_project_evidence_rich(project_id):
        """Draft structured fields from pasted rich text; never auto-saves."""
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        payload = request.get_json(silent=True) or {}
        kind = str(payload.get("kind") or "personnel").strip()
        html = payload.get("html")
        if not isinstance(html, str) or not html.strip():
            return fail("请先粘贴或录入图文表格内容")
        try:
            return ok(parse_evidence_rich(
                html, kind, str(payload.get("name") or "粘贴的图文材料")[:500],
            ))
        except ValueError as exc:
            return fail(str(exc), 422)

    @app.get("/api/projects/<int:project_id>/evidence/export")
    def export_project_evidence(project_id):
        """Internal, read-only Markdown comparison table built from declarations.

        This is an export for human reconciliation, not a certificate of the
        underlying contracts or invoices.  It deliberately carries no company
        seal and never substitutes for the final technical response document.
        """
        fmt = str(request.args.get("format") or "markdown").strip().lower()
        if fmt not in {"markdown", "md"}:
            return fail("结构化证据核对表只支持导出为 Markdown 文本", 400)
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        run = run_checks(project_id)
        g30 = ((run.get("metrics") or {}).get("governance") or {}).get("G30") or {}
        markdown = str(g30.get("markdown") or "")
        if not (g30.get("rows") or []):
            return fail("尚未登记启用中的业绩合同，暂无可生成的业绩方向化对比表", 404)
        return ok({
            "format": "markdown",
            "markdown": markdown,
            "rowCount": len(g30.get("rows") or []),
            "directionCount": len(g30.get("directions") or []),
            "readonly": True,
            "notice": "按投标人声明汇总，仅用于内部核对；不核实合同、发票或付款真实性，不得作为对外证明或最终技术响应文件。",
        })

    @app.post("/api/projects/<int:project_id>/baseline/confirm")
    def confirm_project_baseline(project_id):
        return ok(confirm_baseline(project_id))

    @app.post("/api/projects/<int:project_id>/baseline/reopen")
    def reopen_project_baseline(project_id):
        return ok(reopen_baseline(project_id))

    @app.post("/api/projects/<int:project_id>/baseline/resolve")
    def resolve_project_conflict(project_id):
        body = request.get_json(silent=True) or {}
        return ok(resolve_conflict(project_id, str(body.get("field") or ""), body.get("value")))

    @app.post("/api/projects/<int:project_id>/baseline/gaps/waive")
    def waive_project_baseline_gap(project_id):
        body = request.get_json(silent=True) or {}
        return ok(waive_baseline_gap(project_id, str(body.get("key") or ""), str(body.get("reason") or "")))

    @app.post("/api/projects/<int:project_id>/baseline/gaps/revoke")
    def revoke_project_baseline_gap_waiver(project_id):
        body = request.get_json(silent=True) or {}
        return ok(revoke_baseline_gap_waiver(project_id, str(body.get("key") or "")))

    @app.post("/api/projects/<int:project_id>/facts")
    def create_manual_project_fact(project_id):
        body = request.get_json(silent=True) or {}
        return ok(add_manual_fact(
            project_id,
            str(body.get("field") or ""),
            str(body.get("value") or ""),
            str(body.get("basis") or ""),
        ))

    @app.patch("/api/facts/<int:fact_id>")
    def update_fact(fact_id):
        body = request.get_json(silent=True) or {}
        fields, params = [], []
        if "status" in body:
            if body["status"] not in {"confirmed", "dismissed"}:
                return fail("事实状态只能确认或排除")
            fields.append("status=%s")
            params.append(body["status"])
        if "value" in body:
            value = str(body["value"] or "").strip()[:500]
            if not value:
                return fail("事实值不能为空")
            from .util import sha256_bytes

            fields.extend(
                [
                    "original_value=COALESCE(original_value,value)",
                    "value=%s",
                    "value_hash=%s",
                    "status='corrected'",
                ]
            )
            params.extend([value, sha256_bytes(value.encode("utf-8"))])
        if not fields:
            return fail("没有可保存的字段")
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_facts WHERE id=%s", (fact_id,))
                fact = cur.fetchone()
                if not fact:
                    raise LookupError("事实条目不存在")
                invalidate_active_baseline(conn, fact["project_id"], f"事实「{fact['label']}」被人工修订")
                params.append(utcnow())
                params.append(fact_id)
                cur.execute(
                    f"UPDATE bp_facts SET {','.join(fields)},updated_at=%s WHERE id=%s",
                    params,
                )
                event(conn, fact["project_id"], "fact_updated", f"事实 {fact['label']} 已人工处理")
        return ok({"updated": True})

    @app.get("/api/projects/<int:project_id>/sources")
    def sources(project_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
                cur.execute(
                    "SELECT id,project_id,original_name,kind,stored_rel,sha256,size_bytes,mime,status,"
                    "parse_error,block_count,extract_meta,created_at FROM bp_sources WHERE project_id=%s ORDER BY id",
                    (project_id,),
                )
                rows = cur.fetchall()
        for row in rows:
            if row.get("extract_meta"):
                try:
                    row["extract_meta"] = json.loads(row["extract_meta"])
                except Exception:
                    pass
        return ok(rows)

    @app.post("/api/projects/<int:project_id>/sources")
    def upload_source(project_id):
        file = request.files.get("file")
        if not file or not file.filename:
            return fail("请选择要上传的文件")
        requested_kind = str(request.form.get("kind") or "auto").strip().lower()
        if requested_kind not in {"auto", "spec", "procurement", "notice", "template", "other"}:
            return fail("未知资料类型")
        original_name = str(file.filename)[:500]
        kind = infer_source_kind(original_name) if requested_kind == "auto" else requested_kind
        with transaction() as conn:
            with conn.cursor() as cur:
                project = _project_or_404(cur, project_id)
        safe_name = safe_filename(original_name)
        suffix = Path(safe_name).suffix.lower()
        if suffix not in UPLOAD_SUFFIXES:
            return fail("暂不支持该文件格式；请上传文字文档、电子表格、纯文本、便携文档、扫描版文档或图片凭证", 415)
        rel_dir = Path("projects") / project["public_id"] / "originals"
        out_dir = settings.data_root / rel_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        temp_name = f"{uuid.uuid4().hex}_{safe_name}"
        path = out_dir / temp_name
        file.save(path)
        digest = sha256_file(path)
        size = path.stat().st_size
        now = utcnow()
        duplicate = None
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
                cur.execute(
                    "SELECT * FROM bp_sources WHERE project_id=%s AND sha256=%s",
                    (project_id, digest),
                )
                duplicate = cur.fetchone()
                if duplicate:
                    path.unlink(missing_ok=True)
                else:
                    cur.execute(
                        "SELECT COUNT(*) n FROM bp_baseline_revisions WHERE project_id=%s AND invalidated_at IS NULL",
                        (project_id,),
                    )
                    active = int(cur.fetchone()["n"])
                    cur.execute(
                        "SELECT COUNT(*) n FROM bp_outline_items WHERE project_id=%s AND accepted_content IS NOT NULL AND accepted_content<>''",
                        (project_id,),
                    )
                    if active and int(cur.fetchone()["n"]):
                        path.unlink(missing_ok=True)
                        raise BaselineBlocked("已有采纳正文；新增来源会改变底册输入，不能再直接变更", 409)
                    rel = (rel_dir / temp_name).as_posix()
                    cur.execute(
                        "INSERT INTO bp_sources(project_id,original_name,kind,stored_rel,sha256,size_bytes,mime,status,created_at) "
                        "VALUES(%s,%s,%s,%s,%s,%s,%s,'uploaded',%s)",
                        (
                            project_id,
                            original_name,
                            kind,
                            rel,
                            digest,
                            size,
                            str(file.mimetype or "")[:160],
                            now,
                        ),
                    )
                    source_id = cur.lastrowid
                    cur.execute(
                        "UPDATE bp_projects SET stage=CASE WHEN stage IN ('created','sources_ready') THEN 'sources_ready' ELSE stage END,updated_at=%s WHERE id=%s",
                        (now, project_id),
                    )
                    event(conn, project_id, "source_uploaded", f"已上传 {original_name}")
        if duplicate:
            return ok({"duplicate": True, "id": duplicate["id"], "status": duplicate["status"]}, message="相同文件已存在，未重复入库")
        if str(request.form.get("background") or "") == "1":
            job = enqueue_source(project_id, source_id, original_name)
            return ok({"id": source_id, "status": "uploaded", "jobId": job["id"], "background": True},
                      message="来源文件已保存，正在后台解析；可继续浏览或切换页面"), 202
        error = None
        try:
            blocks, meta = ingest_file(project_id, source_id, path, kind)
            refresh_requirement_sections(project_id)
            with transaction() as conn:
                with conn.cursor() as cur:
                    invalidate_active_baseline(conn, project_id, f"新增来源 {original_name}")
                    cur.execute(
                        "UPDATE bp_projects SET updated_at=%s WHERE id=%s", (utcnow(), project_id)
                    )
                    event(conn, project_id, "source_parsed", f"{original_name} 已解析为 {blocks} 个只读块")
                conn.commit()
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            mark_source_failed(source_id, error)
            with transaction() as conn:
                event(conn, project_id, "source_failed", f"{original_name} 解析失败：{error}"[:500])
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id,original_name,kind,status,parse_error,block_count,size_bytes,sha256 FROM bp_sources WHERE id=%s",
                    (source_id,),
                )
                row = cur.fetchone()
        return ok(row), (201 if not error else 422)

    @app.post("/api/sources/<int:source_id>/reparse")
    def reparse_stored_source(source_id):
        body = request.get_json(silent=True) or {}
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT s.*,p.public_id FROM bp_sources s JOIN bp_projects p ON p.id=s.project_id WHERE s.id=%s",
                    (source_id,),
                )
                source = cur.fetchone()
        if not source:
            raise LookupError("来源文件不存在")
        project_id = int(source["project_id"])
        stored = (settings.data_root / source["stored_rel"]).resolve()
        originals = (settings.data_root / "projects" / source["public_id"] / "originals").resolve()
        if originals not in stored.parents or not stored.is_file():
            raise ValueError("原始文件不存在或已被移动，无法重新解析；请删除该来源后重新上传")
        requested_kind = str(body.get("kind") or "").strip().lower()
        if requested_kind and requested_kind not in {"spec", "procurement", "notice", "template", "other"}:
            raise ValueError("未知资料类型")
        inferred = infer_source_kind(source["original_name"])
        # Repair old auto-classification mistakes (e.g. 变更公告 was stored as
        # “other” before the filename rules learned about correction notices).
        kind = requested_kind or (
            inferred if source["kind"] == "other" and inferred != "other" else source["kind"]
        )
        try:
            blocks, meta = reparse_source(project_id, source_id, stored, kind)
        except Exception as exc:
            event_text = f"{source['original_name']} 重新解析失败：{type(exc).__name__}: {exc}"[:500]
            with transaction() as conn:
                event(conn, project_id, "source_reparse_failed", event_text)
            raise
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id,project_id,original_name,kind,sha256,size_bytes,mime,status,parse_error,"
                    "block_count,extract_meta,created_at FROM bp_sources WHERE id=%s",
                    (source_id,),
                )
                row = cur.fetchone()
        return ok({"source": row, "blocks": blocks, "meta": meta})

    @app.delete("/api/sources/<int:source_id>")
    def remove_source(source_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT project_id FROM bp_sources WHERE id=%s", (source_id,))
                existing = cur.fetchone()
        if not existing:
            raise LookupError("来源文件不存在")
        deleted = delete_source(int(existing["project_id"]), source_id)
        stored = (settings.data_root / deleted["stored_rel"]).resolve()
        originals = (settings.data_root / "projects").resolve()
        if originals in stored.parents:
            stored.unlink(missing_ok=True)
        return ok({"deleted": True, "id": deleted["id"], "original_name": deleted["original_name"]})

    @app.get("/api/sources/<int:source_id>/blocks")
    def source_blocks(source_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id,project_id,original_name,stored_rel FROM bp_sources WHERE id=%s", (source_id,))
                source = cur.fetchone()
                if not source:
                    raise LookupError("来源文件不存在")
                cur.execute(
                    "SELECT id,ordinal,block_type,heading_text,clause_no,page_no,content,rich_html,media_json FROM bp_source_blocks "
                    "WHERE source_id=%s ORDER BY ordinal LIMIT 3000",
                    (source_id,),
                )
                blocks = cur.fetchall()
        missing_rich = any(not str(block.get("rich_html") or "").strip() for block in blocks)
        if missing_rich and source.get("stored_rel"):
            stored = (settings.data_root / source["stored_rel"]).resolve()
            if settings.data_root.resolve() in stored.parents and stored.is_file():
                try:
                    backfill_source_rich_blocks(source_id, stored)
                except Exception:
                    pass
                else:
                    with transaction() as conn:
                        with conn.cursor() as cur:
                            cur.execute(
                                "SELECT id,ordinal,block_type,heading_text,clause_no,page_no,content,rich_html,media_json FROM bp_source_blocks "
                                "WHERE source_id=%s ORDER BY ordinal LIMIT 3000",
                                (source_id,),
                            )
                            blocks = cur.fetchall()
        source.pop("stored_rel", None)
        return ok({"source": source, "blocks": blocks})

    @app.get("/api/projects/<int:project_id>/requirements")
    def requirements(project_id):
        category = request.args.get("category")
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
                sql = (
                    "SELECT r.id,r.project_id,r.source_block_id,r.code,r.category,r.title,r.body,r.source_quote,"
                    "r.mandatory,r.status,r.section_block_id,r.section_no,r.section_title,"
                    "b.page_no,b.clause_no,s.original_name,s.kind source_kind "
                    "FROM bp_requirements r LEFT JOIN bp_source_blocks b ON b.id=r.source_block_id "
                    "LEFT JOIN bp_sources s ON s.id=b.source_id WHERE r.project_id=%s"
                )
                params = [project_id]
                if category:
                    sql += " AND r.category=%s"
                    params.append(category)
                sql += " ORDER BY FIELD(r.category,'veto','scoring','qualification','technical','other'),r.id LIMIT 2000"
                cur.execute(sql, params)
                rows = cur.fetchall()
                for row in rows:
                    row["reviewGuide"] = requirement_review_guide(row)
        return ok(rows)

    @app.patch("/api/requirements/<int:requirement_id>")
    def update_requirement(requirement_id):
        body = request.get_json(silent=True) or {}
        fields, params = [], []
        if "title" in body:
            value = str(body["title"] or "").strip()
            if not value:
                return fail("条目标题不能为空")
            fields.append("title=%s")
            params.append(value[:500])
        if "body" in body:
            fields.append("body=%s")
            params.append(str(body["body"] or ""))
        if "status" in body and body["status"] in {"draft", "verified", "dismissed"}:
            fields.append("status=%s")
            params.append(body["status"])
        if not fields:
            return fail("没有可保存的字段")
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT project_id,source_block_id FROM bp_requirements WHERE id=%s", (requirement_id,))
                req = cur.fetchone()
                if not req:
                    raise LookupError("底册条目不存在")
                invalidate_active_baseline(conn, req["project_id"], f"底册条款 #{requirement_id} 被人工修订")
                params.extend([requirement_id])
                cur.execute(f"UPDATE bp_requirements SET {','.join(fields)} WHERE id=%s", params)
                event(conn, req["project_id"], "requirement_updated", f"底册条目 #{requirement_id} 已人工修订")
        refresh_requirement_sections(req["project_id"])
        return ok({"updated": True})

    @app.post("/api/projects/<int:project_id>/outline/build")
    def outline_build(project_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
                cur.execute(
                    "SELECT id FROM bp_baseline_revisions WHERE project_id=%s AND invalidated_at IS NULL LIMIT 1",
                    (project_id,),
                )
                if not cur.fetchone():
                    return fail("请先确认底册，再生成目录", 409)
                cur.execute(
                    "SELECT COUNT(*) n FROM bp_sources WHERE project_id=%s AND status='parsed'",
                    (project_id,),
                )
                if not cur.fetchone()["n"]:
                    return fail("请先成功解析至少一份来源文件")
        body = request.get_json(silent=True) or {}
        try:
            result = build_outline(
                project_id,
                template_id=body.get("templateId"),
                guide_asset_id=body.get("guideAssetId"),
                replace=bool(body.get("replace")),
            )
        except ValueError as exc:
            return fail(str(exc), 400)
        return ok({"created": result["created"], "outline": list_outline(project_id)})

    @app.get("/api/projects/<int:project_id>/outline")
    def outline_list(project_id):
        summary = request.args.get("summary") in {"1", "true", "yes"}
        with transaction() as conn:
            with conn.cursor() as cur:
                project = _project_or_404(cur, project_id)
            items = list_outline(project_id, include_content=not summary)
            links = {} if summary else links_by_outline(conn, project_id)
        if not summary:
            for item in items:
                item["links"] = links.get(int(item["id"]), [])
        return ok({"items": items, "stage": project["stage"], "summary": summary})

    @app.patch("/api/outline/<int:item_id>")
    def outline_patch(item_id):
        body = request.get_json(silent=True) or {}
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_outline_items WHERE id=%s", (item_id,))
                item = cur.fetchone()
                if not item:
                    raise LookupError("章节不存在")
                if body.get("title"):
                    _require_editor(conn, int(item["project_id"]))
                    title = str(body["title"]).strip()
                    if not title:
                        return fail("章节标题不能为空")
                    cur.execute(
                        "UPDATE bp_outline_items SET title=%s,origin='human',updated_at=%s WHERE id=%s",
                        (title[:500], utcnow(), item_id),
                    )
                    event(conn, item["project_id"], "outline_edited", f"目录 {item['code']} 标题已人工调整")
        return ok(next(x for x in list_outline(item["project_id"]) if x["id"] == item_id))

    @app.post("/api/projects/<int:project_id>/outline/items")
    def outline_item_create(project_id):
        body = request.get_json(silent=True) or {}
        parent = body.get("parentId")
        created = add_outline_item(
            project_id,
            int(parent) if parent not in (None, "") else None,
            str(body.get("title") or ""),
        )
        return ok(created), 201

    @app.delete("/api/outline/<int:item_id>")
    def outline_item_delete(item_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT project_id FROM bp_outline_items WHERE id=%s", (item_id,))
                item = cur.fetchone()
        if not item:
            raise LookupError("章节不存在")
        return ok(remove_outline_item(int(item["project_id"]), item_id))

    @app.post("/api/outline/<int:item_id>/move")
    def outline_item_move(item_id):
        body = request.get_json(silent=True) or {}
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT project_id FROM bp_outline_items WHERE id=%s", (item_id,))
                item = cur.fetchone()
        if not item:
            raise LookupError("章节不存在")
        return ok(move_outline_item(int(item["project_id"]), item_id, str(body.get("direction") or "")))

    @app.post("/api/outline/<int:item_id>/reparent")
    def outline_item_reparent(item_id):
        body = request.get_json(silent=True) or {}
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT project_id FROM bp_outline_items WHERE id=%s", (item_id,))
                item = cur.fetchone()
        if not item:
            raise LookupError("章节不存在")
        parent_id = body.get("parentId")
        before_id = body.get("beforeId")
        return ok(reparent_outline_item(
            int(item["project_id"]), item_id,
            int(parent_id) if parent_id not in (None, "") else None,
            int(before_id) if before_id not in (None, "") else None,
        ))

    @app.post("/api/projects/<int:project_id>/outline/links")
    def outline_link_create(project_id):
        body = request.get_json(silent=True) or {}
        if body.get("outlineId") is None or body.get("resourceId") is None:
            raise ValueError("请选择要关联的目录和资料")
        created = add_outline_link(
            project_id, int(body["outlineId"]),
            str(body.get("resourceKind") or ""), int(body["resourceId"]),
        )
        return ok(created), 201

    @app.delete("/api/outline/<int:item_id>/links/<int:link_id>")
    def outline_link_delete(item_id, link_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT project_id FROM bp_outline_items WHERE id=%s", (item_id,)
                )
                item = cur.fetchone()
        if not item:
            raise LookupError("章节不存在")
        return ok(remove_outline_link(int(item["project_id"]), item_id, link_id))

    @app.post("/api/projects/<int:project_id>/outline/confirm")
    def outline_confirm(project_id):
        now = utcnow()
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
                cur.execute(
                    "SELECT id FROM bp_baseline_revisions WHERE project_id=%s AND invalidated_at IS NULL LIMIT 1",
                    (project_id,),
                )
                if not cur.fetchone():
                    return fail("底册尚未确认，请先核对三份来源和底册", 409)
                cur.execute(
                    "SELECT COUNT(*) n FROM bp_sources WHERE project_id=%s AND status='parsed'", (project_id,)
                )
                if not cur.fetchone()["n"]:
                    return fail("请先成功解析来源文件")
                cur.execute("SELECT COUNT(*) n FROM bp_outline_items WHERE project_id=%s", (project_id,))
                if not cur.fetchone()["n"]:
                    return fail("请先生成目录")
                cur.execute(
                    "SELECT COUNT(*) n FROM bp_outline_items WHERE project_id=%s AND accepted_version>0",
                    (project_id,),
                )
                if int(cur.fetchone()["n"] or 0) > 0:
                    return fail("已有章节采纳版本，请先在写作页逐章否决或全部否决，再修改并确认目录", 409)
                cur.execute(
                    "SELECT COUNT(*) n FROM bp_requirements r WHERE r.project_id=%s AND r.category='technical' AND r.status<>'dismissed' "
                    "AND NOT EXISTS("
                    "  SELECT 1 FROM bp_outline_items o "
                    "  JOIN bp_requirements mapped ON mapped.id=o.requirement_id "
                    "  WHERE o.project_id=r.project_id AND mapped.project_id=r.project_id AND ("
                    "    mapped.id=r.id OR ("
                    "      r.section_block_id IS NOT NULL AND mapped.category='technical' "
                    "      AND mapped.section_block_id=r.section_block_id"
                    "    )"
                    "  )"
                    ")",
                    (project_id,),
                )
                missing = int(cur.fetchone()["n"])
                if missing:
                    return fail(f"仍有 {missing} 条技术条款未进入目录，请重新生成目录", missing=missing)
                cur.execute(
                    "UPDATE bp_projects SET stage='outline_confirmed',updated_at=%s WHERE id=%s",
                    (now, project_id),
                )
                event(conn, project_id, "outline_confirmed", "人工已确认目录；后续写作只能使用当前固定输入")
                cur.execute("SELECT * FROM bp_projects WHERE id=%s", (project_id,))
                project = _project_summary(cur, cur.fetchone())
        return ok(project)

    @app.get("/api/sections/<int:section_id>/candidates")
    def section_candidates(section_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_outline_items WHERE id=%s", (section_id,))
                section = cur.fetchone()
                if not section:
                    raise LookupError("章节不存在")
                cur.execute(
                    "SELECT * FROM bp_candidates WHERE section_id=%s ORDER BY version DESC",
                    (section_id,),
                )
                candidates = cur.fetchall()
        for c in candidates:
            if c.get("validation_json"):
                try:
                    c["validation"] = json.loads(c["validation_json"])
                except Exception:
                    c["validation"] = {"warnings": [], "issues": []}
        return ok({"section": section, "candidates": candidates})

    def _enqueue_generation(project_id: int, kind: str, payload: dict):
        with transaction() as conn:
            with conn.cursor() as cur:
                project = _project_or_404(cur, project_id)
                if project["stage"] not in {"outline_confirmed", "writing", "review"}:
                    return None, fail("请先确认目录，再开始生成章节候选")
                roster_error = roster_gate_error(conn, project_id)
                if roster_error:
                    return None, fail(roster_error, 409)
                cur.execute(
                    "SELECT COUNT(*) n FROM bp_jobs WHERE project_id=%s AND status IN ('queued','running','paused')",
                    (project_id,),
                )
                if cur.fetchone()["n"]:
                    cur.execute(
                        "SELECT id FROM bp_jobs WHERE project_id=%s AND status IN ('queued','running','paused') ORDER BY id DESC LIMIT 1",
                        (project_id,),
                    )
                    return None, fail("项目有运行中或已暂停的任务，请在“任务管理”中继续、取消或等待完成后再新建", 409, jobId=cur.fetchone()["id"])
                now = utcnow()
                cur.execute(
                    "INSERT INTO bp_jobs(project_id,kind,status,input_json,progress,attempts,created_at) "
                    "VALUES(%s,%s,'queued',%s,0,0,%s)",
                    (project_id, kind, json.dumps(payload, ensure_ascii=False), now),
                )
                job_id = cur.lastrowid
                event(conn, project_id, "job_queued", f"任务 #{job_id} 已排队")
        return job_id, None

    @app.post("/api/sections/<int:section_id>/generate")
    def section_generate(section_id):
        body = request.get_json(silent=True) or {}
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_outline_items WHERE id=%s", (section_id,))
                section = cur.fetchone()
                if not section:
                    raise LookupError("章节不存在")
                cur.execute("SELECT COUNT(*) n FROM bp_outline_items WHERE parent_id=%s", (section_id,))
                if int(section["level"]) < 2 or cur.fetchone()["n"]:
                    return fail("只能生成末级正文节；带子目录的章节按目录聚合")
                expected = body.get("expectedAcceptedVersion")
                if expected is not None and int(expected) != int(section["accepted_version"]):
                    return fail("当前页码上的已采纳版本已经变化，请刷新后再重写", 409)
        payload = {"sectionIds": [section_id], "instruction": str(body.get("instruction") or "")[:4000]}
        result = _enqueue_generation(section["project_id"], "generate_sections", payload)
        if isinstance(result, tuple) and len(result) == 2:
            job_id, error = result
            if error is not None:
                return error
        else:
            return result
        return ok({"jobId": job_id}), 202

    @app.post("/api/projects/<int:project_id>/generate-all")
    def project_generate_all(project_id):
        body = request.get_json(silent=True) or {}
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
                cur.execute(
                    "SELECT COUNT(*) total, "
                    "SUM(CASE WHEN accepted_content IS NOT NULL AND accepted_content<>'' THEN 1 ELSE 0 END) accepted "
                    "FROM bp_outline_items o WHERE o.project_id=%s AND "
            "o.level BETWEEN 2 AND 5 AND NOT EXISTS (SELECT 1 FROM bp_outline_items c WHERE c.parent_id=o.id)",
                    (project_id,),
                )
                counts = cur.fetchone()
                if not int(counts["total"] or 0):
                    return fail("目录中没有可生成的末级正文节")
                if int(counts["accepted"] or 0) >= int(counts["total"] or 0):
                    return fail("目录中的末级正文节都已有采纳正文；如需更新请逐节重写")
        result = _enqueue_generation(
            project_id, "generate_all", {"instruction": str(body.get("instruction") or "")[:4000]}
        )
        if not isinstance(result, tuple):
            return result
        if result[1] is not None:
            return result[1]
        return ok({"jobId": result[0]}), 202

    @app.post("/api/projects/<int:project_id>/reset-for-rewrite")
    def project_reset_for_rewrite(project_id):
        """Reject every previous candidate, revoke signoff and optionally regenerate all."""
        body = request.get_json(silent=True) or {}
        regenerate = body.get("regenerate", True) is not False
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_projects WHERE id=%s FOR UPDATE", (project_id,))
                project = cur.fetchone()
                if not project:
                    raise LookupError("项目不存在")
                # A global or single-section rejection deliberately returns the
                # project to outline_candidate so the outline can be edited.
                # From there the user may still request a fresh full rewrite.
                if project["stage"] not in {"outline_confirmed", "writing", "review"} and not (
                    regenerate and project["stage"] == "outline_candidate"
                ):
                    return fail("当前项目阶段不能重置写作；请先确认目录")
                cur.execute(
                    "SELECT id,kind FROM bp_jobs WHERE project_id=%s AND status IN ('queued','running','paused') "
                    "ORDER BY id DESC LIMIT 1",
                    (project_id,),
                )
                active = cur.fetchone()
                if active:
                    return fail("项目仍有运行中或已暂停的任务，请在“任务管理”中继续或取消后再重置", 409, jobId=active["id"])
                if regenerate:
                    roster_error = roster_gate_error(conn, project_id)
                    if roster_error:
                        return fail(roster_error, 409)
                leaf_sql = (
                    "SELECT o.id FROM bp_outline_items o LEFT JOIN bp_requirements r ON r.id=o.requirement_id "
                    "WHERE o.project_id=%s AND o.level BETWEEN 2 AND 5 "
                    "AND NOT EXISTS (SELECT 1 FROM bp_outline_items c WHERE c.parent_id=o.id) "
                    "AND (o.requirement_id IS NULL OR r.status<>'dismissed')"
                )
                cur.execute(leaf_sql, (project_id,))
                leaf_ids = [int(r["id"]) for r in cur.fetchall()]
                if not leaf_ids:
                    return fail("目录中没有可重置的末级正文节")
                placeholders = ",".join(["%s"] * len(leaf_ids))
                cur.execute(
                    f"SELECT COUNT(*) n FROM bp_outline_items WHERE id IN ({placeholders}) "
                    "AND accepted_content IS NOT NULL AND accepted_content<>''",
                    leaf_ids,
                )
                accepted = int(cur.fetchone()["n"])
                expected = body.get("expectedAccepted")
                if expected is not None and int(expected) != accepted:
                    return fail("已采纳章节数量已经变化，请刷新后再重置", 409, accepted=accepted)
                cur.execute(
                    "SELECT COUNT(*) n FROM bp_candidates WHERE project_id=%s AND status IN ('candidate','adopted','superseded')",
                    (project_id,),
                )
                candidate_count = int(cur.fetchone()["n"])
                cur.execute(
                    "SELECT id FROM bp_signoffs WHERE project_id=%s AND revoked_at IS NULL FOR UPDATE",
                    (project_id,),
                )
                signoff_ids = [int(r["id"]) for r in cur.fetchall()]
                now = utcnow()
                if signoff_ids:
                    cur.execute(
                        "UPDATE bp_signoffs SET revoked_at=%s WHERE id IN (" + ",".join(["%s"] * len(signoff_ids)) + ")",
                        (now, *signoff_ids),
                    )
                cur.execute(
                    "UPDATE bp_candidates SET status='rejected',updated_at=%s "
                    "WHERE project_id=%s AND status IN ('candidate','adopted','superseded')",
                    (now, project_id),
                )
                rejected = int(cur.rowcount or 0)
                cur.execute(
                    f"UPDATE bp_outline_items SET accepted_version=0,accepted_content=NULL,status='candidate',updated_at=%s "
                    f"WHERE id IN ({placeholders})",
                    (now, *leaf_ids),
                )
                cur.execute(
                    "UPDATE bp_projects SET stage=%s,updated_at=%s WHERE id=%s",
                    ("writing" if regenerate else "outline_candidate", now, project_id),
                )
                event(
                    conn, project_id, "outline_reset",
                    f"已否决全部旧候选并清空 {accepted} 节已采纳正文；下一轮须重新生成、采纳、检查与签认",
                    json.dumps({
                        "clearedSections": len(leaf_ids), "previouslyAccepted": accepted,
                        "candidateCount": candidate_count, "rejectedCandidates": rejected,
                        "revokedSignoffs": len(signoff_ids),
                    }, ensure_ascii=False),
                )
                job_id = None
                if regenerate:
                    instruction = str(body.get("instruction") or "")[:4000]
                    cur.execute(
                        "INSERT INTO bp_jobs(project_id,kind,status,input_json,progress,attempts,created_at) "
                        "VALUES(%s,'generate_all','queued',%s,0,0,%s)",
                        (project_id, json.dumps({"instruction": instruction}, ensure_ascii=False), now),
                    )
                    job_id = cur.lastrowid
                    event(conn, project_id, "job_queued", f"任务 #{job_id} 已排队：重新生成全部 {len(leaf_ids)} 节")
        return ok({
            "reset": True, "clearedSections": len(leaf_ids), "previouslyAccepted": accepted,
            "rejectedCandidates": rejected, "revokedSignoffs": len(signoff_ids),
            "jobId": job_id, "status": "queued" if job_id else "reset",
        }), (202 if job_id else 200)

    @app.get("/api/projects/<int:project_id>/jobs")
    def project_jobs(project_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
                cur.execute(
                    "SELECT id,project_id,kind,status,progress,attempts,error_text,result_json,cancel_requested,"
                    "pause_requested,paused_at,resume_index,resume_count,created_at,started_at,finished_at,"
                    "input_json,lease_until "
                    "FROM bp_jobs WHERE project_id=%s ORDER BY id DESC LIMIT 30",
                    (project_id,),
                )
                rows = cur.fetchall()
            rows = decorate_jobs(conn, rows)
        for row in rows:
            raw_result = row.get("result_json")
            row["hasResult"] = bool(raw_result)
            if raw_result:
                try:
                    parsed_result = json.loads(raw_result)
                except Exception:
                    parsed_result = None
                # List views need only tiny delivery facts (filename/page count).
                # A parsed evidence draft can be 3+ MB; keep lists light and
                # load that payload explicitly through /jobs/<id>/result.
                if len(raw_result) <= 32000:
                    row["result"] = parsed_result
                else:
                    row["result"] = None
                    row["resultOmitted"] = True
            row.pop("result_json", None)
        return ok(rows)

    @app.get("/api/jobs")
    def all_jobs():
        """Task center: recent jobs across projects plus truthful state counts."""
        status_filter = str(request.args.get("status") or "all").strip()
        project_filter = request.args.get("projectId")
        with transaction() as conn:
            with conn.cursor() as cur:
                query = (
                    "SELECT j.id,j.project_id,j.kind,j.status,j.progress,j.attempts,j.error_text,"
                    "j.cancel_requested,j.pause_requested,j.paused_at,j.resume_index,"
                    "j.resume_count,j.created_at,j.started_at,j.finished_at,j.lease_until,j.input_json,"
                    "p.name project_name,p.tender_no project_code "
                    "FROM bp_jobs j JOIN bp_projects p ON p.id=j.project_id"
                )
                where, params = [], []
                if status_filter and status_filter != "all":
                    if status_filter == "abnormal":
                        where.append("j.status IN ('failed','cancelled')")
                    else:
                        where.append("j.status=%s")
                        params.append(status_filter)
                if project_filter:
                    try:
                        params.append(int(project_filter))
                        where.append("j.project_id=%s")
                    except (TypeError, ValueError):
                        return fail("项目编号无效", 400)
                if where:
                    query += " WHERE " + " AND ".join(where)
                query += " ORDER BY j.id DESC LIMIT 200"
                cur.execute(query, tuple(params))
                rows = cur.fetchall()
                rows = decorate_jobs(conn, rows)
                if project_filter:
                    cur.execute("SELECT status,COUNT(*) n FROM bp_jobs WHERE project_id=%s GROUP BY status", (int(project_filter),))
                else:
                    cur.execute("SELECT status,COUNT(*) n FROM bp_jobs GROUP BY status")
                counts = {str(r["status"]): int(r["n"]) for r in cur.fetchall()}
        return ok({
            "jobs": rows, "counts": counts,
            "worker": {"alive": worker.is_alive(), "heartbeat": iso(worker.heartbeat)},
            "total": sum(counts.values()),
            "projectId": int(project_filter) if project_filter else None,
        })

    @app.get("/api/jobs/<int:job_id>")
    def job_diagnostics(job_id):
        """Per-unit checkpoint + the actual last prompt budgets for one job.

        This is a read-only diagnosis.  Prompts can contain project-sensitive
        material, so the route is behind the same Host login as every other API.
        """
        with transaction() as conn:
            try:
                result = job_detail(conn, job_id)
            except LookupError:
                return fail("任务不存在", 404)
        return ok(result)

    @app.get("/api/jobs/<int:job_id>/result")
    def job_result(job_id):
        """Explicit result payload for one job (e.g. a parsed evidence draft)."""
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id,project_id,kind,status,result_json FROM bp_jobs WHERE id=%s",
                    (job_id,),
                )
                job = cur.fetchone()
            if not job:
                return fail("任务不存在", 404)
            raw = job.get("result_json")
            result = None
            if raw:
                try:
                    result = json.loads(raw)
                except Exception:
                    result = None
        return ok({"jobId": job_id, "kind": job["kind"], "status": job["status"], "result": result})

    @app.get("/api/projects/<int:project_id>/prompt-audit")
    def project_prompt_audit(project_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        return ok(build_prompt_audit(project_id))

    @app.get("/api/sections/<int:section_id>/prompt")
    def section_prompt_get(section_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id,project_id FROM bp_outline_items WHERE id=%s", (section_id,))
                row = cur.fetchone()
                if not row:
                    raise LookupError("章节不存在")
                project_id = int(row["project_id"])
        return ok(get_section_prompt(project_id, section_id))

    @app.put("/api/sections/<int:section_id>/prompt")
    def section_prompt_put(section_id):
        body = request.get_json(silent=True) or {}
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id,project_id FROM bp_outline_items WHERE id=%s", (section_id,))
                row = cur.fetchone()
                if not row:
                    raise LookupError("章节不存在")
                project_id = int(row["project_id"])
        result = save_section_prompt(
            project_id, section_id, body.get("promptText"),
            reset=bool(body.get("reset", False)),
        )
        return ok(result)

    @app.post("/api/jobs/<int:job_id>/cancel")
    def job_cancel(job_id):
        now = utcnow()
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_jobs WHERE id=%s", (job_id,))
                job = cur.fetchone()
                if not job:
                    raise LookupError("任务不存在")
                lease_expired = bool(job.get("lease_until") and job["lease_until"] < now)
                if job["status"] in {"queued", "paused"}:
                    cur.execute(
                        "UPDATE bp_jobs SET status='cancelled',finished_at=%s,cancel_requested=0,"
                        "pause_requested=0,paused_at=NULL,lease_owner=NULL,lease_until=NULL WHERE id=%s",
                        (now, job_id),
                    )
                    cancel_model_calls(cur, job_id)
                    event(conn, job["project_id"], "job_cancelled", f"任务 #{job_id} 已取消")
                    return ok({"jobId": job_id, "status": "cancelled"})
                if job["status"] == "running" and lease_expired:
                    # The worker that held this lease is gone. There is nobody
                    # left to observe cancel_requested, so settle it directly.
                    cur.execute(
                        "UPDATE bp_jobs SET status='cancelled',finished_at=%s,cancel_requested=0,"
                        "pause_requested=0,paused_at=NULL,lease_owner=NULL,lease_until=NULL,"
                        "error_text='执行进程已中断，任务已取消' WHERE id=%s",
                        (now, job_id),
                    )
                    cancel_model_calls(cur, job_id)
                    event(conn, job["project_id"], "job_cancelled", f"已取消疑似中断任务 #{job_id}")
                    return ok({"jobId": job_id, "status": "cancelled"})
                if job["status"] == "running":
                    cur.execute("UPDATE bp_jobs SET cancel_requested=1 WHERE id=%s", (job_id,))
                    cancel_model_calls(cur, job_id)
                    event(conn, job["project_id"], "job_cancel_requested", f"已请求取消任务 #{job_id}")
                    return ok({"jobId": job_id, "status": "cancelling"})
        return fail("任务已结束，无需取消", 409, status=job["status"])

    @app.post("/api/jobs/<int:job_id>/pause")
    def job_pause(job_id):
        now = utcnow()
        gen_kinds = {"generate_sections", "generate_all"}
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_jobs WHERE id=%s", (job_id,))
                job = cur.fetchone()
                if not job:
                    raise LookupError("任务不存在")
                status = str(job["status"])
                if status == "paused":
                    return ok({"jobId": job_id, "status": "paused"})
                if status == "queued":
                    cur.execute(
                        "UPDATE bp_jobs SET status='paused',pause_requested=0,paused_at=%s,finished_at=NULL,"
                        "lease_owner=NULL,lease_until=NULL WHERE id=%s",
                        (now, job_id),
                    )
                    event(conn, job["project_id"], "job_paused", f"任务 #{job_id} 已暂停")
                    return ok({"jobId": job_id, "status": "paused"})
                lease_expired = bool(job.get("lease_until") and job["lease_until"] < now)
                if status == "running" and lease_expired:
                    return fail("任务执行进程疑似中断，不能暂停；请重新排队或取消", 409, status="interrupted")
                if status == "running" and job["kind"] in gen_kinds:
                    cur.execute("UPDATE bp_jobs SET pause_requested=1 WHERE id=%s", (job_id,))
                    event(conn, job["project_id"], "job_pause_requested", f"已请求暂停任务 #{job_id}，将在当前步骤完成后停在安全点")
                    return ok({"jobId": job_id, "status": "pausing"})
                if status == "running":
                    return fail("该任务正在执行不可中断的文档/文件处理，不能安全暂停；请等待完成或取消", 409, status=status)
        return fail("当前任务状态不可暂停", 409, status=str(job.get("status") or ""))

    @app.post("/api/jobs/<int:job_id>/resume")
    def job_resume(job_id):
        body = request.get_json(silent=True) or {}
        now = utcnow()
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_jobs WHERE id=%s FOR UPDATE", (job_id,))
                job = cur.fetchone()
                if not job:
                    raise LookupError("任务不存在")
                if job["status"] != "paused":
                    return fail("只有已暂停的任务可以继续", 409, status=str(job["status"]))
                payload = {}
                try:
                    payload = json.loads(job.get("input_json") or "{}")
                except Exception:
                    payload = {}
                if body.get("compactionScale") is not None:
                    request_context_compaction(payload, body.get("compactionScale"))
                    cur.execute("UPDATE bp_jobs SET input_json=%s WHERE id=%s",
                                (json.dumps(payload, ensure_ascii=False), job_id))
                cur.execute(
                    "UPDATE bp_jobs SET status='queued',pause_requested=0,cancel_requested=0,paused_at=NULL,"
                    "finished_at=NULL,error_text=NULL,lease_owner=NULL,lease_until=NULL,"
                    "resume_count=resume_count+1 WHERE id=%s",
                    (job_id,),
                )
                event(conn, job["project_id"], "job_resumed",
                      f"任务 #{job_id} 已继续，将从第 {int(job.get('resume_index') or 0)+1} 个单元开始"
                      + ("，并启用上下文压缩" if body.get("compactionScale") is not None else ""))
                return ok({"jobId": job_id, "status": "queued", "resumeIndex": int(job.get("resume_index") or 0)})

    @app.post("/api/jobs/<int:job_id>/retry")
    def job_retry(job_id):
        body = request.get_json(silent=True) or {}
        now = utcnow()
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_jobs WHERE id=%s FOR UPDATE", (job_id,))
                job = cur.fetchone()
                if not job:
                    raise LookupError("任务不存在")
                status = str(job["status"])
                expired = bool(job.get("lease_until") and job["lease_until"] < now)
                if status not in {"failed", "cancelled"} and not (status == "running" and expired):
                    return fail("只有失败、已取消或租约已过期的中断任务可以重新执行", 409, status=status)
                payload = {}
                try:
                    payload = json.loads(job.get("input_json") or "{}")
                except Exception:
                    payload = {}
                if body.get("compactionScale") is not None:
                    if job.get("kind") not in {"generate_sections", "generate_all"}:
                        return fail("只有正文生成任务支持上下文压缩；导出、渲染和文件任务请直接重试", 400)
                    request_context_compaction(payload, body.get("compactionScale"))
                    cur.execute("UPDATE bp_jobs SET input_json=%s WHERE id=%s",
                                (json.dumps(payload, ensure_ascii=False), job_id))
                cur.execute(
                    "UPDATE bp_jobs SET status='queued',cancel_requested=0,pause_requested=0,paused_at=NULL,"
                    "finished_at=NULL,error_text=NULL,result_json=NULL,lease_owner=NULL,lease_until=NULL,"
                    "attempts=0,resume_count=resume_count+1 WHERE id=%s",
                    (job_id,),
                )
                cancel_model_calls(cur, job_id)
                event(conn, job["project_id"], "job_retried",
                      f"任务 #{job_id} 已重新排队，保留原任务编号与已保存进度"
                      + ("，并压缩上下文后继续" if body.get("compactionScale") is not None else ""))
                result = {"jobId": job_id, "status": "queued", "resumeIndex": int(job.get("resume_index") or 0)}
                if body.get("compactionScale") is not None:
                    result["compaction"] = payload.get("contextCompaction")
                return ok(result)

    @app.get("/api/projects/<int:project_id>/events")
    def project_events(project_id):
        after = int(request.args.get("after", "0") or 0)
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
                cur.execute(
                    "SELECT id,event_type,message,payload,created_at FROM bp_events WHERE project_id=%s AND id>%s ORDER BY id LIMIT 300",
                    (project_id, after),
                )
                rows = cur.fetchall()
        for row in rows:
            if row.get("payload"):
                try:
                    row["payload"] = json.loads(row["payload"])
                except Exception:
                    pass
        return ok(rows)

    @app.get("/api/projects/<int:project_id>/stream")
    def project_stream(project_id):
        """Short-lived SSE stream; EventSource automatically reconnects with Last-Event-ID."""
        header_id = request.headers.get("Last-Event-ID") or request.args.get("after") or "0"
        try:
            cursor = max(0, int(header_id))
        except (TypeError, ValueError):
            cursor = 0
        once = request.args.get("once") == "1"
        try:
            seconds = min(max(float(request.args.get("seconds", "20")), 0.2), 30.0)
        except (TypeError, ValueError):
            seconds = 20.0
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)

        def pack(row):
            if row.get("payload"):
                try:
                    row["payload"] = json.loads(row["payload"])
                except Exception:
                    pass
            data = json.dumps(row, ensure_ascii=False, default=str)
            return f"id: {row['id']}\nevent: bid-event\ndata: {data}\n\n"

        def generate():
            last_id = cursor
            started = time.monotonic()
            last_beat = started
            yield "retry: 1800\n: connected\n\n"
            while True:
                with transaction() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "SELECT id,event_type,message,payload,created_at FROM bp_events "
                            "WHERE project_id=%s AND id>%s ORDER BY id LIMIT 200",
                            (project_id, last_id),
                        )
                        rows = cur.fetchall()
                for row in rows:
                    last_id = max(last_id, int(row["id"]))
                    yield pack(row)
                if once:
                    break
                now = time.monotonic()
                if now - started >= seconds:
                    break
                if not rows and now - last_beat >= 7:
                    last_beat = now
                    yield ": keep-alive\n\n"
                time.sleep(0.6)

        return Response(
            stream_with_context(generate()),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/sections/<int:section_id>/candidates/<int:candidate_id>/adopt")
    def candidate_adopt(section_id, candidate_id):
        body = request.get_json(silent=True) or {}
        now = utcnow()
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_outline_items WHERE id=%s FOR UPDATE", (section_id,))
                section = cur.fetchone()
                if not section:
                    raise LookupError("章节不存在")
                expected = body.get("expectedAcceptedVersion")
                if expected is not None and int(expected) != int(section["accepted_version"]):
                    return fail("已采纳版本已被其他操作更新，请刷新后重试", 409)
                cur.execute(
                    "SELECT * FROM bp_candidates WHERE id=%s AND section_id=%s AND project_id=%s FOR UPDATE",
                    (candidate_id, section_id, section["project_id"]),
                )
                candidate = cur.fetchone()
                if not candidate:
                    raise LookupError("候选版本不存在")
                if candidate["status"] == "rejected":
                    return fail("该候选已驳回，不能直接采纳")
                edited = body.get("content")
                content = candidate["content"]
                chosen_id, chosen_version, source = candidate["id"], int(candidate["version"]), candidate["source"]
                if isinstance(edited, str) and edited.strip() and edited.strip() != candidate["content"].strip():
                    content = edited.strip()
                    cur.execute("SELECT COALESCE(MAX(version),0) v FROM bp_candidates WHERE section_id=%s", (section_id,))
                    chosen_version = int(cur.fetchone()["v"]) + 1
                    cur.execute(
                        "INSERT INTO bp_candidates(project_id,section_id,version,content,source,status,job_id,"
                        "validation_json,created_at,updated_at,adopted_at) VALUES(%s,%s,%s,%s,'human','adopted',NULL,%s,%s,%s,%s)",
                        (
                            section["project_id"],
                            section_id,
                            chosen_version,
                            content,
                            json.dumps({"warnings": [{"code": "human_edited", "message": "人工修订版本；请复核事实与格式"}], "issues": [], "chars": len(content)}, ensure_ascii=False),
                            now,
                            now,
                            now,
                        ),
                    )
                    chosen_id = cur.lastrowid
                    cur.execute(
                        "UPDATE bp_candidates SET status='superseded' WHERE section_id=%s AND status='adopted' AND id<>%s",
                        (section_id, chosen_id),
                    )
                else:
                    cur.execute(
                        "UPDATE bp_candidates SET status='superseded' WHERE section_id=%s AND status='adopted' AND id<>%s",
                        (section_id, chosen_id),
                    )
                    cur.execute(
                        "UPDATE bp_candidates SET status='adopted',adopted_at=%s,updated_at=%s WHERE id=%s",
                        (now, now, chosen_id),
                    )
                cur.execute(
                    "UPDATE bp_outline_items SET accepted_version=%s,accepted_content=%s,status='accepted',updated_at=%s WHERE id=%s",
                    (chosen_version, content, now, section_id),
                )
                cur.execute(
                    "UPDATE bp_projects SET stage=CASE WHEN stage IN ('outline_confirmed','writing') THEN 'review' ELSE stage END,updated_at=%s WHERE id=%s",
                    (now, section["project_id"]),
                )
                event(
                    conn,
                    section["project_id"],
                    "candidate_adopted",
                    f"{section['code']} {section['title']} 已采纳 r{chosen_version}" + ("（人工修订）" if source == "human" or content != candidate["content"] else ""),
                )
                cur.execute("SELECT * FROM bp_candidates WHERE id=%s", (chosen_id,))
                adopted = cur.fetchone()
                cur.execute("SELECT accepted_version,accepted_content,status,updated_at FROM bp_outline_items WHERE id=%s", (section_id,))
                updated = cur.fetchone()
        return ok({"candidate": adopted, "section": updated})

    @app.post("/api/projects/<int:project_id>/adopt-ready")
    def project_adopt_ready(project_id):
        """Adopt the latest eligible candidate for every unaccepted leaf.

        This is an explicit human bulk action: it never generates content and
        never replaces a section that already has an accepted version. Sections
        without a non-rejected candidate are reported as skipped so the user
        can handle them one by one.
        """
        now = utcnow()
        adopted_rows, skipped = [], []
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id,stage FROM bp_projects WHERE id=%s FOR UPDATE", (project_id,))
                project = cur.fetchone()
                if not project:
                    raise LookupError("项目不存在")
                cur.execute(
                    "SELECT id,parent_id,level,code,title,accepted_version FROM bp_outline_items WHERE project_id=%s "
                    "ORDER BY id FOR UPDATE", (project_id,),
                )
                all_rows = cur.fetchall()
                parent_ids = {row["parent_id"] for row in all_rows if row["parent_id"] is not None}
                # The outline is an arbitrary-depth tree.  A leaf is derived
                # from the absence of children; there is no stored is_leaf flag.
                sections = [row for row in all_rows
                            if int(row["level"] or 0) >= 2 and row["id"] not in parent_ids
                            and int(row["accepted_version"] or 0) == 0]
                for section in sections:
                    cur.execute(
                        "SELECT id,version,content,source FROM bp_candidates WHERE project_id=%s AND section_id=%s "
                        "AND status='candidate' ORDER BY version DESC,id DESC LIMIT 1 FOR UPDATE",
                        (project_id, section["id"]),
                    )
                    candidate = cur.fetchone()
                    if not candidate or not str(candidate["content"] or "").strip():
                        skipped.append({"sectionId": section["id"], "code": section["code"],
                                        "title": section["title"], "reason": "没有可采纳的候选稿"})
                        continue
                    cur.execute(
                        "UPDATE bp_candidates SET status='adopted',adopted_at=%s,updated_at=%s WHERE id=%s",
                        (now, now, candidate["id"]),
                    )
                    cur.execute(
                        "UPDATE bp_outline_items SET accepted_version=%s,accepted_content=%s,status='accepted',updated_at=%s WHERE id=%s",
                        (int(candidate["version"]), candidate["content"], now, section["id"]),
                    )
                    adopted_rows.append({"sectionId": section["id"], "code": section["code"],
                                         "title": section["title"], "version": int(candidate["version"]),
                                         "candidateId": candidate["id"]})
                if adopted_rows:
                    cur.execute(
                        "UPDATE bp_projects SET stage=CASE WHEN stage IN ('outline_confirmed','writing') THEN 'review' ELSE stage END,updated_at=%s WHERE id=%s",
                        (now, project_id),
                    )
                    event(conn, project_id, "bulk_adopted",
                          f"批量采纳 {len(adopted_rows)} 个章节的最新候选稿；未采纳 {len(skipped)} 个无候选章节")
        return ok({"adopted": len(adopted_rows), "skipped": len(skipped), "items": adopted_rows,
                   "skippedItems": skipped})

    @app.post("/api/candidates/<int:candidate_id>/reject")
    def candidate_reject(candidate_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_candidates WHERE id=%s", (candidate_id,))
                candidate = cur.fetchone()
                if not candidate:
                    raise LookupError("候选版本不存在")
                if candidate["status"] == "adopted":
                    return fail("已采纳版本不能驳回；请采纳其他版本或重新生成以覆盖")
                cur.execute("UPDATE bp_candidates SET status='rejected',updated_at=%s WHERE id=%s", (utcnow(), candidate_id))
        return ok({"rejected": True})

    @app.post("/api/sections/<int:section_id>/unadopt")
    def section_unadopt(section_id):
        """Withdraw one accepted section; keep its candidate for re-adoption.

        Refusing an adopted version is deliberately explicit.  It clears the
        accepted text, marks the previously adopted candidate as rejected so
        that a later bulk adoption cannot silently restore it, and revokes any
        signature.  The author must generate or choose a fresh candidate.  Once
        no accepted sections remain, directory edits are unlocked so the user
        can restructure before bulk adoption.
        """
        now = utcnow()
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_outline_items WHERE id=%s FOR UPDATE", (section_id,))
                section = cur.fetchone()
                if not section:
                    raise LookupError("章节不存在")
                if int(section.get("accepted_version") or 0) <= 0:
                    return fail("本节尚未采纳，无需否决采纳版本", 409)
                project_id = int(section["project_id"])
                cur.execute("SELECT id,stage FROM bp_projects WHERE id=%s FOR UPDATE", (project_id,))
                project = cur.fetchone()
                cur.execute(
                    "SELECT id FROM bp_jobs WHERE project_id=%s AND status IN ('queued','running','paused') LIMIT 1",
                    (project_id,),
                )
                if cur.fetchone():
                    return fail("项目仍有后台任务运行中或已暂停，请等待完成或在“任务管理”中取消后再否决", 409)
                cur.execute(
                    "UPDATE bp_candidates SET status='rejected',updated_at=%s "
                    "WHERE project_id=%s AND section_id=%s AND version=%s AND status='adopted'",
                    (now, project_id, section_id, int(section["accepted_version"])),
                )
                cur.execute(
                    "UPDATE bp_outline_items SET accepted_version=0,accepted_content=NULL,status='candidate',updated_at=%s "
                    "WHERE id=%s",
                    (now, section_id),
                )
                cur.execute("SELECT id FROM bp_signoffs WHERE project_id=%s AND revoked_at IS NULL FOR UPDATE", (project_id,))
                signoffs = [int(r["id"]) for r in cur.fetchall()]
                if signoffs:
                    marks = ",".join(["%s"] * len(signoffs))
                    cur.execute(f"UPDATE bp_signoffs SET revoked_at=%s WHERE id IN ({marks})", (now, *signoffs))
                cur.execute(
                    "SELECT COUNT(*) n FROM bp_outline_items WHERE project_id=%s AND accepted_version>0",
                    (project_id,),
                )
                remaining = int(cur.fetchone()["n"])
                if remaining == 0:
                    cur.execute(
                        "UPDATE bp_projects SET stage='outline_candidate',updated_at=%s WHERE id=%s",
                        (now, project_id),
                    )
                event(
                    conn, project_id, "section_unadopted",
                    f"已否决章节 {section['code']} {section['title']} 的已采纳版本；仍需重新复核与批量采纳",
                    json.dumps({"sectionId": section_id, "code": section["code"],
                                "remainingAccepted": remaining, "revokedSignoffs": len(signoffs)}, ensure_ascii=False),
                )
        return ok({"rejectedAdoption": True, "sectionId": section_id, "remainingAccepted": remaining,
                   "revokedSignoffs": len(signoffs), "directoryEditable": remaining == 0})

    @app.post("/api/projects/<int:project_id>/exports")
    def export_create(project_id):
        body = request.get_json(silent=True) or {}
        result = build_export_from_request(project_id, body)
        return ok(result), 201

    def _enqueue_export_job(project_id: int, kind: str, payload: dict):
        """Queue a file-producing task under the same per-project lock as writing."""
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
                cur.execute(
                    "SELECT id,kind FROM bp_jobs WHERE project_id=%s AND status IN ('queued','running','paused') "
                    "ORDER BY id DESC LIMIT 1",
                    (project_id,),
                )
                active = cur.fetchone()
                if active:
                    return None, fail(
                        "项目已有运行中或已暂停的任务，请在“任务管理”中继续、取消或等待完成", 409, jobId=active["id"]
                    )
                now = utcnow()
                cur.execute(
                    "INSERT INTO bp_jobs(project_id,kind,status,input_json,progress,attempts,created_at) "
                    "VALUES(%s,%s,'queued',%s,0,0,%s)",
                    (project_id, kind, json.dumps(payload, ensure_ascii=False), now),
                )
                job_id = cur.lastrowid
                label = "生成技术文件" if kind == "export_document" else "渲染回读"
                event(conn, project_id, "job_queued", f"{label}任务 #{job_id} 已排队，可切换菜单继续其他工作")
        return job_id, None

    @app.post("/api/projects/<int:project_id>/export-jobs")
    def export_job_create(project_id):
        """Queue document generation (including signed auto-render) and return at once."""
        payload = prepare_export_payload(project_id, request.get_json(silent=True) or {})
        job_id, error = _enqueue_export_job(project_id, "export_document", payload)
        if error is not None:
            return error
        return ok({"jobId": job_id, "kind": "export_document", "status": "queued"}), 202

    @app.post("/api/exports/<int:export_id>/render-jobs")
    def export_render_job_create(export_id):
        """Queue a rendering/readback task for an existing export."""
        body = request.get_json(silent=True) or {}
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id,project_id FROM bp_exports WHERE id=%s", (export_id,))
                export = cur.fetchone()
                if not export:
                    raise LookupError("导出记录不存在")
        payload = {
            "exportId": export_id,
            "renderer": str(body.get("renderer") or "").strip() or None,
        }
        job_id, error = _enqueue_export_job(export["project_id"], "render_document", payload)
        if error is not None:
            return error
        return ok({"jobId": job_id, "kind": "render_document", "status": "queued"}), 202

    @app.get("/api/projects/<int:project_id>/exports")
    def export_list(project_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
                cur.execute(
                    "SELECT MAX(created_at) AS reset_at FROM bp_events "
                    "WHERE project_id=%s AND event_type='outline_reset'",
                    (project_id,),
                )
                reset_at = (cur.fetchone() or {}).get("reset_at")
                cur.execute(
                    "SELECT e.id,e.filename,e.sha256,e.size_bytes,e.section_count,e.mode,e.dark_mode,e.layout_json,"
                    "e.signoff_id,e.template_id,e.template_name,e.created_at,s.revoked_at AS _signoff_revoked_at "
                    "FROM bp_exports e LEFT JOIN bp_signoffs s ON s.id=e.signoff_id "
                    "WHERE e.project_id=%s ORDER BY e.id DESC",
                    (project_id,),
                )
                rows = cur.fetchall()
        for row in rows:
            revoked_at = row.pop("_signoff_revoked_at", None)
            row["isHistorical"] = bool(
                (row.get("mode") == "signed" and revoked_at)
                or (reset_at and row.get("created_at") and row["created_at"] <= reset_at)
            )
            row["render"] = latest_render(row["id"])
        return ok(rows)

    @app.delete("/api/exports/<int:export_id>")
    def export_delete(export_id):
        """Delete one generated export and every derived render file.

        This only removes delivery artifacts.  Accepted sections, candidates,
        signoffs and checks are intentional audit records and are never changed
        by deleting a generated copy.  Running render tasks are refused so a
        worker cannot keep writing into a half-deleted export.
        """
        removed_files, missing_files, failed_files = [], [], []
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id,project_id,filename,stored_rel,size_bytes FROM bp_exports "
                    "WHERE id=%s FOR UPDATE",
                    (export_id,),
                )
                row = cur.fetchone()
                if not row:
                    raise LookupError("导出记录不存在，可能已被删除")
                cur.execute(
                    "SELECT id,kind,input_json FROM bp_jobs WHERE project_id=%s "
                    "AND status IN ('queued','running','paused','pause_requested') "
                    "AND kind='render_document'",
                    (int(row["project_id"]),),
                )
                for job in cur.fetchall():
                    try:
                        payload = json.loads(job.get("input_json") or "{}")
                        active_export = int(payload.get("exportId") or 0)
                    except (TypeError, ValueError, json.JSONDecodeError):
                        active_export = 0
                    if active_export == export_id:
                        return fail(
                            f"该文件正在后台渲染回读（任务 #{job['id']}），完成后才能删除",
                            409,
                            jobId=int(job["id"]),
                        )
                cur.execute(
                    "SELECT id,pdf_rel FROM bp_render_runs WHERE export_id=%s ORDER BY id",
                    (export_id,),
                )
                render_rows = cur.fetchall()
                paths = [str(row["stored_rel"] or "")]
                paths.extend(str(item.get("pdf_rel") or "") for item in render_rows)
                # Keep the audit trail, but deleting a file is not a check-input
                # change.  The cached check can remain reusable.
                event(
                    conn, int(row["project_id"]), "export_deleted",
                    f"已删除导出文件《{row['filename']}》",
                    json.dumps(
                        {"exportId": export_id, "filename": row["filename"],
                         "sizeBytes": int(row["size_bytes"] or 0),
                         "renderRuns": len(render_rows)},
                        ensure_ascii=False,
                    ),
                )
                cur.execute("DELETE FROM bp_render_runs WHERE export_id=%s", (export_id,))
                cur.execute("DELETE FROM bp_exports WHERE id=%s", (export_id,))
        root = settings.data_root.resolve()
        for rel in dict.fromkeys(p for p in paths if p):
            path = (root / rel).resolve()
            if root not in path.parents:
                failed_files.append(rel)
                continue
            if not path.exists():
                missing_files.append(rel)
                continue
            try:
                path.unlink()
                removed_files.append(rel)
            except OSError:
                failed_files.append(rel)
        return ok({
            "deleted": True, "exportId": export_id,
            "removedFiles": len(removed_files), "alreadyMissing": len(missing_files),
            "failedFiles": len(failed_files),
        })

    @app.get("/api/exports/<int:export_id>/download")
    def export_download(export_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_exports WHERE id=%s", (export_id,))
                row = cur.fetchone()
                if not row:
                    raise LookupError("导出记录不存在")
        root = settings.data_root.resolve()
        path = (root / row["stored_rel"]).resolve()
        if root not in path.parents or not path.is_file():
            raise LookupError("导出文件不存在，请重新导出")
        return send_file(path, as_attachment=True, download_name=row["filename"], conditional=True)

    @app.get("/api/exports/<int:export_id>/render")
    def export_render_get(export_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM bp_exports WHERE id=%s", (export_id,))
                if not cur.fetchone():
                    raise LookupError("导出记录不存在")
        return ok(latest_render(export_id))

    @app.post("/api/exports/<int:export_id>/render")
    def export_render_run(export_id):
        body = request.get_json(silent=True) or {}
        result = render_export(export_id, preferred=str(body.get("renderer") or "").strip() or None)
        return ok(result), 201

    @app.get("/api/exports/<int:export_id>/render.pdf")
    def export_render_download(export_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM bp_render_runs WHERE export_id=%s AND status='completed' ORDER BY id DESC LIMIT 1", (export_id,))
                row = cur.fetchone()
        if not row or not row["pdf_rel"]:
            raise LookupError("该导出尚无成功的渲染回读")
        root = settings.data_root.resolve()
        path = (root / row["pdf_rel"]).resolve()
        if root not in path.parents or not path.is_file():
            raise LookupError("渲染 PDF 不存在，请重新回读")
        return send_file(path, as_attachment=True, download_name=(row["pdf_rel"].split("/")[-1]), conditional=True)

    # ---------- M4：企业素材、参考模板与数字/期限证据台账 ----------
    @app.get("/api/projects/<int:project_id>/assets")
    def project_assets(project_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        return ok({"items": list_assets(project_id)})

    @app.post("/api/projects/<int:project_id>/assets")
    def project_asset_upload(project_id):
        file = request.files.get("file")
        if not file or not file.filename:
            return fail("请选择企业素材文件")
        shared = str(request.form.get("scope") or "project").lower() == "global"
        if str(request.form.get("background") or "") == "1":
            try:
                job = enqueue_upload(project_id, "import_asset", file, {
                    "title": request.form.get("title") or "",
                    "kind": request.form.get("kind") or "other",
                    "summary": request.form.get("summary") or "",
                    "validUntil": request.form.get("validUntil") or "",
                    "shared": shared,
                })
            except ValueError as exc:
                return fail(str(exc), 422)
            return ok(job, message="企业素材已交给后台解析入库，可继续切换页面；完成后自动刷新"), 202
        try:
            asset = save_asset(
                project_id, file,
                title=request.form.get("title") or "",
                kind=request.form.get("kind") or "other",
                summary=request.form.get("summary") or "",
                valid_until=request.form.get("validUntil") or "",
                shared=shared,
            )
        except ValueError as exc:
            return fail(str(exc), 422)
        if asset.get("duplicate"):
            return ok(asset, message="相同企业素材已存在，未重复入库")
        return ok(asset), 201

    @app.patch("/api/assets/<int:asset_id>")
    def project_asset_update(asset_id):
        return ok(update_asset(asset_id, request.get_json(silent=True) or {}))

    @app.post("/api/assets/bulk-scope")
    def project_assets_scope_many():
        body = request.get_json(silent=True) or {}
        try:
            return ok(bulk_set_material_scope("asset", body.get("ids"), body.get("scope")))
        except ValueError as exc:
            return fail(str(exc), 400)
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.delete("/api/assets/<int:asset_id>")
    def project_asset_delete(asset_id):
        return ok(delete_asset(asset_id))

    @app.get("/api/assets/<int:asset_id>/file")
    def project_asset_file(asset_id):
        path, row = get_asset_file(asset_id)
        return send_file(path, as_attachment=request.args.get("download") == "1",
                         download_name=row["original_name"], conditional=True)

    @app.get("/api/assets/<int:asset_id>")
    def project_asset_detail(asset_id):
        return ok(get_asset_detail(asset_id))

    @app.get("/api/assets/<int:asset_id>/preview")
    def project_asset_preview(asset_id):
        path, row = get_asset_file(asset_id)
        if str(row.get("mime_type") or "").startswith("image/"):
            return ok({
                "assetId": asset_id, "title": row.get("title"), "nativeImage": True,
                "blocks": [], "total": 1, "offset": 0, "limit": 1, "hasMore": False,
                "imageCount": 1, "mimeType": row.get("mime_type"),
            })
        result = document_preview(path, request.args.get("offset", 0), request.args.get("limit", 6))
        result.update({
            "assetId": asset_id, "title": row.get("title"),
            "originalName": row.get("original_name"),
        })
        return ok(result)

    @app.get("/api/projects/<int:project_id>/templates")
    def project_templates(project_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        return ok({"items": list_templates(project_id)})

    # ---------- 影像证据：OCR、整页凭证、图文配比与暗标准入 ----------
    @app.get("/api/projects/<int:project_id>/media")
    def project_media_list(project_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        rows = list_media(project_id)
        return ok({"items": rows, "stats": media_stats(rows)})

    @app.get("/api/projects/<int:project_id>/media-stats")
    def project_media_stats(project_id):
        """Return only the delivery/media counters without the OCR payload."""
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        return ok({"stats": media_stats_for_project(project_id)})

    @app.post("/api/projects/<int:project_id>/media")
    def project_media_upload(project_id):
        file = request.files.get("file")
        if not file or not file.filename:
            return fail("请选择图片或扫描 PDF 证据")
        form = request.form
        def optional_bool(name):
            if name not in form:
                return None
            return str(form.get(name) or "").lower() in {"1", "true", "yes", "on"}
        target = 0 if str(form.get("scope") or "project").lower() == "global" else project_id
        if str(form.get("background") or "") == "1":
            job = enqueue_upload(project_id, "import_media", file, {
                "title": form.get("title") or "", "kind": form.get("kind") or "auto",
                "caption": form.get("caption") or "", "fullPage": optional_bool("fullPage"),
                "darkAllowed": optional_bool("darkAllowed"), "shared": target == 0,
                "groupByChapter": optional_bool("groupByChapter"),
            })
            return ok(job, message="影像凭证已交给后台识别并入库，可继续切换页面；完成后自动刷新"), 202
        try:
            result = import_media(
                target, file,
                title=form.get("title") or "",
                kind=form.get("kind") or "auto",
                caption=form.get("caption") or "",
                full_page=optional_bool("fullPage"),
                dark_allowed=optional_bool("darkAllowed"),
                group_by_chapter=optional_bool("groupByChapter"),
            )
        except ValueError as exc:
            return fail(str(exc), 422)
        if result.get("duplicate"):
            return ok(result, message="相同原始凭证已存在，未重复登记")
        return ok(result), 201

    @app.patch("/api/media/<int:media_id>")
    def project_media_update(media_id):
        try:
            return ok(update_media(media_id, request.get_json(silent=True) or {}))
        except ValueError as exc:
            return fail(str(exc), 422)

    @app.delete("/api/media/<int:media_id>")
    def project_media_delete(media_id):
        try:
            return ok(delete_media(media_id))
        except ValueError as exc:
            return fail(str(exc), 422)

    @app.post("/api/projects/<int:project_id>/media/bulk-delete")
    def project_media_delete_many(project_id):
        """Delete all images belonging to one original file/group atomically."""
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        body = request.get_json(silent=True) or {}
        try:
            return ok(delete_media_many(project_id, body.get("ids")))
        except ValueError as exc:
            return fail(str(exc), 400)
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.post("/api/media/bulk-scope")
    def project_media_scope_many():
        body = request.get_json(silent=True) or {}
        try:
            return ok(update_media_scope_many(body.get("ids"), body.get("scope")))
        except ValueError as exc:
            return fail(str(exc), 400)
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.get("/api/media/<int:media_id>/file")
    def project_media_file(media_id):
        path, row = get_media_file(media_id)
        root = settings.data_root.resolve()
        if root not in path.parents or not path.is_file():
            raise LookupError("影像证据文件不存在")
        return send_file(path, mimetype=row["mime_type"], as_attachment=request.args.get("download") == "1",
                         download_name=row["original_name"], conditional=True)

    @app.post("/api/projects/<int:project_id>/templates")
    def project_template_upload(project_id):
        file = request.files.get("file")
        if not file or not file.filename:
            return fail("请选择 .docx 参考模板")
        shared = str(request.form.get("scope") or "project").lower() == "global"
        template_role = str(request.form.get("role") or "reference").strip().lower()
        if template_role not in {"reference", "format"}:
            return fail("模板用途仅支持参考模板或技术文件格式模板", 422)
        if str(request.form.get("background") or "") == "1":
            try:
                job = enqueue_upload(project_id, "import_template", file, {"shared": shared, "role": template_role})
            except ValueError as exc:
                return fail(str(exc), 422)
            return ok(job, message="模板已交给后台解析，可继续切换页面；完成后自动刷新"), 202
        try:
            template = save_template(project_id, file, shared=shared, role=template_role)
        except ValueError as exc:
            return fail(str(exc), 422)
        if template.get("duplicate"):
            return ok(template, message="相同参考模板已存在，未重复入库")
        return ok(template), 201

    @app.patch("/api/templates/<int:template_id>")
    def project_template_update(template_id):
        body = request.get_json(silent=True) or {}
        try:
            if "scope" in body:
                result = set_template_scope(template_id, str(body.get("scope") or ""))
                if str(body.get("status") or "").strip():
                    result = set_template_status(template_id, str(body.get("status") or ""))
                return ok(result)
            return ok(set_template_status(template_id, str(body.get("status") or "")))
        except ValueError as exc:
            return fail(str(exc), 422)

    @app.post("/api/templates/bulk-scope")
    def project_templates_scope_many():
        body = request.get_json(silent=True) or {}
        try:
            return ok(bulk_set_material_scope("template", body.get("ids"), body.get("scope")))
        except ValueError as exc:
            return fail(str(exc), 400)
        except LookupError as exc:
            return fail(str(exc), 404)

    @app.delete("/api/templates/<int:template_id>")
    def project_template_delete(template_id):
        return ok(delete_template(template_id))

    @app.get("/api/templates/<int:template_id>/file")
    def project_template_file(template_id):
        path, row = get_template_file(template_id)
        return send_file(path, as_attachment=request.args.get("download") == "1",
                         download_name=row["original_name"], conditional=True)

    @app.get("/api/templates/<int:template_id>/preview")
    def project_template_preview(template_id):
        path, row = get_template_file(template_id)
        result = document_preview(path, request.args.get("offset", 0), request.args.get("limit", 6))
        result.update({
            "templateId": template_id, "title": row.get("original_name"),
            "originalName": row.get("original_name"),
            "isGlobal": int(row.get("project_id") or 0) == 0,
        })
        return ok(result)

    @app.get("/api/templates/<int:template_id>/block-image/<int:ordinal>/<int:image_index>")
    def project_template_block_image(template_id, ordinal, image_index):
        """Read one original image from a Word template for draft preview/export."""
        path, _row = get_template_file(template_id)
        blob = template_image_from_path(path, ordinal, image_index)
        if not blob:
            return fail("模板参考图不存在或格式不受支持", 404)
        data, mime = blob
        return Response(data, mimetype=mime, headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/api/projects/<int:project_id>/commitments")
    def project_commitments(project_id):
        # The ledger is derived from the current accepted/candidate text.
        # Refresh only when content events happened after the cached check;
        # repeated Materials tab entries with unchanged content stay cheap.
        if request.args.get("refresh") == "1":
            run_checks_if_stale(project_id)
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
                cur.execute(
                    "SELECT c.*,o.code section_code,o.title section_title FROM bp_commitments c "
                    "JOIN bp_outline_items o ON o.id=c.section_id WHERE c.project_id=%s "
                    "ORDER BY o.order_index,c.id",
                    (project_id,),
                )
                rows = cur.fetchall()
        items = []
        for row in rows:
            evidence = []
            try:
                evidence = json.loads(row.get("evidence_json") or "[]")
            except Exception:
                pass
            items.append({
                "id": row["id"], "sectionId": row["section_id"],
                "sectionCode": row.get("section_code"), "sectionTitle": row.get("section_title"),
                "token": row["token"], "kind": row["kind"], "quote": row["quote"],
                "evidence": evidence, "status": row["status"],
            })
        return ok({
            "items": items,
            "total": len(items),
            "traced": sum(1 for i in items if i["status"] == "traced"),
            "untraced": sum(1 for i in items if i["status"] == "untraced"),
        })

    # ---------- M3：可重算检查、人工确认与指纹签认 ----------
    @app.get("/api/projects/<int:project_id>/checks")
    def project_checks(project_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        if request.args.get("refresh") in {"1", "true", "yes"}:
            run = run_checks(project_id)
        else:
            # Return the checked snapshot while inputs are unchanged; rebuild
            # only when content events happened after that snapshot.
            run = run_checks_if_stale(project_id)
        signoff = latest_current_signoff(project_id, run["contentHash"])
        return ok({"run": run, "currentSignoff": signoff})

    @app.post("/api/check-runs/<int:check_id>/issues/<issue_key>/acknowledge")
    def check_issue_acknowledge(check_id, issue_key):
        body = request.get_json(silent=True) or {}
        updated = acknowledge_issue(
            check_id, issue_key, str(body.get("actor") or ""), str(body.get("note") or "")
        )
        return ok({"run": updated})

    @app.post("/api/check-runs/<int:check_id>/acknowledge")
    def check_issues_acknowledge_bulk(check_id):
        body = request.get_json(silent=True) or {}
        keys = body.get("keys") if isinstance(body.get("keys"), list) else None
        updated = acknowledge_issues(
            check_id, keys, str(body.get("actor") or ""), str(body.get("note") or "")
        )
        return ok({"run": updated})

    @app.get("/api/projects/<int:project_id>/signoffs")
    def project_signoffs(project_id):
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        return ok({"items": list_signoffs(project_id)})

    @app.post("/api/projects/<int:project_id>/signoffs")
    def project_signoff_create(project_id):
        body = request.get_json(silent=True) or {}
        with transaction() as conn:
            with conn.cursor() as cur:
                _project_or_404(cur, project_id)
        return ok(create_signoff(project_id, body)), 201

    @app.post("/api/signoffs/<int:signoff_id>/revoke")
    def project_signoff_revoke(signoff_id):
        return ok(revoke_signoff(signoff_id))

    # ---------- DSH Host 内部桥：仅本机、随机令牌、无 DSH 登录态也可调用 ----------
    def internal_guard():
        return request.headers.get("X-Bid-Doc-Internal", "") == settings.internal_token

    @app.get("/internal/model-calls/next")
    def internal_next_model_call():
        if not internal_guard():
            return fail("forbidden", 403)
        call = claim_next_model_call()
        if not call:
            return "", 204
        return jsonify(_jsonable(call))

    @app.post("/internal/model-calls/<int:call_id>/complete")
    def internal_complete_model_call(call_id):
        if not internal_guard():
            return fail("forbidden", 403)
        body = request.get_json(silent=True) or {}
        completed = complete_model_call(
            call_id, str(body.get("text") or ""), str(body.get("finishReason") or "stop"), body.get("usage") or {},
            claim_token=body.get("claimToken") or "",
        )
        return ok({"completed": completed})

    @app.post("/internal/model-calls/<int:call_id>/fail")
    def internal_fail_model_call(call_id):
        if not internal_guard():
            return fail("forbidden", 403)
        body = request.get_json(silent=True) or {}
        failed = fail_model_call(
            call_id, str(body.get("error") or "模型网关调用失败"), claim_token=body.get("claimToken") or "",
        )
        return ok({"failed": failed})

    app.bid_doc_worker = worker
    if start_worker:
        worker.start()
    return app
