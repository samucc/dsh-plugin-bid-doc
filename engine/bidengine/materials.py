"""Project-scoped enterprise evidence and reference templates (M4).

Uploaded material is kept as original bytes plus extracted text.  It is never
treated as universally true: checks only find literal evidence there, and a
human must confirm authenticity, scope and validity before sign-off.
"""
from __future__ import annotations

import json
import uuid
from datetime import date
from pathlib import Path

from docx import Document

from .config import settings
from .db import event, iso, transaction, utcnow
from .ingest import parse_file
from .util import safe_filename, sha256_file


ASSET_KINDS = {
    "qualification": "资质/证照",
    "case": "项目案例",
    "personnel": "人员/团队",
    "performance": "业绩证明",
    "service_commitment": "服务保障",
    "previous_bid": "往期同题成稿",
    "other": "其他企业材料",
}


def get_asset_detail(asset_id: int) -> dict:
    """Return material metadata with its extracted text for an in-app preview."""
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_enterprise_assets WHERE id=%s", (asset_id,))
            row = cur.fetchone()
    if not row:
        raise LookupError("企业素材不存在")
    raw_text = str(row.get("text_content") or "")
    result = _asset_json(row)
    result["textContent"] = raw_text
    return result


def _asset_json(row: dict) -> dict:
    result = dict(row)
    owner = result.pop("project_id")
    result["projectId"] = owner if owner else None
    result["isGlobal"] = not bool(owner)
    result["scope"] = "global" if not owner else "project"
    result["originalName"] = result.pop("original_name")
    result["textChars"] = len(result.pop("text_content", "") or "")
    result["sizeBytes"] = int(result.pop("size_bytes", 0) or 0)
    valid_until = result.pop("valid_until", None)
    result["validUntil"] = valid_until.isoformat() if valid_until else None
    result["createdAt"] = iso(result.get("created_at"))
    result["updatedAt"] = iso(result.get("updated_at"))
    result.pop("stored_rel", None)
    result["isExpired"] = bool(valid_until and valid_until < date.today())
    result["effectiveStatus"] = "expired" if result.get("status") == "active" and result["isExpired"] else result.get("status")
    return result


def _parse_date(value) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("有效期格式应为 YYYY-MM-DD") from exc


def list_assets(project_id: int) -> list[dict]:
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM bp_enterprise_assets WHERE project_id IN (%s,0) "
                "ORDER BY project_id=0 DESC, id DESC",
                (project_id,),
            )
            return [_asset_json(r) for r in cur.fetchall()]


def save_asset(project_id: int, upload, *, title: str, kind: str, summary: str, valid_until, shared: bool = False):
    kind = str(kind or "other").strip()
    if kind not in ASSET_KINDS:
        raise ValueError("未知的企业素材类型")
    title = str(title or Path(upload.filename or "企业素材").stem).strip()[:240]
    if not title:
        raise ValueError("请填写企业素材标题")
    summary = str(summary or "").strip()[:2000]
    expiry = _parse_date(valid_until)
    original_name = str(upload.filename or "")[:500]
    if not original_name:
        raise ValueError("请选择要上传的企业素材文件")
    safe_name = safe_filename(original_name)
    suffix = Path(safe_name).suffix.lower()
    if suffix not in {
    ".docx", ".doc", ".pdf", ".xlsx", ".xlsm", ".xls", ".txt", ".md", ".markdown", ".csv",
        ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp",
    }:
        raise ValueError("企业素材支持文字文档、便携文档、表格、文本和常见图片（扫描件在本机识别）")
    owner_id = 0 if shared else project_id
    if shared:
        public_id = "shared-library"
    else:
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id,public_id FROM bp_projects WHERE id=%s", (project_id,))
                project = cur.fetchone()
                if not project:
                    raise LookupError("项目不存在")
                public_id = project["public_id"]
    rel_dir = Path("library") / "assets" if shared else Path("projects") / public_id / "assets"
    out_dir = settings.data_root / rel_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}_{safe_name}"
    path = out_dir / stored_name
    upload.save(path)
    digest = sha256_file(path)
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM bp_enterprise_assets WHERE project_id=%s AND sha256=%s",
                (owner_id, digest),
            )
            existing = cur.fetchone()
            if existing:
                path.unlink(missing_ok=True)
                return {"duplicate": True, "asset": _asset_json(existing)}
    try:
        blocks, meta = parse_file(path)
        text_content = "\n\n".join(str(b.get("content") or "").strip() for b in blocks if str(b.get("content") or "").strip())
        if not text_content:
            raise ValueError("文件中没有可提取的文字；扫描件或空白文件不能作为企业证据")
        if len(text_content) > 2_000_000:
            raise ValueError("企业素材文字超过 200 万字符，请拆分后上传")
        now = utcnow()
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO bp_enterprise_assets(project_id,title,kind,original_name,stored_rel,sha256,"
                    "size_bytes,text_content,summary,valid_until,status,created_at,updated_at) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s,%s)",
                    (owner_id, title, kind, original_name, (rel_dir / stored_name).as_posix(),
                     digest, path.stat().st_size, text_content, summary or None, expiry, now, now),
                )
                asset_id = cur.lastrowid
                scope_label = "【全局】" if shared else ""
                event(conn, project_id, "asset_added", f"已登记{scope_label}企业素材《{title}》（{ASSET_KINDS[kind]}）")
                cur.execute("SELECT * FROM bp_enterprise_assets WHERE id=%s", (asset_id,))
                asset = _asset_json(cur.fetchone())
        asset["duplicate"] = False
        asset["parser"] = meta.get("parser")
        return asset
    except Exception:
        path.unlink(missing_ok=True)
        raise


