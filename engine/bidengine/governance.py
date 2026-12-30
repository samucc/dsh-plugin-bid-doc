"""Project-scoped review policy and deterministic document-governance checks.

The v22 gates include both automatic checks and semantic/judicial decisions.
This module implements only the deterministic side.  A policy threshold is
never copied from a demo project: the bid team records it with a source note,
then the reviewer applies it and records every finding.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from .db import event, transaction, utcnow


POLICY_RULES = (
    "G5", "G6", "G14", "G17", "G19", "G20", "G23", "G24", "G26",
    "G29", "G31", "G32", "G33", "G34",
)
MAX_POLICY_BYTES = 200_000


def _norm(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return re.sub(r"[\s\W_]+", "", text, flags=re.UNICODE)


def _positive_int(value: Any, name: str, *, allow_zero: bool = True) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
        raise ValueError(f"{name} 必须是整数")
    number = int(value)
    if number < 0 or (not allow_zero and number == 0) or number > 10_000_000:
        raise ValueError(f"{name} 超出允许范围")
    return number


def _text(value: Any, name: str, limit: int = 300) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} 必须是非空字符串")
    text = value.strip()
    if len(text) > limit:
        raise ValueError(f"{name} 超过 {limit} 字")
    return text


def _dict(value: Any, name: str, allowed: set[str]) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{name} 必须是对象")
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise ValueError(f"{name} 含未知字段：{', '.join(unknown)}")
    return value


def _list(value: Any, name: str, limit: int = 200) -> list:
    if not isinstance(value, list):
        raise ValueError(f"{name} 必须是数组")
    if len(value) > limit:
        raise ValueError(f"{name} 最多 {limit} 项")
    return value


def _ratio(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} 必须是 0–1 的数字")
    number = float(value)
    if number < 0 or number > 1:
        raise ValueError(f"{name} 必须在 0–1 之间")
    return round(number, 4)


def _named_items(value: Any, name: str, *, allow_aliases: bool = True) -> list[dict]:
    """Normalize a list of strings / named objects without losing source notes."""
    result: list[dict] = []
    for index, raw in enumerate(_list(value, name), 1):
        if isinstance(raw, str):
            item = {"name": _text(raw, f"{name}[{index}]")}
        else:
            item = dict(_dict(raw, f"{name}[{index}]", {"name", "aliases", "source", "note", "core", "scope"}))
            item["name"] = _text(item.get("name"), f"{name}[{index}].name")
            if "aliases" in item:
                if not allow_aliases:
                    raise ValueError(f"{name}[{index}] 不允许 aliases")
                item["aliases"] = [
                    _text(alias, f"{name}[{index}].aliases") for alias in
                    _list(item["aliases"], f"{name}[{index}].aliases", 20)
                ]
            for field in ("source", "note"):
                if field in item:
                    item[field] = _text(item[field], f"{name}[{index}].{field}", 500)
            if "core" in item and not isinstance(item["core"], bool):
                raise ValueError(f"{name}[{index}].core 必须是布尔值")
        result.append(item)
    return result


def normalize_policy(raw: Any) -> dict:
    """Validate and canonicalize user policy. Unknown fields are rejected."""
    value = _dict(raw or {}, "policy", set(POLICY_RULES) | {"version"})
    if "version" in value and value["version"] != 1:
        raise ValueError("policy.version 只支持 1")
    result: dict = {"version": 1}
    if "G5" in value:
        g = _dict(value["G5"], "G5", {"required", "forbidden"})
        result["G5"] = {}
        for field in ("required", "forbidden"):
            if field in g:
                items = _named_items(g[field], f"G5.{field}", allow_aliases=False)
                for item, raw_item in zip(items, g[field]):
                    scope = raw_item.get("scope", "all") if isinstance(raw_item, dict) else "all"
                    if scope not in {"all", "technical", "title"}:
                        raise ValueError("G5 词条 scope 只支持 all / technical / title")
                    item["scope"] = scope
                result["G5"][field] = items
    if "G6" in value:
        g = _dict(value["G6"], "G6", {"maxPairSimilarity"})
        out = {}
        if "maxPairSimilarity" in g:
            threshold = _ratio(g["maxPairSimilarity"], "G6.maxPairSimilarity")
            if threshold <= 0:
                raise ValueError("G6.maxPairSimilarity 必须大于 0")
            out["maxPairSimilarity"] = threshold
        result["G6"] = out
    if "G14" in value:
        g = _dict(value["G14"], "G14", {"headings"})
        result["G14"] = {"headings": _named_items(g.get("headings", []), "G14.headings")}
    if "G24" in value:
        g = _dict(value["G24"], "G24", {"headings"})
        result["G24"] = {"headings": _named_items(g.get("headings", []), "G24.headings")}
    if "G17" in value:
        g = _dict(value["G17"], "G17", {"elements", "minMatchRatio"})
        result["G17"] = {
            "elements": _named_items(g.get("elements", []), "G17.elements"),
            "minMatchRatio": _ratio(g.get("minMatchRatio", 1.0), "G17.minMatchRatio"),
        }
    if "G19" in value:
        g = _dict(value["G19"], "G19", {"enforce", "minChars", "maxChars", "minCues"})
        result["G19"] = {}
        if "enforce" in g:
            if not isinstance(g["enforce"], bool):
                raise ValueError("G19.enforce 必须是布尔值")
            result["G19"]["enforce"] = g["enforce"]
        for field in ("minChars", "maxChars", "minCues"):
            if field in g:
                result["G19"][field] = _positive_int(g[field], f"G19.{field}")
    for rid, fields in (("G20", ("minChars", "minTables", "coreMinChars", "coreMinTables")),
                        ("G26", ("minChars", "minTables", "coreMinChars"))):
        if rid in value:
            g = _dict(value[rid], rid, set(fields))
            result[rid] = {field: _positive_int(g[field], f"{rid}.{field}") for field in fields if field in g}
    if "G23" in value:
        g = _dict(value["G23"], "G23", {"minInheritanceRatio"})
        out = {}
        if "minInheritanceRatio" in g:
            threshold = _ratio(g["minInheritanceRatio"], "G23.minInheritanceRatio")
            if threshold <= 0:
                raise ValueError("G23.minInheritanceRatio 必须大于 0")
            out["minInheritanceRatio"] = threshold
        result["G23"] = out
    if "G29" in value:
        g = _dict(value["G29"], "G29", {"expectedContracts", "allowOverrunPct"})
        out = {}
        if "expectedContracts" in g:
            out["expectedContracts"] = _positive_int(g["expectedContracts"], "G29.expectedContracts")
        if "allowOverrunPct" in g:
            # Stored as a ratio: 0.05 allows invoices to exceed the contract by 5%.
            out["allowOverrunPct"] = _ratio(g["allowOverrunPct"], "G29.allowOverrunPct")
        result["G29"] = out
    if "G31" in value:
        g = _dict(value["G31"], "G31", {"minIpSections", "minProductSections"})
        result["G31"] = {
            field: _positive_int(g[field], f"G31.{field}")
            for field in ("minIpSections", "minProductSections") if field in g
        }
    if "G32" in value:
        g = _dict(value["G32"], "G32", {"targets", "maxChars"})
        out = {}
        if "maxChars" in g:
            out["maxChars"] = _positive_int(g["maxChars"], "G32.maxChars", allow_zero=False)
        targets = []
        for index, raw in enumerate(_list(g.get("targets", []), "G32.targets", 100), 1):
            item = dict(_dict(raw, f"G32.targets[{index}]", {"code", "titleContains", "maxChars"}))
            if "code" in item:
                item["code"] = _text(item["code"], f"G32.targets[{index}].code", 40)
            if "titleContains" in item:
                item["titleContains"] = _text(item["titleContains"], f"G32.targets[{index}].titleContains", 120)
            if "maxChars" in item:
                item["maxChars"] = _positive_int(item["maxChars"], f"G32.targets[{index}].maxChars", allow_zero=False)
            if not item.get("code") and not item.get("titleContains"):
                raise ValueError("G32.targets 每项至少需要 code 或 titleContains")
            targets.append(item)
        if targets:
            out["targets"] = targets
        if not out:
            raise ValueError("G32 至少配置 maxChars 或 targets")
        result["G32"] = out
    if "G33" in value:
        g = _dict(value["G33"], "G33", {"maxChars"})
        result["G33"] = {"maxChars": _positive_int(g.get("maxChars"), "G33.maxChars", allow_zero=False)}
    if "G34" in value:
        g = _dict(value["G34"], "G34", {"allowedTitles", "allowedOrigins", "maxLeafSections"})
        out = {}
        if "allowedTitles" in g:
            out["allowedTitles"] = _named_items(g["allowedTitles"], "G34.allowedTitles")
        if "allowedOrigins" in g:
            origins = _list(g["allowedOrigins"], "G34.allowedOrigins", 30)
            out["allowedOrigins"] = [_text(x, "G34.allowedOrigins[]", 60) for x in origins]
        if "maxLeafSections" in g:
            out["maxLeafSections"] = _positive_int(g["maxLeafSections"], "G34.maxLeafSections", allow_zero=False)
        result["G34"] = out
    return result


def get_policy(project_id: int, *, cur=None) -> dict:
    def read(cursor):
        cursor.execute(
            "SELECT project_id,policy_json,source_note,updated_by,updated_at "
            "FROM bp_review_policies WHERE project_id=%s", (project_id,),
        )
        row = cursor.fetchone()
        if not row:
            return {"projectId": project_id, "policy": {}, "sourceNote": "", "updatedBy": "", "updatedAt": None, "configured": False}
        return {
            "projectId": project_id,
            "policy": json.loads(row["policy_json"] or "{}"),
            "sourceNote": row["source_note"] or "",
            "updatedBy": row["updated_by"] or "",
            "updatedAt": row["updated_at"],
            "configured": True,
        }
    if cur is not None:
        return read(cur)
    with transaction() as conn:
        with conn.cursor() as cursor:
            return read(cursor)


def save_policy(project_id: int, body: dict) -> dict:
    body = body or {}
    policy = normalize_policy(body.get("policy") or {})
    source_note = _text(body.get("sourceNote"), "sourceNote", 800) if body.get("sourceNote") else ""
    updated_by = _text(body.get("updatedBy") or "项目复核人", "updatedBy", 120)
    if len(policy) > 1 and not source_note:
        raise ValueError("配置了规则阈值/词表时，必须填写 sourceNote，记明采购文件/评分表/企业制度出处")
    rendered = json.dumps(policy, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if len(rendered.encode("utf-8")) > MAX_POLICY_BYTES:
        raise ValueError("规则策略超过大小上限")
    now = utcnow()
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM bp_projects WHERE id=%s", (project_id,))
            if not cur.fetchone():
                raise LookupError("项目不存在")
            cur.execute(
                "INSERT INTO bp_review_policies(project_id,policy_json,source_note,updated_by,updated_at) "
                "VALUES(%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE policy_json=VALUES(policy_json),"
                "source_note=VALUES(source_note),updated_by=VALUES(updated_by),updated_at=VALUES(updated_at)",
                (project_id, rendered, source_note, updated_by, now),
            )
            event(conn, project_id, "review_policy_updated", f"已更新项目评审规则策略（{updated_by}）")
            cur.execute("SELECT * FROM bp_review_policies WHERE project_id=%s", (project_id,))
            row = cur.fetchone()
            return {
                "projectId": project_id, "policy": json.loads(row["policy_json"]),
                "sourceNote": row["source_note"], "updatedBy": row["updated_by"],
                "updatedAt": row["updated_at"], "configured": True,
            }


def document_metrics(content: str) -> dict:
    """Counts only what is visibly in the adopted Markdown; no semantic claims."""
    text = str(content or "")
    headings = []
    for hashes, title in re.findall(r"^(#{1,6})\s+(.+?)\s*$", text, flags=re.M):
        headings.append({"level": len(hashes), "title": title.strip()})
    body = re.sub(r"^#{1,6}\s+.*$", "", text, flags=re.M)
    chars = len(re.sub(r"\s+", "", re.sub(r"[*_`>]", "", body)))
    table_blocks = 0
    in_table = False
    table_lines = 0
    for line in text.splitlines():
        row = line.strip()
        is_row = row.startswith("|") and row.count("|") >= 2
        if is_row:
            table_lines += 1
        if is_row and not in_table:
            table_blocks += 1
        elif not is_row and in_table and row:
            # A non-blank non-row ends the table. Blank lines do not split a pipe block.
            in_table = False
        in_table = is_row or (in_table and not row)
    return {
        "chars": chars, "tableBlocks": table_blocks, "tableLines": table_lines,
        "imageRefs": len(re.findall(r"!\[[^\]]*\]\([^)]+\)", text)),
        "headings": headings, "maxHeadingLevel": max((h["level"] for h in headings), default=0),
    }


def accent_check(content: str) -> dict:
    """Return transparent lexical cues for the four G19 response dimensions."""
    text = str(content or "")
    cues = {
        "owner": r"项目负责人|项目经理|技术负责人|服务工程师|工程师|专员|责任人|岗位|服务团队|项目组|由.{0,12}(?:负责|担任)",
        "output": r"提交|形成|出具|编制|输出|产出|报告|记录|台账|清单|方案|成果|文档|交付物|证书|验收单",
        "timing": r"每(?:日|天|周|月|季|年)|日常|及时|立即|\d+\s*(?:分钟|小时|个?工作日|日|天)内|之前|前完成|频次|定期|按(?:月|周|季)",
        "consequence": r"否则|确保|保障|避免|防止|减少|降低|影响|后果|闭环|复核|验收|追溯|考核|责任|问责|整改|处罚|退回",
    }
    present = [key for key, pattern in cues.items() if re.search(pattern, text)]
    return {
        "present": present, "missing": [k for k in cues if k not in present],
        "cueCount": len(present), "chars": document_metrics(text)["chars"],
    }


def lexicon_findings(accepted: list[dict], config: dict | None) -> dict:
    config = config or {}
    required = config.get("required") or []
    forbidden = config.get("forbidden") or []
    findings: list[dict] = []
    bodies = []
    technical = []
    titles = []
    for leaf in accepted:
        content = str(leaf.get("accepted_content") or "")
        bodies.append(content)
        titles.append(str(leaf.get("title") or ""))
        if leaf.get("requirement_id"):
            technical.append(content)
        for item in forbidden:
            phrase = item["name"]
            if phrase and _norm(phrase) in _norm(str(leaf.get("title") or "") + "\n" + content):
                findings.append({"rule": "G5", "kind": "forbidden", "location": leaf.get("code") or f"section:{leaf.get('id')}",
                                 "text": phrase, "message": "出现项目禁用词/需人工确认的词条"})
    scopes = {"all": "\n".join(bodies), "technical": "\n".join(technical), "title": "\n".join(titles)}
    for item in required:
        phrase = item["name"]
        scope = item.get("scope") or "all"
        if phrase and _norm(phrase) not in _norm(scopes.get(scope, "")):
            findings.append({"rule": "G5", "kind": "required-missing", "scope": scope,
                             "text": phrase, "message": "未在配置的范围内检出席词条"})
    return {"findings": findings, "required": len(required), "forbidden": len(forbidden)}


def template_headings(templates: list[dict]) -> list[dict]:
    rows = []
    for template in templates:
        structure = template.get("structure") or {}
        for item in structure.get("headings") or []:
            name = str(item.get("text") or item.get("name") or "").strip()
            try:
                level = int(item.get("level") or 0)
            except (TypeError, ValueError):
                level = 0
            if name and level:
                rows.append({"name": name, "level": level, "templateId": template.get("id")})
    return rows


def _named_match(title: str, item: dict) -> bool:
    haystack = _norm(title)
    if not haystack:
        return False
    for name in [item.get("name") or ""] + list(item.get("aliases") or []):
        needle = _norm(name)
        if needle and (needle == haystack or needle in haystack):
            return True
    return False


def align_expected(items: list[dict], expected: list[dict]) -> dict:
    """Find an expected standard heading in any visible outline title."""
    missing = [entry for entry in expected if not any(_named_match(str(it.get("title") or ""), entry) for it in items)]
    return {"findings": [{"rule": "G14", "name": x["name"], "message": "模板/配置的标准节名未在目录中找到"} for x in missing],
            "expected": len(expected), "matched": len(expected) - len(missing), "missing": len(missing)}


def align_leaves(leaves: list[dict], expected: list[dict]) -> dict:
    """Strict-enough G24 alignment: no missing, unexpected or reordered level-2 nodes."""
    findings: list[dict] = []
    used: set[int] = set()
    positions: list[int] = []
    for entry in expected:
        for pos, leaf in enumerate(leaves):
            if pos in used:
                continue
            if _named_match(str(leaf.get("title") or ""), entry):
                used.add(pos)
                positions.append(pos)
                break
        else:
            findings.append({"rule": "G24", "kind": "missing", "name": entry["name"],
                             "message": "模板/配置的二级节名未出现在已固定目录的二级节中"})
    for pos, leaf in enumerate(leaves):
        if pos not in used:
            findings.append({"rule": "G24", "kind": "unexpected", "location": leaf.get("code") or f"section:{leaf.get('id')}",
                             "title": leaf.get("title") or "", "message": "目录中有模板/配置未列出的二级节"})
    if positions != sorted(positions):
        findings.append({"rule": "G24", "kind": "order", "message": "二级节出现顺序与模板/配置不一致"})
    return {"findings": findings, "expected": len(expected), "leaves": len(leaves), "aligned": len(expected) - sum(1 for f in findings if f.get("kind") == "missing")}


def scoring_elements(policy: dict, scoring_requirements: list[dict]) -> tuple[list[dict], str]:
    configured = ((policy.get("G17") or {}).get("elements") or [])
    if configured:
        return [dict(item) for item in configured], "policy"
    auto = []
    for req in scoring_requirements:
        name = str(req.get("title") or "").strip()
        if 2 <= len(name) <= 100:
            auto.append({"name": name, "aliases": [], "source": f"requirement:{req.get('id')}", "core": False})
    return auto, "requirements"


def match_scoring(elements: list[dict], leaves: list[dict]) -> list[dict]:
    rows = []
    for element in elements:
        leaf = next((leaf for leaf in leaves if _named_match(str(leaf.get("title") or ""), element)), None)
        metrics = document_metrics(str(leaf.get("accepted_content") or "")) if leaf and leaf.get("accepted_content") else None
        rows.append({"element": element, "leaf": leaf, "accepted": bool(leaf and leaf.get("accepted_content")), "metrics": metrics})
    return rows


def threshold_results(rows: list[dict], cfg: dict, *, prefix: str) -> list[dict]:
    findings: list[dict] = []
    min_chars = cfg.get("minChars")
    min_tables = cfg.get("minTables")
    core_chars = cfg.get("coreMinChars")
    core_tables = cfg.get("coreMinTables")
    for row in rows:
        name = row["element"]["name"]
        leaf = row.get("leaf")
        if not leaf:
            findings.append({"rule": prefix, "kind": "not-mapped", "name": name, "message": "评分要素没有对应标题章节"})
            continue
        if not row.get("accepted"):
            findings.append({"rule": prefix, "kind": "not-adopted", "name": name, "location": leaf.get("code"),
                             "message": "命中节尚未人工采纳，不能计入成稿字表数"})
            continue
        m = row["metrics"] or {}
        need_chars = min_chars
        need_tables = min_tables
        if row["element"].get("core"):
            need_chars = core_chars if core_chars is not None else need_chars
            need_tables = core_tables if core_tables is not None else need_tables
        if need_chars is not None and int(m.get("chars") or 0) < need_chars:
            findings.append({"rule": prefix, "kind": "chars", "name": name, "location": leaf.get("code"),
                             "actual": int(m.get("chars") or 0), "expected": need_chars,
                             "message": f"{name} 正文字数低于项目策略下限"})
        if need_tables is not None and int(m.get("tableBlocks") or 0) < need_tables:
            findings.append({"rule": prefix, "kind": "tables", "name": name, "location": leaf.get("code"),
                             "actual": int(m.get("tableBlocks") or 0), "expected": need_tables,
                             "message": f"{name} 内容表数量低于项目策略下限"})
    return findings


def chapter_rollup(rows: list[dict], items: list[dict]) -> list[dict]:
    by_id = {int(it["id"]): it for it in items if it.get("id") is not None}
    groups: dict[int, dict] = {}
    for row in rows:
        leaf = row.get("leaf")
        if not leaf:
            continue
        node = leaf
        seen = set()
        while node.get("parent_id") and int(node["parent_id"]) in by_id and int(node["id"]) not in seen:
            seen.add(int(node["id"]))
            node = by_id[int(node["parent_id"])]
        root = by_id.get(int(node.get("id") or 0), node)
        key = int(root.get("id") or 0)
        group = groups.setdefault(key, {"root": root, "chars": 0, "tables": 0, "leaves": [], "acceptedLeaves": 0})
        if row.get("accepted"):
            m = row.get("metrics") or {}
            group["chars"] += int(m.get("chars") or 0)
            group["tables"] += int(m.get("tableBlocks") or 0)
            group["acceptedLeaves"] += 1
            if leaf.get("id") not in group["leaves"]:
                group["leaves"].append(leaf.get("id"))
    return list(groups.values())


def rule_findings(rule: str, findings: list[dict]) -> list[dict]:
    return [x for x in findings if x.get("rule") == rule]


def response_quality(accepted: list[dict], cfg: dict | None) -> dict:
    """G19 cue coverage; enforcement is opt-in because these are surface cues."""
    cfg = cfg or {}
    enforce = bool(cfg.get("enforce"))
    rows = []
    findings = []
    for leaf in accepted:
        if not leaf.get("requirement_id"):
            continue
        result = accent_check(leaf.get("accepted_content") or "")
        row = {"location": leaf.get("code") or f"section:{leaf.get('id')}", **result}
        rows.append(row)
        if not enforce:
            continue
        if cfg.get("minCues") is not None and result["cueCount"] < cfg["minCues"]:
            findings.append({"rule": "G19", "kind": "cues", "location": row["location"],
                             "actual": result["cueCount"], "expected": cfg["minCues"],
                             "missing": result["missing"], "message": "应答缺少配置要求的显性要素线索"})
        if cfg.get("minChars") is not None and result["chars"] < cfg["minChars"]:
            findings.append({"rule": "G19", "kind": "chars-min", "location": row["location"],
                             "actual": result["chars"], "expected": cfg["minChars"], "message": "应答长度低于配置下限"})
        if cfg.get("maxChars") is not None and result["chars"] > cfg["maxChars"]:
            findings.append({"rule": "G19", "kind": "chars-max", "location": row["location"],
                             "actual": result["chars"], "expected": cfg["maxChars"], "message": "应答长度超过配置上限"})
    return {"enforce": enforce, "checked": len(rows), "findings": findings,
            "sectionsMissingCue": sum(1 for r in rows if r["cueCount"] < 4),
            "cues": [{"location": r["location"], "present": r["present"], "missing": r["missing"],
                      "chars": r["chars"]} for r in rows]}


def compact_findings(leaves: list[dict], cfg: dict | None) -> dict:
    cfg = cfg or {}
    targets = cfg.get("targets") or ([{"titleContains": "紧凑响应"}] if cfg.get("maxChars") else [])
    findings = []
    rows = []
    for target in targets:
        matched = []
        for leaf in leaves:
            if target.get("code") and str(leaf.get("code") or "") == str(target["code"]):
                matched.append(leaf)
            elif target.get("titleContains") and target["titleContains"] in str(leaf.get("title") or ""):
                matched.append(leaf)
        limit = target.get("maxChars", cfg.get("maxChars"))
        rows.append({"target": target, "matched": len(matched), "maxChars": limit})
        if not matched:
            findings.append({"rule": "G32", "kind": "not-found", "target": target,
                             "message": "配置的紧凑响应目标节未在固定目录中找到"})
            continue
        for leaf in matched:
            m = document_metrics(str(leaf.get("accepted_content") or "")) if leaf.get("accepted_content") else None
            if not m:
                findings.append({"rule": "G32", "kind": "not-adopted", "location": leaf.get("code"),
                                 "title": leaf.get("title"), "message": "紧凑响应目标节尚未人工采纳"})
            elif limit is not None and m["chars"] > limit:
                findings.append({"rule": "G32", "kind": "chars", "location": leaf.get("code"),
                                 "title": leaf.get("title"), "actual": m["chars"], "expected": limit,
                                 "message": "紧凑响应超过项目策略字数上限"})
    return {"targets": len(targets), "configured": bool(cfg), "findings": findings, "rows": rows}


def short_item_findings(accepted: list[dict], requirements: list[dict], cfg: dict | None) -> dict:
    """Find accepted responses mapped to requirements that explicitly say '如有'."""
    cfg = cfg or {}
    short_re = re.compile(r"如有|若有|如涉及|若涉及|如需|如果需要")
    req_by_id = {int(r["id"]): r for r in requirements if r.get("id") is not None}
    rows = []
    findings = []
    limit = cfg.get("maxChars")
    for leaf in accepted:
        req = req_by_id.get(int(leaf.get("requirement_id") or 0))
        if not req or not short_re.search(str(req.get("title") or "") + "\n" + str(req.get("body") or "")):
            continue
        chars = document_metrics(str(leaf.get("accepted_content") or ""))["chars"]
        rows.append({"location": leaf.get("code") or f"section:{leaf.get('id')}", "chars": chars})
        if limit is not None and chars > limit:
            findings.append({"rule": "G33", "kind": "chars", "location": leaf.get("code"),
                             "actual": chars, "expected": limit, "message": "“如有”类短条目的应答超过配置上限"})
    return {"candidates": len(rows), "maxChars": limit, "findings": findings, "rows": rows}


def directory_findings(leaves: list[dict], cfg: dict | None) -> dict:
    cfg = cfg or {}
    findings = []
    allowed = cfg.get("allowedTitles")
    if allowed:
        for leaf in leaves:
            if not any(_named_match(str(leaf.get("title") or ""), item) for item in allowed):
                findings.append({"rule": "G34", "kind": "title", "location": leaf.get("code"),
                                 "title": leaf.get("title") or "", "message": "目录含白名单外/自造二级节"})
    allowed_origins = cfg.get("allowedOrigins")
    if allowed_origins is not None:
        for leaf in leaves:
            if str(leaf.get("origin") or "") not in allowed_origins:
                findings.append({"rule": "G34", "kind": "origin", "location": leaf.get("code"),
                                 "origin": leaf.get("origin") or "", "message": "该二级节来源不在允许的目录来源中"})
    max_leaves = cfg.get("maxLeafSections")
    if max_leaves is not None and len(leaves) > max_leaves:
        findings.append({"rule": "G34", "kind": "count", "actual": len(leaves), "expected": max_leaves,
                         "message": "二级节数量超过项目策略上限"})
    return {"configured": bool(cfg), "findings": findings, "leafCount": len(leaves)}
