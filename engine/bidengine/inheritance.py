"""Section-level inheritance candidates from earlier same-topic bids (M7).

Only a candidate is ever created.  Human adoption through the ordinary candidate
endpoint is still required, and the inherited text is checked against the new
project's facts just like model output.  Images are counted but deliberately not
copied automatically: an old certificate can contain the old bidder/project.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import zipfile
from difflib import SequenceMatcher
from pathlib import Path

from .config import settings
from .db import event, transaction, utcnow
from .ingest import parse_file


def _norm(value) -> str:
    return re.sub(r"[\s\u3000，,。；;：:“”\"'‘’（）()《》【】\[\]<>/\\.\-—_]+", "", str(value or "")).lower()


def _strip_number(value: str) -> str:
    text = re.sub(r"^(?:第[一二三四五六七八九十百]+[章节篇]|[0-9]+(?:\.[0-9]+)*)[、.．\s]*", "", value.strip())
    return _norm(text)


def _image_count(path: Path) -> int:
    try:
        with zipfile.ZipFile(path) as zf:
            return len([n for n in zf.namelist() if n.startswith("word/media/") and not n.endswith("/")])
    except (OSError, zipfile.BadZipFile):
        return 0


def _sections_from_blocks(blocks: list[dict]) -> list[dict]:
    sections = []
    current = None
    for block in blocks:
        level = int(block.get("heading_level") or 0)
        text = str(block.get("content") or "").strip()
        if not text:
            continue
        if level and level <= 3:
            if current:
                current["body"] = "\n\n".join(current.pop("parts")).strip()
                current["chars"] = len(_norm(current["body"]))
                sections.append(current)
            title = str(block.get("heading_text") or text).strip()
            current = {"title": title, "norm": _strip_number(title), "level": level, "parts": []}
            continue
        if current is None:
            continue
        if level:
            # Keep sub-headings below the inherited section without competing
            # with the new project's own numbering hierarchy.
            if level > int(current["level"]):
                current["parts"].append("#### " + text)
        else:
            current["parts"].append(text)
    if current:
        current["body"] = "\n\n".join(current.pop("parts")).strip()
        current["chars"] = len(_norm(current["body"]))
        sections.append(current)
    return sections


def _match_score(leaf_title: str, previous_title: str) -> float:
    a, b = _strip_number(leaf_title), _strip_number(previous_title)
    if not a or not b or min(len(a), len(b)) < 4:
        return 0.0
    if a == b:
        return 1.0
    shorter, longer = sorted((a, b), key=len)
    if shorter in longer and len(shorter) / len(longer) >= 0.55:
        return 0.92
    return round(SequenceMatcher(None, a, b).ratio(), 4)


_PREVIOUS_MEMORY: dict[str, dict] = {}


def _previous_cache_key(asset: dict, path: Path) -> str:
    if asset.get("sha256"):
        return "inheritance-v1:sha256:" + str(asset["sha256"])
    stat = path.stat()
    return f"inheritance-v1:file:{path}:{stat.st_size}:{stat.st_mtime_ns}"


def _previous_cache_path(key: str) -> Path:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return settings.data_root / "cache" / "inheritance" / f"{digest}.json"


def _cached_previous(path: Path, key: str) -> dict | None:
    value = _PREVIOUS_MEMORY.get(key)
    if value is not None:
        return value
    cache_path = _previous_cache_path(key)
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        if payload.get("key") != key or not isinstance(payload.get("sections"), list):
            return None
        value = {"sections": payload["sections"], "images": int(payload.get("images") or 0),
                 "error": payload.get("error")}
        _PREVIOUS_MEMORY[key] = value
        return value
    except (OSError, ValueError, TypeError):
        return None


def _store_previous(path: Path, key: str, value: dict) -> None:
    _PREVIOUS_MEMORY[key] = value
    cache_path = _previous_cache_path(key)
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = cache_path.with_name(cache_path.name + f".{id(value)}.tmp")
        temporary.write_text(json.dumps({"key": key, **value}, ensure_ascii=False), encoding="utf-8")
        temporary.replace(cache_path)
    except OSError:
        # A read-only or concurrently unavailable cache must never block a check.
        pass


def _load_previous(asset: dict) -> dict:
    path = settings.data_root / str(asset.get("stored_rel") or "")
    if not path.is_file():
        return {"assetId": asset["id"], "title": asset["title"], "error": "原始文件缺失", "sections": [], "images": 0}
    try:
        key = _previous_cache_key(asset, path)
    except OSError:
        key = ""
    cached = _cached_previous(path, key) if key else None
    if cached is not None:
        return {"assetId": asset["id"], "title": asset["title"], **cached}
    # Parsing a 300k-character previous bid means building its whole OOXML
    # style graph. The result depends only on the asset bytes, so persist the
    # extracted sections and reuse them across tabs/restarts.
    try:
        blocks, _meta = parse_file(path)
        value = {"sections": _sections_from_blocks(blocks), "images": _image_count(path), "error": None}
        if key:
            _store_previous(path, key, value)
        return {"assetId": asset["id"], "title": asset["title"], **value}
    except Exception as exc:
        # Do not cache transient parse failures; a repair or retry may succeed.
        value = {"error": str(exc)[:200], "sections": [], "images": 0}
        return {"assetId": asset["id"], "title": asset["title"], **value}


def _compute(cur, project_id: int, policy: dict | None = None, asset_ids: list[int] | None = None) -> dict:
    policy = policy or {}
    threshold = float((policy.get("G23") or {}).get("minInheritanceRatio", 0.70))
    cur.execute(
        "SELECT id,title,kind,stored_rel,sha256,size_bytes,status FROM bp_enterprise_assets "
        "WHERE project_id IN (%s,0) AND kind='previous_bid' AND status='active' "
        "AND (valid_until IS NULL OR valid_until>=CURDATE()) ORDER BY id",
        (project_id,),
    )
    assets = [dict(r) for r in cur.fetchall()]
    if asset_ids:
        assets = [a for a in assets if int(a["id"]) in {int(x) for x in asset_ids}]
    leaf_filter = (
            "o.level BETWEEN 2 AND 5 AND NOT EXISTS "
        "(SELECT 1 FROM bp_outline_items child WHERE child.parent_id=o.id)"
    )
    cur.execute(
        "SELECT o.id,o.code,o.title,o.level,o.accepted_version FROM bp_outline_items o "
        "WHERE o.project_id=%s AND " + leaf_filter + " ORDER BY o.order_index,o.id",
        (project_id,),
    )
    leaves = [dict(r) for r in cur.fetchall()]
    cur.execute(
        "SELECT c.section_id FROM bp_outline_items o JOIN bp_candidates c "
        "ON c.section_id=o.id AND c.version=o.accepted_version "
        "WHERE o.project_id=%s AND " + leaf_filter
        + " AND o.accepted_content IS NOT NULL AND c.source='inherited'",
        (project_id,),
    )
    adopted_inherited = {int(r["section_id"]) for r in cur.fetchall()}
    previous = [_load_previous(a) for a in assets]
    matches = []
    for leaf in leaves:
        best = None
        for item in previous:
            for sec in item["sections"]:
                score = _match_score(leaf["title"], sec["title"])
                if score >= 0.78 and (best is None or score > best["similarity"]):
                    best = {"sectionId": int(leaf["id"]), "code": leaf.get("code"), "title": leaf["title"],
                            "assetId": item["assetId"], "assetTitle": item["title"],
                            "previousTitle": sec["title"], "similarity": round(score, 4),
                            "chars": sec["chars"], "body": sec["body"],
                            "imagesInPreviousFile": item["images"]}
        if best:
            matches.append(best)
    matched_ids = {m["sectionId"] for m in matches}
    total = len(leaves)
    ratio = round(len(matches) / total, 4) if total else 0.0
    adopted = len(set(matched_ids) & adopted_inherited)
    findings = []
    for leaf in leaves:
        if int(leaf["id"]) not in matched_ids and assets:
            findings.append({"rule": "G23", "kind": "unmatched", "location": leaf.get("code") or str(leaf["id"]),
                             "title": leaf["title"], "message": "往期同题成稿未检出新项目同名/近似节，不能自动继承"})
    for item in previous:
        if item["error"]:
            findings.append({"rule": "G23", "kind": "parse-error", "location": str(item["assetId"]),
                             "title": item["title"], "message": "往期成稿解析失败：" + item["error"]})
    return {"available": bool(assets), "previousAssets": len(assets), "imagesInPreviousFiles": sum(i["images"] for i in previous),
            "totalLeaves": total, "matchedLeaves": len(matches), "coverage": ratio,
            "threshold": threshold, "adoptedInherited": adopted,
            "matches": sorted(matches, key=lambda m: (m["sectionId"], m["assetId"])),
            "findings": findings,
            "note": "仅按标题相似度找候选；正文需本项目事实校核后人工采纳；旧稿图片只统计不自动复制。"}


def analyze_inheritance_cur(cur, project_id: int, policy: dict | None = None) -> dict:
    return _compute(cur, project_id, policy=policy)


def analyze_inheritance(project_id: int, policy: dict | None = None) -> dict:
    with transaction() as conn:
        with conn.cursor() as cur:
            result = _compute(cur, project_id, policy=policy)
    result.pop("matches", None)
    return result


def import_inherited_candidates(project_id: int, body: dict) -> dict:
    asset_ids = body.get("assetIds") or []
    if not isinstance(asset_ids, list):
        raise ValueError("assetIds 必须是数组")
    now = utcnow()
    created, skipped = [], []
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT stage FROM bp_projects WHERE id=%s", (project_id,))
            project = cur.fetchone()
            if not project:
                raise LookupError("项目不存在")
            if project["stage"] not in {"outline_confirmed", "writing", "review"}:
                raise ValueError("请先固定目录，再继承往期同题成稿")
            result = _compute(cur, project_id, asset_ids=asset_ids or None)
            if not result["available"]:
                raise ValueError("请先在“素材与证据”登记往期同题成稿（DOCX，素材类型选“往期同题成稿”）")
            for match in result["matches"]:
                cur.execute("SELECT * FROM bp_outline_items WHERE id=%s AND project_id=%s FOR UPDATE",
                            (match["sectionId"], project_id))
                leaf = cur.fetchone()
                if not leaf:
                    continue
                content = f"### {leaf['code']} {leaf['title']}\n\n{match['body']}".strip()
                cur.execute(
                    "SELECT id,version,content,source,status FROM bp_candidates "
                    "WHERE section_id=%s ORDER BY version DESC LIMIT 1",
                    (leaf["id"],),
                )
                latest = cur.fetchone()
                if latest and latest["source"] == "inherited" and latest["content"] == content:
                    skipped.append({"sectionId": match["sectionId"], "reason": "最近版本已是同一继承候选"})
                    continue
                cur.execute("SELECT COALESCE(MAX(version),0) v FROM bp_candidates WHERE section_id=%s", (leaf["id"],))
                version = int(cur.fetchone()["v"]) + 1
                validation = {
                    "warnings": [{"code": "inherited_previous_bid",
                                  "message": "继承自往期同题成稿；图片未自动复制，正文必须逐项核对本项目名称、数字、期限、来源和有效性"}],
                    "issues": [], "chars": len(content),
                    "inheritance": {"assetId": match["assetId"], "assetTitle": match["assetTitle"],
                                    "previousTitle": match["previousTitle"], "similarity": match["similarity"],
                                    "imagesInPreviousFile": match["imagesInPreviousFile"], "imagesCopied": 0},
                }
                cur.execute(
                    "INSERT INTO bp_candidates(project_id,section_id,version,content,source,status,job_id,"
                    "validation_json,created_at,updated_at) VALUES(%s,%s,%s,%s,'inherited','candidate',NULL,%s,%s,%s)",
                    (project_id, match["sectionId"], version, content,
                     json.dumps(validation, ensure_ascii=False), now, now),
                )
                created.append({"sectionId": match["sectionId"], "code": leaf["code"], "version": version,
                                "candidateId": int(cur.lastrowid)})
            if created:
                event(conn, project_id, "inherited_candidates_created",
                      f"已从往期同题成稿创建 {len(created)} 个继承候选；图片未自动复制，须人工采纳")
    return {"created": created, "skipped": skipped, "coverage": result["coverage"],
            "matchedLeaves": result["matchedLeaves"], "totalLeaves": result["totalLeaves"]}