def update_asset(asset_id: int, body: dict) -> dict:
    fields, params = [], []
    if "title" in body:
        title = str(body["title"] or "").strip()[:240]
        if not title:
            raise ValueError("素材标题不能为空")
        fields.append("title=%s"); params.append(title)
    if "summary" in body:
        fields.append("summary=%s"); params.append(str(body["summary"] or "").strip()[:2000] or None)
    if "kind" in body:
        kind = str(body["kind"] or "").strip()
        if kind not in ASSET_KINDS:
            raise ValueError("未知的企业素材类型")
        fields.append("kind=%s"); params.append(kind)
    if "validUntil" in body:
        fields.append("valid_until=%s"); params.append(_parse_date(body["validUntil"]))
    if "status" in body:
        if body["status"] not in {"active", "disabled"}:
            raise ValueError("企业素材状态只支持启用或停用")
        fields.append("status=%s"); params.append(body["status"])
    if not fields:
        raise ValueError("没有可保存的字段")
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_enterprise_assets WHERE id=%s", (asset_id,))
            asset = cur.fetchone()
            if not asset:
                raise LookupError("企业素材不存在")
            if "scope" in body:
                scope = str(body.get("scope") or "").strip().lower()
                if scope not in {"project", "global"}:
                    raise ValueError("素材范围只支持 project 或 global")
                if scope == "global" and asset["project_id"]:
                    cur.execute(
                        "SELECT id FROM bp_enterprise_assets WHERE project_id=0 AND sha256=%s AND id<>%s",
                        (asset["sha256"], asset_id),
                    )
                    if cur.fetchone():
                        raise ValueError("素材库已存在相同的全局共享素材，无需重复提升")
                    fields.append("project_id=0")
                elif scope == "project" and not asset["project_id"]:
                    raise ValueError("全局共享素材已被多个项目使用，不能退回单个项目")
            params.extend([utcnow(), asset_id])
            cur.execute(f"UPDATE bp_enterprise_assets SET {','.join(fields)},updated_at=%s WHERE id=%s", params)
            if asset["project_id"]:
                label = "已设为全局共享" if "scope" in body and not asset["project_id"] and str(body.get("scope") or "").lower() == "global" else "已更新"
                event(conn, asset["project_id"], "asset_updated", f"企业素材《{asset['title']}》{label}")
            cur.execute("SELECT * FROM bp_enterprise_assets WHERE id=%s", (asset_id,))
            return _asset_json(cur.fetchone())


