from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

from .baseline import invalidate_active_baseline
from .config import settings
from .db import event, transaction, utcnow
from .evidence_intake import parse_evidence_upload
from .ingest import ingest_file, mark_source_failed
from .materials import save_asset, save_template
from .media import import_media
from .outline import refresh_requirement_sections
from .util import safe_filename


FILE_JOB_KINDS = {
    "import_source", "import_asset", "import_template",
    "import_media", "parse_evidence",
}


class StoredUpload:
    """Minimal Werkzeug FileStorage-compatible wrapper backed by a durable path."""

    def __init__(self, path: Path, filename: str, mimetype: str = ""):
        self.path = path
        self.filename = filename
        self.mimetype = mimetype

    def save(self, destination):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if Path(destination) == self.path:
            return
        shutil.copyfile(self.path, destination)


def _public_job(job_id: int) -> dict:
    return {"id": job_id, "status": "queued", "background": True}


def enqueue_upload(project_id: int, kind: str, upload, payload: dict | None = None) -> dict:
    """Persist the upload and a queued job before returning; Worker runs it later."""
    if kind not in FILE_JOB_KINDS - {"import_source"}:
        raise ValueError("未知的文件导入任务类型")
    original_name = str(getattr(upload, "filename", "") or "").strip()[:500]
    if not original_name:
        raise ValueError("上传文件名为空")
    incoming = settings.data_root / "incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    stored = incoming / f"{uuid.uuid4().hex}_{safe_filename(original_name)}"
    upload.save(stored)
    data = dict(payload or {})
    data.update({
        "storedPath": stored.resolve().as_posix(),
        "originalName": original_name,
        "mimeType": str(getattr(upload, "mimetype", "") or ""),
    })
    now = utcnow()
    try:
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM bp_projects WHERE id=%s", (project_id,))
                if not cur.fetchone():
                    raise LookupError("项目不存在")
                cur.execute(
                    "INSERT INTO bp_jobs(project_id,kind,status,input_json,progress,attempts,created_at) "
                    "VALUES(%s,%s,'queued',%s,0,0,%s)",
                    (project_id, kind, json.dumps(data, ensure_ascii=False), now),
                )
                job_id = cur.lastrowid
                event(conn, project_id, "job_queued", f"文件后台处理任务 #{job_id} 已排队")
    except Exception:
        stored.unlink(missing_ok=True)
        raise
    result = _public_job(job_id)
    result["id"] = job_id
    return result


def enqueue_source(project_id: int, source_id: int, original_name: str) -> dict:
    """Queue an already persisted bp_sources row for parse; no upload copy needed."""
    now = utcnow()
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO bp_jobs(project_id,kind,status,input_json,progress,attempts,created_at) "
                "VALUES(%s,'import_source','queued',%s,0,0,%s)",
                (project_id, json.dumps({"sourceId": source_id, "originalName": original_name}, ensure_ascii=False), now),
            )
            job_id = cur.lastrowid
            event(conn, project_id, "job_queued", f"来源《{original_name}》已加入后台解析，任务 #{job_id}")
    return {"id": job_id, "status": "queued", "background": True}


def _import_source(project_id: int, payload: dict) -> dict:
    source_id = int(payload["sourceId"])
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_sources WHERE id=%s AND project_id=%s", (source_id, project_id))
            source = cur.fetchone()
    if not source:
        raise RuntimeError("后台解析的来源记录不存在")
    stored = (settings.data_root / source["stored_rel"]).resolve()
    if settings.data_root.resolve() not in stored.parents or not stored.is_file():
        raise RuntimeError("来源原件不存在或已被移动")
    original_name = source["original_name"]
    try:
        blocks, _meta = ingest_file(project_id, source_id, stored, source["kind"])
        refresh_requirement_sections(project_id)
        with transaction() as conn:
            with conn.cursor() as cur:
                invalidate_active_baseline(conn, project_id, f"新增来源 {original_name}")
                cur.execute("UPDATE bp_projects SET updated_at=%s WHERE id=%s", (utcnow(), project_id))
                event(conn, project_id, "source_parsed", f"{original_name} 已在后台解析为 {blocks} 个只读块")
            conn.commit()
        return {"sourceId": source_id, "blocks": blocks}
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        mark_source_failed(source_id, error)
        with transaction() as conn:
            event(conn, project_id, "source_failed", f"{original_name} 解析失败：{error}"[:500])
        raise RuntimeError(error) from exc


def process_file_job(job: dict) -> dict:
    """Execute one durable file job; the caller owns final job status and result persistence."""
    project_id = int(job["project_id"])
    payload = json.loads(job.get("input_json") or "{}")
    kind = job["kind"]
    if kind == "import_source":
        return _import_source(project_id, payload)
    stored = Path(payload["storedPath"]).resolve()
    incoming = (settings.data_root / "incoming").resolve()
    if incoming not in stored.parents or not stored.is_file():
        raise RuntimeError("后台待处理文件不存在；可能已被清理，请重新上传")
    upload = StoredUpload(stored, str(payload.get("originalName") or "上传文件"), str(payload.get("mimeType") or ""))
    try:
        if kind == "import_asset":
            return save_asset(
                project_id, upload, title=payload.get("title") or "",
                kind=payload.get("kind") or "other", summary=payload.get("summary") or "",
                valid_until=payload.get("validUntil") or "", shared=bool(payload.get("shared")),
            )
        if kind == "import_template":
            return save_template(project_id, upload, shared=bool(payload.get("shared")), role=payload.get("role") or "reference")
        if kind == "import_media":
            return import_media(
                0 if payload.get("shared") else project_id, upload, title=payload.get("title") or "",
                kind=payload.get("kind") or "auto", caption=payload.get("caption") or "",
                full_page=payload.get("fullPage"), dark_allowed=payload.get("darkAllowed"),
                group_by_chapter=payload.get("groupByChapter"),
            )
        if kind == "parse_evidence":
            return parse_evidence_upload(upload, payload.get("kind") or "personnel")
        raise RuntimeError(f"不支持的文件任务类型：{kind}")
    finally:
        stored.unlink(missing_ok=True)