def _template_json(row: dict) -> dict:
    result = dict(row)
    owner = result.pop("project_id")
    result["projectId"] = owner or None
    result["isGlobal"] = not bool(owner)
    result["scope"] = "global" if not owner else "project"
    result["originalName"] = result.pop("original_name")
    result["sizeBytes"] = int(result.pop("size_bytes", 0) or 0)
    result["createdAt"] = iso(result.pop("created_at"))
    result["pageWidthCm"] = float(result["page_width_cm"]) if result.get("page_width_cm") is not None else None
    result["pageHeightCm"] = float(result["page_height_cm"]) if result.get("page_height_cm") is not None else None
    result.pop("page_width_cm", None); result.pop("page_height_cm", None)
    result.pop("stored_rel", None)
    try:
        result["structure"] = json.loads(result.pop("structure_json") or "{}")
    except Exception:
        result["structure"] = {}
    return result


def _normalise_scope_ids(ids) -> list[int]:
    if not isinstance(ids, list) or not ids:
        raise ValueError("请至少选择一条记录")
    if len(ids) > 500:
        raise ValueError("单次最多操作 500 条记录，请缩小选择范围")
    out: list[int] = []
    for value in ids:
        try:
            item = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("所选记录中存在无效标识") from exc
        if item <= 0:
            raise ValueError("所选记录中存在无效标识")
        if item not in out:
            out.append(item)
    return out


def bulk_set_material_scope(kind: str, ids, scope: str) -> dict:
    """Atomically promote assets/templates to global sharing.

    Existing global rows are unchanged.  Duplicate hashes or demotion are
    refused, so the shared library and every project's outline links stay
    consistent.
    """
    if kind not in {"asset", "template"}:
        raise ValueError("范围设置仅支持素材或模板")
    if str(scope or "").strip().lower() != "global":
        raise ValueError("批量范围仅支持设为全局共享")
    wanted = _normalise_scope_ids(ids)
    table = "bp_enterprise_assets" if kind == "asset" else "bp_templates"
    label = "素材" if kind == "asset" else "模板"
    with transaction() as conn:
        with conn.cursor() as cur:
            marks = ",".join(["%s"] * len(wanted))
            cur.execute(f"SELECT * FROM {table} WHERE id IN ({marks}) FOR UPDATE", tuple(wanted))
            rows = [dict(r) for r in cur.fetchall()]
            if len(rows) != len(wanted):
                raise LookupError(f"所选{label}中有记录不存在，请刷新后重试")
            chosen_ids = {int(r["id"]) for r in rows}
            cur.execute(f"SELECT id,sha256,original_name FROM {table} WHERE project_id=0")
            globals_ = [dict(r) for r in cur.fetchall()]
            taken = {str(r["sha256"]) for r in globals_ if int(r["id"]) not in chosen_ids}
            for row in rows:
                if not int(row.get("project_id") or 0):
                    continue
                digest = str(row.get("sha256") or "")
                if digest in taken:
                    raise ValueError(f"{label}库已存在相同的全局共享{label}，无需重复提升或请先处理重复文件")
                taken.add(digest)
            movable = [int(r["id"]) for r in rows if int(r.get("project_id") or 0)]
            owners = sorted({int(r["project_id"]) for r in rows if int(r.get("project_id") or 0)})
            if movable:
                cur.execute(
                    f"UPDATE {table} SET project_id=0 WHERE id IN ({','.join(['%s'] * len(movable))})",
                    tuple(movable),
                )
                for owner in owners:
                    event(conn, owner, "materials_bulk_shared", f"已将 {len(movable)} 份{label}设为全局共享")
            cur.execute(f"SELECT * FROM {table} WHERE id IN ({marks}) ORDER BY id", tuple(wanted))
            updated = cur.fetchall()
    return {"updated": len(movable), "unchanged": len(rows) - len(movable),
            "items": [_asset_json(r) if kind == "asset" else _template_json(r) for r in updated]}


def list_templates(project_id: int) -> list[dict]:
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM bp_templates WHERE project_id IN (%s,0) "
                "ORDER BY project_id=0 DESC, id DESC",
                (project_id,),
            )
            return [_template_json(r) for r in cur.fetchall()]


def save_template(project_id: int, upload, *, shared: bool = False, role: str = "reference"):
    original_name = str(upload.filename or "")[:500]
    if not original_name.lower().endswith(".docx"):
        raise ValueError("模板文件目前只支持 .docx（排版模板或参考模板）")
    role = str(role or "reference").strip().lower()
    if role not in {"reference", "format"}:
        raise ValueError("模板用途仅支持 reference（参考内容）或 format（完整技术文件格式）")
    owner_id = 0 if shared else project_id
    public_id = "shared-library"
    if not shared:
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id,public_id FROM bp_projects WHERE id=%s", (project_id,))
                project = cur.fetchone()
                if not project:
                    raise LookupError("项目不存在")
                public_id = project["public_id"]
    safe_name = safe_filename(original_name)
    rel_dir = (Path("library") / "templates") if shared else (Path("projects") / public_id / "templates")
    out_dir = settings.data_root / rel_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}_{safe_name}"
    path = out_dir / stored_name
    upload.save(path)
    digest = sha256_file(path)
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_templates WHERE project_id=%s AND sha256=%s", (owner_id, digest))
            existing = cur.fetchone()
            if existing:
                path.unlink(missing_ok=True)
                if role == "format" and existing.get("role") != "format":
                    cur.execute("UPDATE bp_templates SET role='format' WHERE id=%s", (existing["id"],))
                    cur.execute("SELECT * FROM bp_templates WHERE id=%s", (existing["id"],))
                    existing = cur.fetchone()
                result = _template_json(existing)
                result["duplicate"] = True
                return result
    try:
        doc = Document(str(path))
        blocks, _meta = parse_file(path)
        headings = [
            {"level": int(b["heading_level"]), "text": str(b.get("heading_text") or b["content"])[:200]}
            for b in blocks if b.get("heading_level")
        ][:120]
        sec = doc.sections[0]
        structure = {
            "blockCount": len(blocks),
            "paragraphCount": len(doc.paragraphs),
            "tableCount": len(doc.tables),
            "headings": headings,
            "styles": sorted({str(p.style.name) for p in doc.paragraphs if p.style is not None})[:80],
            "header": " ".join(p.text.strip() for p in sec.header.paragraphs if p.text.strip())[:500],
            "footer": " ".join(p.text.strip() for p in sec.footer.paragraphs if p.text.strip())[:500],
            "hasPageField": "PAGE" in sec.footer._element.xml,
            "pageWidthCm": round(sec.page_width.cm, 2) if sec.page_width else None,
            "pageHeightCm": round(sec.page_height.cm, 2) if sec.page_height else None,
            "marginsCm": {
                k: round(float(getattr(sec, k).cm), 2)
                for k in ("top_margin", "bottom_margin", "left_margin", "right_margin")
            },
            "usage": "reference-format-base",
            "role": role,
        }
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO bp_templates(project_id,original_name,stored_rel,sha256,size_bytes,"
                    "structure_json,page_width_cm,page_height_cm,status,role,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'active',%s,%s)",
                    (owner_id, original_name, (rel_dir / stored_name).as_posix(), digest,
                     path.stat().st_size, json.dumps(structure, ensure_ascii=False),
                     structure["pageWidthCm"], structure["pageHeightCm"], role, utcnow()),
                )
                template_id = cur.lastrowid
                scope_label = "【全局】" if shared else ""
                label = "技术文件格式模板" if role == "format" else "参考模板"
                event(conn, project_id, "template_added", f"已登记{scope_label}{label} {original_name}")
                cur.execute("SELECT * FROM bp_templates WHERE id=%s", (template_id,))
                result = _template_json(cur.fetchone())
        result["duplicate"] = False
        return result
    except Exception:
        path.unlink(missing_ok=True)
        raise


def set_template_status(template_id: int, status: str) -> dict:
    if status not in {"active", "disabled"}:
        raise ValueError("模板状态只支持启用或停用")
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_templates WHERE id=%s", (template_id,))
            row = cur.fetchone()
            if not row:
                raise LookupError("参考模板不存在")
            cur.execute("UPDATE bp_templates SET status=%s WHERE id=%s", (status, template_id))
            if row["project_id"]:
                event(conn, row["project_id"], "template_updated", f"参考模板 {row['original_name']} 状态已更新")
            cur.execute("SELECT * FROM bp_templates WHERE id=%s", (template_id,))
            return _template_json(cur.fetchone())


def set_template_scope(template_id: int, scope: str) -> dict:
    """Promote an active project reference template into the shared library.

    Demotion is intentionally refused: global templates may already be used by
    other projects.  Disable or delete the shared record instead.
    """
    scope = str(scope or "").strip().lower()
    if scope not in {"project", "global"}:
        raise ValueError("模板范围只支持 project 或 global")
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_templates WHERE id=%s FOR UPDATE", (template_id,))
            row = cur.fetchone()
            if not row:
                raise LookupError("参考模板不存在")
            if scope == "global" and row["project_id"]:
                cur.execute(
                    "SELECT id FROM bp_templates WHERE project_id=0 AND sha256=%s AND id<>%s",
                    (row["sha256"], template_id),
                )
                if cur.fetchone():
                    raise ValueError("模板库已存在相同的全局共享模板，无需重复提升")
                cur.execute("UPDATE bp_templates SET project_id=0 WHERE id=%s", (template_id,))
                event(conn, row["project_id"], "template_updated", f"参考模板《{row['original_name']}》已设为全局共享")
            elif scope == "project" and not row["project_id"]:
                raise ValueError("全局共享模板已被多个项目使用，不能退回单个项目")
            cur.execute("SELECT * FROM bp_templates WHERE id=%s", (template_id,))
            return _template_json(cur.fetchone())


def delete_template(template_id: int) -> dict:
    """Delete a reference template record and its stored original file."""
    from .outline_links import remove_links_for_resource
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_templates WHERE id=%s", (template_id,))
            row = cur.fetchone()
            if not row:
                raise LookupError("参考模板不存在")
            remove_links_for_resource(conn, "template", template_id)
            cur.execute("DELETE FROM bp_templates WHERE id=%s", (template_id,))
            if row["project_id"]:
                event(conn, row["project_id"], "template_deleted", f"已删除参考模板 {row['original_name']}")
    stored = (settings.data_root / row["stored_rel"]).resolve()
    if settings.data_root.resolve() in stored.parents:
        stored.unlink(missing_ok=True)
    return {"deleted": True, "id": template_id, "originalName": row["original_name"]}


def delete_asset(asset_id: int) -> dict:
    """Remove an enterprise-material record and its private original file.

    A project asset belongs only to the owning project; a shared asset may be
    referenced by every project, so the caller must have confirmed that fact.
    Derived accepted text is never silently rewritten by this operation.
    """
    from .outline_links import remove_links_for_resource
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_enterprise_assets WHERE id=%s", (asset_id,))
            row = cur.fetchone()
            if not row:
                raise LookupError("企业素材不存在")
            remove_links_for_resource(conn, "asset", asset_id)
            cur.execute("DELETE FROM bp_enterprise_assets WHERE id=%s", (asset_id,))
            owner = row.get("project_id")
            if owner:
                event(conn, owner, "asset_deleted", f"已删除企业素材 {row['title']}")
    rel = row.get("stored_rel")
    if rel:
        stored = (settings.data_root / rel).resolve()
        if settings.data_root.resolve() in stored.parents:
            stored.unlink(missing_ok=True)
    return {"deleted": True, "id": asset_id, "title": row["title"], "isGlobal": not bool(owner)}


def get_asset_file(asset_id: int):
    """Return the untouched uploaded asset file and its display metadata."""
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_enterprise_assets WHERE id=%s", (asset_id,))
            row = cur.fetchone()
    if not row:
        raise LookupError("企业素材不存在")
    path = (settings.data_root / row["stored_rel"]).resolve()
    root = settings.data_root.resolve()
    if root not in path.parents or not path.is_file():
        raise LookupError("企业素材原件不存在")
    return path, row


def get_template_file(template_id: int):
    """Return the original reference template and its display metadata."""
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_templates WHERE id=%s", (template_id,))
            row = cur.fetchone()
    if not row:
        raise LookupError("参考模板不存在")
    path = (settings.data_root / row["stored_rel"]).resolve()
    root = settings.data_root.resolve()
    if root not in path.parents or not path.is_file():
        raise LookupError("参考模板原件不存在")
    return path, row
