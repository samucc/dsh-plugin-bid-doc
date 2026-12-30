from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from functools import lru_cache

from .config import settings
from .db import event, iso, transaction, utcnow
from .evidence import analyze_evidence
from .governance import (
    align_expected,
    align_leaves,
    chapter_rollup,
    compact_findings,
    directory_findings,
    get_policy,
    lexicon_findings,
    match_scoring,
    response_quality,
    scoring_elements,
    short_item_findings,
    template_headings,
    threshold_results,
)
from .inheritance import analyze_inheritance_cur
from .outline import requirement_leaf_index, template_skeleton_from_rows
from .rulepack import (
    RULESET_VERSION,
    build_rule_results,
    fact_conflict_findings,
    numbering_findings,
    old_value_residues,
    response_missing,
)

QUANTITY_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:个?工作日|个月|小时|分钟|年|天|周|次|人|名|项|万元|元|%|％|台|套|份|页)"
)
DATE_RE = re.compile(
    r"20\d{2}\s*年\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?(?:\s*\d{1,2}\s*:\s*\d{2})?"
)
PLACEHOLDER_RE = re.compile(
    r"待补充|待确认|待完善|待提供|待核实|请补充|请投标人[^。；\n]{0,16}(?:确认|补充)|XX+|ＴＢＤ|TBD"
)


@lru_cache(maxsize=65536)
def _norm(value: str | None) -> str:
    return re.sub(r"\s+", "", str(value or "")).replace("％", "%")


def _issue_key(code: str, location: str, evidence: str = "") -> str:
    raw = f"{code}|{location}|{evidence}".encode("utf-8")
    return code.lower() + "-" + hashlib.sha1(raw).hexdigest()[:12]


def _issue(
    severity: str,
    code: str,
    title: str,
    detail: str,
    *,
    evidence: str = "",
    action: str = "回查并修正",
    tab: str = "writing",
    location: str = "",
) -> dict:
    key = _issue_key(code, location, evidence)
    return {
        "key": key,
        "severity": severity,
        "code": code,
        "title": title,
        "detail": detail,
        "evidence": evidence,
        "action": action,
        "tab": tab,
        "location": location,
        "status": "open",
    }


def _load_issues(row) -> dict:
    result = dict(row)
    result["rulesetVersion"] = result.pop("ruleset_version")
    result["projectId"] = result.pop("project_id")
    result["contentHash"] = result.pop("content_hash")
    result["blockerCount"] = int(result.pop("blocker_count") or 0)
    result["confirmCount"] = int(result.pop("confirm_count") or 0)
    result["warningCount"] = int(result.pop("warning_count") or 0)
    result["createdAt"] = iso(result.get("created_at"))
    result.pop("created_at", None)
    result["issues"] = json.loads(result.pop("issues_json") or "[]")
    metrics = result.pop("metrics_json", None)
    result["metrics"] = json.loads(metrics or "{}")
    return result


def _evaluate(cur, project_id: int):
    """Evaluate deterministic gates against one coherent database snapshot.

    This function does not call a model and does not infer whether a technical
    answer is semantically adequate.  It only proves structural, version and
    lexical conditions that can be recomputed from persisted objects.
    """
    cur.execute("SELECT * FROM bp_projects WHERE id=%s", (project_id,))
    project = cur.fetchone()
    if not project:
        raise LookupError("项目不存在")

    cur.execute(
        "SELECT id,code,title,category,body,source_quote,status,mandatory,section_block_id "
        "FROM bp_requirements WHERE project_id=%s ORDER BY id",
        (project_id,),
    )
    requirements = cur.fetchall()
    technical = [
        r for r in requirements
        if r["category"] == "technical" and r["status"] != "dismissed"
    ]
    vetoes = [
        r for r in requirements
        if r["category"] == "veto" and r["status"] != "dismissed"
    ]
    cur.execute(
        "SELECT id,parent_id,code,title,level,order_index,requirement_id,status,origin,"
        "accepted_version,accepted_content,updated_at "
        "FROM bp_outline_items WHERE project_id=%s ORDER BY order_index,id",
        (project_id,),
    )
    items = cur.fetchall()
    level_two = [r for r in items if int(r["level"]) == 2]
    parent_ids = {r["parent_id"] for r in items if r.get("parent_id") is not None}
    leaves = [r for r in items if int(r["level"]) >= 2 and r["id"] not in parent_ids]
    leaf_by_req = requirement_leaf_index(cur.connection, project_id, leaves)

    cur.execute(
        "SELECT status FROM bp_sources WHERE project_id=%s",
        (project_id,),
    )
    source_status = [s["status"] for s in cur.fetchall()]
    parsed_sources = sum(1 for s in source_status if s == "parsed")
    failed_sources = sum(1 for s in source_status if s == "failed")
    cur.execute(
        "SELECT COUNT(*) n FROM bp_baseline_revisions "
        "WHERE project_id=%s AND invalidated_at IS NULL",
        (project_id,),
    )
    baseline_fixed = int(cur.fetchone()["n"]) > 0
    outline_fixed = project["stage"] in {"outline_confirmed", "writing", "review"}

    issues: list[dict] = []
    accepted = [leaf for leaf in leaves if leaf["accepted_content"]]
    missing_accept = [leaf for leaf in leaves if not leaf["accepted_content"]]
    numbering = numbering_findings(items)
    if not parsed_sources:
        issues.append(_issue("blocker", "SRC-EMPTY", "没有成功解析的来源文件",
                             "无法从原文建立可追溯的条款或事实。", tab="sources", action="上传并修复来源"))
    if failed_sources:
        issues.append(_issue("blocker", "SRC-FAIL", f"{failed_sources} 份来源解析失败",
                             "空白页或解析失败的文件不能当作有效来源。", tab="sources", action="查看失败文件"))
    if not baseline_fixed:
        issues.append(_issue("blocker", "BASELINE-UNFIXED", "底册尚未由人工固定",
                             "后续正文必须绑定不可变底册版本。", tab="sources", action="确认底册"))
    if not technical:
        issues.append(_issue("blocker", "REQ-EMPTY", "技术要求底册为空",
                             "没有可逐条响应的技术条款，不能声称覆盖完整。", tab="sources", action="核对底册"))
    if not items:
        issues.append(_issue("blocker", "OUTLINE-EMPTY", "尚未生成应答目录",
                             "目录决定章节覆盖与生成边界。", tab="outline", action="生成目录"))
    elif not outline_fixed:
        issues.append(_issue("blocker", "OUTLINE-UNFIXED", "目录尚未由人工确认固定",
                             "草稿目录对应的内容不能绑定为固定写作范围。", tab="outline", action="确认目录"))
    if items and not leaves:
        issues.append(_issue("blocker", "OUTLINE-NO-LEAF", "目录没有可写作的末级正文节",
                             "无法按节生成和采纳正文。", tab="outline", action="重新生成目录"))

    # Coverage is calculated from the fixed requirement -> section mapping, not
    # from the model's statement that it covered everything.
    unmapped: list[dict] = []
    accepted_req = 0
    for req in technical:
        candidates = leaf_by_req.get(int(req["id"]), [])
        if not candidates:
            unmapped.append(req)
        elif any(leaf["accepted_content"] for leaf in candidates):
            accepted_req += 1
    if unmapped:
        issues.append(_issue(
            "blocker", "COVERAGE-GAP", f"{len(unmapped)} 条技术要求没有对应章节",
            "必须由目录映射到主责章节，不能以整篇空泛描述代替逐条应答。",
            evidence="、".join((r["code"] or "#" + str(r["id"])) for r in unmapped[:8]),
            tab="outline", action="回查目录覆盖",
        ))
    if missing_accept:
        issues.append(_issue(
            "blocker", "CHAPTER-TODO", f"{len(missing_accept)} 个章节尚未人工采纳",
            f"已采纳 {len(accepted)} / {len(leaves)}。未采纳候选不能作为可提交正文。",
            evidence="、".join(leaf["code"] or leaf["title"] for leaf in missing_accept[:8]),
            tab="writing", action="去写作与采纳",
        ))

    # Build the evidence vocabulary from immutable project material, confirmed
    # baseline facts, and unexpired enterprise assets explicitly supplied by
    # the bidder.  This is lexical presence only: it never proves semantic
    # sufficiency or that a credential is authentic.
    evidence_items: list[dict] = []
    cur.execute(
        "SELECT b.content,s.original_name,s.kind FROM bp_source_blocks b "
        "JOIN bp_sources s ON s.id=b.source_id WHERE b.project_id=%s",
        (project_id,),
    )
    for r in cur.fetchall():
        evidence_items.append({"type": "source", "label": f"{r.get('kind') or '来源'}：{r['original_name']}", "text": r["content"] or ""})
    cur.execute(
        "SELECT code,title,body,source_quote FROM bp_requirements WHERE project_id=%s",
        (project_id,),
    )
    for r in cur.fetchall():
        evidence_items.append({"type": "requirement", "label": f"技术/采购要求 {r.get('code') or ''}：{r['title']}", "text": "\n".join(str(r.get(k) or "") for k in ("title", "body", "source_quote"))})
    cur.execute(
        "SELECT field,label,value,original_value,quote,status FROM bp_facts WHERE project_id=%s ORDER BY id",
        (project_id,),
    )
    rule_facts = cur.fetchall()
    for r in rule_facts:
        # A fact value is usable only after explicit baseline confirmation.
        if r["status"] == "confirmed":
            evidence_items.append({"type": "fact", "label": f"已确认底册事实：{r['label']}", "text": "\n".join(str(r.get(k) or "") for k in ("label", "value", "quote"))})
    metric_conflicts = fact_conflict_findings(accepted, rule_facts)
    old_residues = old_value_residues(accepted, rule_facts)
    response_gaps = response_missing(accepted)
    cur.execute(
        "SELECT id,title,kind,text_content,valid_until,status FROM bp_enterprise_assets "
        "WHERE project_id IN (%s,0) AND status='active' AND (valid_until IS NULL OR valid_until>=CURDATE()) ORDER BY project_id=0 DESC, id",
        (project_id,),
    )
    active_assets = cur.fetchall()
    for r in active_assets:
        validity = f"，有效期至 {r['valid_until']}" if r.get("valid_until") else "，未填写有效期"
        evidence_items.append({"type": "asset", "label": f"企业素材《{r['title']}》（{r['kind']}{validity}）", "text": r["text_content"] or ""})
    cur.execute(
        "SELECT COUNT(*) n FROM bp_enterprise_assets WHERE project_id IN (%s,0) AND status='active' "
        "AND valid_until IS NOT NULL AND valid_until<CURDATE()",
        (project_id,),
    )
    expired_assets = int(cur.fetchone()["n"])
    # Image / whole-page evidence can influence what is placed in the final
    # document, so its registration state participates in the same check run
    # and content fingerprint as accepted text.
    cur.execute(
        "SELECT id,title,kind,sha256,stored_rel,width,height,full_page,include_in_export,"
        "dark_allowed,ocr_status,ocr_text FROM bp_media WHERE project_id IN (%s,0) AND status='active' ORDER BY id",
        (project_id,),
    )
    active_media = [dict(r) for r in cur.fetchall()]
    evidence_media = [m for m in active_media if (m.get("kind") or "credential") != "diagram"]
    export_media = [m for m in active_media if m.get("include_in_export")]
    export_evidence = [m for m in evidence_media if m.get("include_in_export")]
    media_ocr_pending = [
        m for m in export_media
        if m.get("ocr_status") != "done" or not str(m.get("ocr_text") or "").strip()
    ]
    media_files_missing = [
        m for m in export_media
        if not m.get("stored_rel") or not (settings.data_root / m["stored_rel"]).is_file()
    ]
    media_dark_allowed = [m for m in export_media if m.get("dark_allowed")]
    media_dark_manual = [m for m in media_dark_allowed if (m.get("kind") or "credential") != "diagram"]
    cur.execute(
        "SELECT rr.page_count,rr.status,rr.readback_json,rr.export_id "
        "FROM bp_render_runs rr JOIN bp_exports e ON e.id=rr.export_id "
        "WHERE e.project_id=%s AND rr.status='completed' ORDER BY rr.id DESC LIMIT 1",
        (project_id,),
    )
    render_row = cur.fetchone()
    render_readback = {}
    if render_row:
        try:
            render_readback = json.loads(render_row.get("readback_json") or "{}")
        except (TypeError, ValueError):
            render_readback = {}
    media_metrics = {
        "active": len(active_media),
        "evidence": len(evidence_media),
        "diagrams": len(active_media) - len(evidence_media),
        "exportable": len(export_media),
        "exportableEvidence": len(export_evidence),
        "ocrDone": sum(1 for m in active_media if m.get("ocr_status") == "done" and str(m.get("ocr_text") or "").strip()),
        "ocrPending": len(media_ocr_pending),
        "fullPages": sum(1 for m in export_media if m.get("full_page")),
        "darkAllowed": len(media_dark_allowed),
        "darkManualReview": len(media_dark_manual),
        "evidenceRatio": round(len(evidence_media) / len(active_media), 3) if active_media else 0.0,
        "missingFiles": len(media_files_missing),
    }
    # M7: source-backed project policy and deterministic governance checks.
    # An absent policy never invents thresholds; it produces a visible
    # "needs human / not configured" result.  Only explicitly configured
    # checks below become blocking issues.
    policy_state = get_policy(project_id, cur=cur)
    policy = policy_state["policy"]
    cur.execute(
        "SELECT id,original_name,structure_json FROM bp_templates "
        "WHERE project_id IN (%s,0) AND status='active' ORDER BY project_id DESC,id DESC",
        (project_id,),
    )
    active_templates = []
    for row in cur.fetchall():
        item = dict(row)
        try:
            item["structure"] = json.loads(item.pop("structure_json") or "{}")
        except (TypeError, ValueError):
            item["structure"] = {}
        active_templates.append(item)
    skeleton = template_skeleton_from_rows(active_templates)
    if skeleton:
        t_headings = [
            {"name": node["title"], "level": 1} for node in skeleton
        ] + [
            {"name": child["title"], "level": 2} for node in skeleton for child in node["children"]
        ]
    else:
        t_headings = template_headings(active_templates)
    policy14 = ((policy.get("G14") or {}).get("headings") or [])
    expected14 = policy14 or [
        {"name": h["name"], "aliases": []} for h in t_headings if h["level"] <= 2
    ]
    g14_source = "policy" if policy14 else ("template" if expected14 else None)
    g14 = align_expected(items, expected14) if expected14 else {"findings": [], "expected": 0, "matched": 0, "missing": 0}
    g14["source"] = g14_source
    policy24 = ((policy.get("G24") or {}).get("headings") or [])
    expected24 = policy24 or [
        {"name": h["name"], "aliases": []} for h in t_headings if h["level"] == 2
    ]
    g24_source = "policy" if policy24 else ("template" if expected24 else None)
    g24 = align_leaves(level_two, expected24) if expected24 else {"findings": [], "expected": 0, "leaves": len(level_two), "aligned": 0}
    g24["source"] = g24_source
    scoring_reqs = [r for r in requirements if r["category"] == "scoring" and r["status"] != "dismissed"]
    scoring, scoring_source = scoring_elements(policy, scoring_reqs)
    scoring_rows = match_scoring(scoring, leaves)
    g17_matched = sum(1 for row in scoring_rows if row.get("leaf"))
    g17_ratio = round(g17_matched / len(scoring), 4) if scoring else 0.0
    g17_threshold = float((policy.get("G17") or {}).get("minMatchRatio", 1.0))
    cfg20 = policy.get("G20") or {}
    g20_findings = threshold_results(scoring_rows, cfg20, prefix="G20") if cfg20 else []
    g26_rollup = chapter_rollup(scoring_rows, items)
    cfg26 = policy.get("G26") or {}
    g26_findings: list[dict] = []
    if cfg26:
        for group in g26_rollup:
            root = group["root"]
            if group["acceptedLeaves"] == 0:
                g26_findings.append({"rule": "G26", "kind": "not-adopted", "location": root.get("code"),
                                     "message": "评分章尚未人工采纳，不能计入章级字表数"})
                continue
            if cfg26.get("minChars") is not None and group["chars"] < cfg26["minChars"]:
                g26_findings.append({"rule": "G26", "kind": "chars", "location": root.get("code"),
                                     "title": root.get("title") or "", "actual": group["chars"],
                                     "expected": cfg26["minChars"], "message": "评分章字数低于项目策略下限"})
            if cfg26.get("minTables") is not None and group["tables"] < cfg26["minTables"]:
                g26_findings.append({"rule": "G26", "kind": "tables", "location": root.get("code"),
                                     "title": root.get("title") or "", "actual": group["tables"],
                                     "expected": cfg26["minTables"], "message": "评分章表格数低于项目策略下限"})
    g19 = response_quality(accepted, policy.get("G19"))
    g32 = compact_findings(leaves, policy.get("G32"))
    g33 = short_item_findings(accepted, requirements, policy.get("G33"))
    g34 = directory_findings(level_two, policy.get("G34"))
    g5 = lexicon_findings(accepted, policy.get("G5"))
    evidence_metrics = analyze_evidence(cur, project_id, accepted, active_assets, policy)
    inheritance_metrics = analyze_inheritance_cur(cur, project_id, policy)
    inheritance_metrics.pop("matches", None)
    governance_metrics = {
        "configured": bool(policy_state["configured"] and len(policy) > 1),
        "sourceNote": policy_state.get("sourceNote") or "",
        "policy": policy,
        "templateIds": [[int(t["id"]), hashlib.sha256(json.dumps(t.get("structure") or {}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()] for t in active_templates],
        "G5": g5,
        "G14": g14, "G14source": g14_source,
        "G17": {"elements": [dict(x) for x in scoring], "source": scoring_source,
                "matched": g17_matched, "total": len(scoring), "ratio": g17_ratio,
                "threshold": g17_threshold,
                "rows": [{"name": row["element"]["name"], "code": (row.get("leaf") or {}).get("code"),
                          "accepted": row.get("accepted", False), "metrics": row.get("metrics")} for row in scoring_rows]},
        "G19": g19,
        "G20": {"findings": g20_findings, "enabled": bool(cfg20), "config": cfg20},
        "G24": g24, "G24source": g24_source,
        "G26": {"findings": g26_findings, "enabled": bool(cfg26), "config": cfg26,
                "chapters": [{"code": group["root"].get("code"), "title": group["root"].get("title"),
                              "chars": group["chars"], "tables": group["tables"],
                              "acceptedLeaves": group["acceptedLeaves"]} for group in g26_rollup]},
        "G32": g32, "G33": g33, "G34": g34,
        "G28": evidence_metrics["G28"], "G29": evidence_metrics["G29"],
        "G30": evidence_metrics["G30"], "G31": evidence_metrics["G31"],
        "G6": evidence_metrics["G6"], "G23": inheritance_metrics,
        "evidence": {"records": evidence_metrics["records"], "kinds": evidence_metrics["kinds"]},
        "templates": [{"id": t["id"], "name": t["original_name"], "headings": t["structure"].get("headings", [])} for t in active_templates],
    }
    project_items = [
        ("项目名称", project["name"]), ("招标编号", project.get("tender_no")),
        ("包件名称", project.get("package_name")), ("投标人", project.get("owner_name")),
    ]
    for label, value in project_items:
        if value:
            evidence_items.append({"type": "project", "label": f"项目信息：{label}", "text": str(value)})
    # Normalize each source once and reuse it for every token check below.
    # A check can contain hundreds of numbers and dozens of evidence records;
    # repeatedly regex-normalizing the same full documents dominated /checks.
    evidence_norm = [
        (item["label"], _norm(item["text"]))
        for item in evidence_items if item["text"]
    ]
    allowed_norm = "\n".join(text for _label, text in evidence_norm)
    flagged_numbers: list[dict] = []
    placeholders: list[dict] = []
    short_sections: list[dict] = []
    checked_numbers = 0
    for leaf in accepted:
        content = leaf["accepted_content"] or ""
        loc = leaf["code"] or f"section:{leaf['id']}"
        for line in content.splitlines():
            if line.lstrip().startswith("#"):
                continue
            if PLACEHOLDER_RE.search(line):
                snippet = re.sub(r"\s+", " ", line).strip()
                placeholders.append({"location": loc, "text": snippet[:180]})
                break
        tokens: set[str] = set()
        for regex in (DATE_RE, QUANTITY_RE):
            for match in regex.finditer(content):
                token = _norm(match.group(0))
                if not token:
                    continue
                checked_numbers += 1
                if token not in allowed_norm:
                    tokens.add(token)
        if tokens:
            flagged_numbers.append({
                "location": loc, "title": leaf["title"], "tokens": sorted(tokens),
            })
        norm_content = _norm(content)
        if len(norm_content) < 180:
            short_sections.append({"location": loc, "chars": len(norm_content)})
    for entry in flagged_numbers:
        issues.append(_issue(
            "confirm", "NUMBER-UNSOURCED",
            f"{entry['location']} 有数字或期限未能在已确认材料中找到依据",
            "机器只证明字面值是否在来源/已确认事实中出现，不能证明该数值在语义上满足要求。请核对原文或改为待确认缺口。",
            evidence="；".join(entry["tokens"]),
            location=entry["location"], tab="writing", action="回查数字依据",
        ))
    # The ledger is derived, not free-form: every numeric/date token that is
    # part of adopted text gets the labels of evidence where the same literal
    # occurs.  A human still has to confirm that the meaning and validity hold.
    cur.execute("DELETE FROM bp_commitments WHERE project_id=%s", (project_id,))
    ledger_count = 0
    traced_count = 0
    now_ledger = utcnow()
    for leaf in accepted:
        content = leaf["accepted_content"] or ""
        seen: set[tuple[str, str]] = set()
        for kind, regex in (("date", DATE_RE), ("number", QUANTITY_RE)):
            for match in regex.finditer(content):
                token = _norm(match.group(0))
                if not token or (kind, token) in seen:
                    continue
                seen.add((kind, token))
                labels = []
                for label, normalized_text in evidence_norm:
                    if token in normalized_text and label not in labels:
                        labels.append(label)
                line_start = content.rfind("\n", 0, match.start()) + 1
                line_end = content.find("\n", match.end())
                if line_end < 0:
                    line_end = len(content)
                quote = re.sub(r"\s+", " ", content[line_start:line_end]).strip()[:500]
                status = "traced" if labels else "untraced"
                ledger_count += 1
                traced_count += 1 if labels else 0
                cur.execute(
                    "INSERT INTO bp_commitments(project_id,section_id,token,kind,quote,evidence_json,status,created_at,updated_at) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (project_id, leaf["id"], token[:180], kind, quote,
                     json.dumps(labels[:12], ensure_ascii=False), status, now_ledger, now_ledger),
                )
    for entry in placeholders:
        issues.append(_issue(
            "confirm", "PLACEHOLDER-OPEN", f"{entry['location']} 仍含未补齐的占位或待确认承诺",
            "已采纳正文里的待补充/待确认项不能进入可提交候选。",
            evidence=entry["text"], location=entry["location"], tab="writing", action="回查并补齐",
        ))
    if numbering:
        issues.append(_issue(
            "warning", "OUTLINE-NUMBERING", f"目录编号有 {len(numbering)} 处不连续或重复",
            "一级章必须从 1 连续，子章节号由父号与同级连续序号派生；编号是后续应答、签认和回读定位的键。",
            evidence="；".join(f"{x['location']} 应为 {x['expected']}" for x in numbering[:6]),
            tab="outline", action="回查目录编号",
        ))
    if response_gaps:
        issues.append(_issue(
            "confirm", "RESPONSE-MISSING", f"{len(response_gaps)} 个映射章节没有检出应答标记",
            "映射了技术要求的已采纳正文应明确响应/应答；机器只检查标记是否存在，不能证明内容充分或逐条对应。",
            evidence="；".join(x["location"] for x in response_gaps[:8]),
            tab="writing", action="逐条补充响应",
        ))
    for entry in metric_conflicts:
        issues.append(_issue(
            "confirm", "METRIC-CONFLICT",
            f"{entry['location']} 的{entry['label']}与已确认底册不一致",
            "同一项目指标必须采用已确认底册的同一口径；机器只检查带字段标签的显式写法，无标签语义冲突仍须人工。",
            evidence=f"正文：{entry['value']}；已确认：{' / '.join(entry['allowed'])}",
            location=entry["location"], tab="writing", action="按已确认底册修正该指标",
        ))
    explicit_conflict_locations = {entry["location"] for entry in metric_conflicts}
    for entry in old_residues:
        # Avoid duplicate blocker cards where the same chapter already has an
        # explicit G16 conflict.  G15 still records the residue in ruleResults.
        if entry["location"] in explicit_conflict_locations:
            continue
        issues.append(_issue(
            "confirm", "OLD-VALUE-RESIDUE",
            f"{entry['location']} 残留已裁决旧值或修订前值",
            "底册中已驳回/修订前的事实值不得再进入已采纳正文；未登记的历史项目词仍须人工核对。",
            evidence=f"{entry['kind']}：{entry['value']}",
            location=entry["location"], tab="writing", action="按已确认版本清理旧值",
        ))
    if short_sections:
        issues.append(_issue(
            "warning", "SECTION-SHORT", f"{len(short_sections)} 个章节篇幅偏短",
            "篇幅只是质量提醒，不代表应答充分或不足；请人工判断是否需补充实质内容。",
            evidence="、".join(f"{x['location']}({x['chars']}字)" for x in short_sections[:8]),
            tab="writing", action="审阅章节",
        ))
    if vetoes:
        issues.append(_issue(
            "confirm", "VETO-REVIEW", f"{len(vetoes)} 条废标/否决风险项需人工复核",
            "系统抽取了红线条款；是否满足属于人的法律/商务判断，不是模型或结构检查可证明的结论。",
            evidence="；".join(((r["code"] or "") + " " + r["title"])[:100] for r in vetoes[:5]),
            tab="sources", action="逐项复核",
        ))
    if active_assets:
        issues.append(_issue(
            "confirm", "ASSET-REVIEW",
            f"{len(active_assets)} 份企业素材参与本次写作/核对，需人工确认",
            "企业素材由投标人上传，系统只检查是否在有效期内并引用其字面内容；证照真实性、授权范围、案例可引用性和人员在职状态必须由人工逐项核对。",
            evidence="、".join(f"《{r['title']}》" for r in active_assets[:6]),
            tab="sources", action="核对企业素材",
        ))
    if evidence_media:
        issues.append(_issue(
            "confirm", "MEDIA-EVIDENCE-REVIEW",
            f"{len(evidence_media)} 份图片/整页影像属于资格证明类材料，需人工核验",
            "OCR 只能把图上的文字转成可检索文本，不能证明证照真实、公章有效、与投标主体一致或满足评审要求；OCR 未识别或低置信度部分仍须看原件。",
            evidence="、".join(f"《{m.get('title') or ('影像 #' + str(m.get('id')))}》（{m.get('kind') or 'credential'}）" for m in evidence_media[:6]),
            tab="sources", action="逐页查看影像原件",
        ))
    if media_files_missing:
        issues.append(_issue(
            "blocker", "MEDIA-FILE-MISSING",
            f"{len(media_files_missing)} 份纳入导出的影像原件文件缺失",
            "登记记录存在但本地文件不可读，不能进入可提交交付件；请重新上传或停用该影像。",
            evidence="、".join(f"影像 #{m.get('id')}" for m in media_files_missing[:8]),
            tab="sources", action="重新上传影像",
        ))
    if media_ocr_pending:
        issues.append(_issue(
            "warning", "MEDIA-OCR-PENDING",
            f"{len(media_ocr_pending)} 份纳入导出的影像尚无有效 OCR 文本",
            "扫描件可能空白、模糊、扫描方向异常或超出 OCR 能力；这不等于图片无效，但需人工看原件确认，系统不会将空 OCR 当作识别成功。",
            evidence="、".join(f"《{m.get('title') or ('影像 #' + str(m.get('id')))}》" for m in media_ocr_pending[:6]),
            tab="sources", action="查看 OCR 详情并核对原件",
        ))
    if expired_assets:
        issues.append(_issue(
            "warning", "ASSET-EXPIRED", f"{expired_assets} 份企业素材已过填写的有效期，未参与本轮证据",
            "过期素材不会作为可核验依据；请更新证照或删除过期资料。", tab="sources", action="更新企业素材",
        ))
    if accepted and not any(exports_exist(cur, project_id) for _ in [0]):
        issues.append(_issue(
            "warning", "EXPORT-MISSING", "尚未生成任何交付导出件",
            "导出件应保存不可变文件哈希；本提醒不阻断检查，但签认前应核对实际文件。",
            tab="delivery", action="去导出与核对",
        ))
    # Only an explicit, sourced project policy can turn a governance result
    # into a blocker.  Auto-derived template/scoring observations stay
    # visible as needs_human/partial instead of silently changing prior tests
    # or blocking a project that has not accepted a policy.
    configured_rules = set(policy) - {"version"}
    policy_evidence = lambda rows: "；".join(
        str(row.get("location") or row.get("name") or row.get("text") or "")[:100]
        + (("：" + str(row.get("message") or "")) if row.get("message") else "")
        for row in rows[:8]
    )
    if "G5" in configured_rules and g5["findings"]:
        issues.append(_issue("confirm", "POLICY-G5", f"项目词表检查发现 {len(g5['findings'])} 项问题",
                             "仅按本项目显式配置的事后词表检查；词表外的不当表述与语义仍需人工判断。",
                             evidence=policy_evidence(g5["findings"]), tab="writing", action="按项目词表修改或人工标注"))
    if "G14" in configured_rules and g14["findings"]:
        issues.append(_issue("confirm", "POLICY-G14", f"配置/模板的标准章节有 {len(g14['findings'])} 项未找到",
                             "仅比对可见目录标题与项目记录的标准章节名；不代表模板视觉格式全部还原。",
                             evidence=policy_evidence(g14["findings"]), tab="plan", action="补齐标准章节或校正项目策略"))
    if "G17" in configured_rules and scoring and g17_ratio < g17_threshold:
        issues.append(_issue("confirm", "POLICY-G17", f"评分要素章节匹配 {g17_matched}/{len(scoring)}，低于项目阈值",
                             "按标题别名比对；模糊语义、字面不同但等义的标题仍需人工判断。",
                             evidence=f"项目阈值 {g17_threshold:.0%}；实际 {g17_ratio:.0%}",
                             tab="plan", action="补齐评分要点章节或校正匹配表"))
    for rule_id, rows, title, detail, tab, action in [
        ("G19", g19["findings"], "应答的显性要素/长度检查未通过", "仅查项目配置的事后线索词/字数和段内结构，不等于技术内容充分或正确。", "writing", "补充负责人、交付物、时限和后果线索或调整合规长度"),
        ("G20", g20_findings, "评分章节字数/内容表检查未通过", "只对已人工采纳正文做确定性计数，不含表格内文字质量判断；阈值来自项目策略。", "writing", "补充评分章节正文/内容表"),
        ("G26", g26_findings, "评分章级字表数检查未通过", "按评分要素命中的叶节汇总到同一根章；不可把未采纳候选计入。", "writing", "补足评分章内容并完成人工采纳"),
        ("G32", g32["findings"], "紧凑响应长度检查未通过", "项目配置指定的紧凑响应节须已采纳且正文不超过策略上限。", "writing", "压缩该节正文或修正策略目标"),
        ("G33", g33["findings"], "“如有”类短条目超长", "只匹配采购要求字面含‘如有/若有/如涉及/如需’等信号的节；语义判断仍由人保留。", "writing", "按短条目要求压缩应答"),
        ("G34", g34["findings"], "目录约束检查未通过", "只按项目配置比较二级节名称、来源与数量；不自动判断自造章节是否实质必要。", "plan", "按项目目录规则调整或重开目录"),
    ]:
        if rule_id in configured_rules and rows:
            issues.append(_issue("confirm", f"POLICY-{rule_id}", f"{title}（{len(rows)} 项）",
                                 detail, evidence=policy_evidence(rows), tab=tab, action=action))

    # Structured bidder evidence is human-entered, but once entered its internal
    # consistency is deterministic.  Absence of records is not an error here;
    # the corresponding rule stays needs_human.  Wrong arithmetic or records
    # that contradict their own source material block sign-off.
    for rule_id, title, action in [
        ("G28", "人员证书字段/证号回填检查未通过", "去素材与证据核对人员证书字段和正文回填"),
        ("G29", "业绩合同与发票逐票汇算未通过", "核对合同金额、发票归属、日期和结算合计"),
        ("G30", "业绩方向化对比字段不完整", "为业绩补充投标方向与对应规范书条款"),
        ("G31", "软著/产品逐项结构检查未通过", "为每项软著/产品补充章节、原件素材和截图证据"),
    ]:
        rows = evidence_metrics[rule_id].get("findings") or []
        if rows:
            issues.append(_issue("confirm", f"EVIDENCE-{rule_id}", f"{title}（{len(rows)} 项）",
                                 "依据已登记结构化记录与当前已采纳正文/有效素材做字段、字面或算术核对；不等于证书、合同、发票真实性或权属已获认证。",
                                 evidence=policy_evidence(rows), tab="materials", action=action))
    if "G6" in configured_rules and evidence_metrics["G6"].get("pairs"):
        pairs = evidence_metrics["G6"]["pairs"]
        issues.append(_issue("confirm", "POLICY-G6", f"本系统内已采纳章节疑似重复 {len(pairs)} 对",
                             "只比较已采纳正文字符三元组重合度，不查询外部雷同库；不能据此声称通过外部查重。",
                             evidence=policy_evidence(pairs), tab="writing", action="核对重复章节并重写或说明其必要性"))
    if ("G23" in configured_rules and inheritance_metrics.get("available")
            and float(inheritance_metrics.get("coverage") or 0) < float(inheritance_metrics.get("threshold") or 0.70)):
        issues.append(_issue(
            "confirm", "POLICY-G23",
            f"往期同题成稿可匹配 {inheritance_metrics.get('matchedLeaves', 0)}/{inheritance_metrics.get('totalLeaves', 0)} 节，低于项目阈值",
            "仅按节标题相似度寻找可继承候选；旧稿内容、项目事实和图片不自动变为已采纳正文，仍须人工校核。",
            evidence=f"阈值 {float(inheritance_metrics.get('threshold') or 0.70):.0%}；实际覆盖 {float(inheritance_metrics.get('coverage') or 0):.0%}",
            tab="materials", action="补充同题往期素材或按项目策略核对可继承覆盖",
        ))

    ruleset = RULESET_VERSION
    rule_results = build_rule_results(
        issues=issues, items=items, accepted=accepted, facts=rule_facts,
        numbering=numbering, metric_conflicts=metric_conflicts, old_residues=old_residues,
        response_gaps=response_gaps, vetoes=vetoes, active_assets=active_assets,
        numbers_checked=checked_numbers, ledger_count=ledger_count, traced_count=traced_count,
        media_metrics=media_metrics, media_ocr_pending=len(media_ocr_pending),
        render_readback=render_readback, render_pages=int(render_row.get("page_count") or 0) if render_row else 0,
        governance=governance_metrics,
    )
    # A stable canonical digest covers exactly the inputs that can change the
    # answer.  Changing any accepted sentence or mapping yields a new hash.
    hash_input = {
        "ruleset": ruleset,
        "stage": project["stage"],
        "baselineFixed": baseline_fixed,
        "outline": [
            [int(x["id"]), x["requirement_id"], x["accepted_version"],
             hashlib.sha256(str(x["accepted_content"] or "").encode()).hexdigest()]
            for x in items
        ],
        "requirements": [[int(r["id"]), r["status"], r["category"]] for r in requirements],
        "facts": sorted(
            [str(f.get("field") or ""), str(f.get("value") or ""), str(f.get("status") or ""),
             str(f.get("original_value") or "")]
            for f in rule_facts
        ),
        "sources": source_status,
        "assets": [
            [int(a["id"]), a.get("valid_until").isoformat() if a.get("valid_until") else None,
             hashlib.sha256(str(a.get("text_content") or "").encode()).hexdigest()]
            for a in active_assets
        ],
        "expiredAssets": expired_assets,
        "media": [
            [int(m["id"]), m.get("sha256"), m.get("kind"), bool(m.get("full_page")),
             bool(m.get("include_in_export")), bool(m.get("dark_allowed")), m.get("ocr_status"),
             hashlib.sha256(str(m.get("ocr_text") or "").encode()).hexdigest()]
            for m in active_media
        ],
        "numbersChecked": checked_numbers,
        "governance": governance_metrics,
        # EXPORT-MISSING reflects whether a delivery file already exists, not
        # the accepted content.  Exporting a signed draft resolves that
        # warning; it must not invalidate the very signature it just used or
        # change the fingerprint of an unchanged draft on the next check.
        "issues": [
            i["key"] for i in issues if i["code"] != "EXPORT-MISSING"
        ],
        "ruleResults": [[r["id"], r["status"], len(r["findings"])] for r in rule_results],
    }
    content_hash = hashlib.sha256(
        json.dumps(hash_input, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    metrics = {
        "requirements": len(technical),
        "requirementsMapped": len(technical) - len(unmapped),
        "requirementsAccepted": accepted_req,
        "sections": len(leaves),
        "sectionsAccepted": len(accepted),
        "numbersChecked": checked_numbers,
        "numbersFlagged": sum(len(e["tokens"]) for e in flagged_numbers),
        "assetCount": len(active_assets),
        "expiredAssets": expired_assets,
        "media": {**media_metrics, "ocrPending": len(media_ocr_pending),
                  "darkAllowed": len(media_dark_allowed),
                  "renderPageCount": int(render_row.get("page_count") or 0) if render_row else 0,
                  "renderImagePages": int(render_readback.get("imagePages") or 0),
                  "renderImageOccurrences": int(render_readback.get("imageOccurrences") or 0)},
        "commitments": ledger_count,
        "commitmentsTraced": traced_count,
        "commitmentsUntraced": ledger_count - traced_count,
        "placeholders": len(placeholders),
        "semanticReview": "not-proven-by-machine",
        "ruleResults": rule_results,
        "governance": governance_metrics,
        "ruleStatusCounts": {
            status: sum(1 for r in rule_results if r["status"] == status)
            for status in ("pass", "fail", "needs_human", "not_applicable", "error")
        },
        "rulesetScope": "v22 登记 35 项执行契约；仅自动部分可阻断，未实现/未定义不计通过。",
    }
    return content_hash, issues, metrics


def exports_exist(cur, project_id: int) -> bool:
    cur.execute("SELECT 1 FROM bp_exports WHERE project_id=%s LIMIT 1", (project_id,))
    return bool(cur.fetchone())


def run_checks(project_id: int):
    """Return the latest check run for the current content, creating one if needed."""
    with transaction() as conn:
        with conn.cursor() as cur:
            content_hash, issues, metrics = _evaluate(cur, project_id)
            cur.execute(
                "SELECT * FROM bp_check_runs WHERE project_id=%s AND content_hash=%s "
                "AND ruleset_version=%s ORDER BY id DESC LIMIT 1",
                (project_id, content_hash, RULESET_VERSION),
            )
            existing = cur.fetchone()
            if existing:
                loaded = _load_issues(existing)
                # Render readback changes G27's metrics but is derived review
                # evidence, not accepted bid content.  Do not fold it into the
                # signature-bound contentHash; instead refresh this same run
                # when the freshly evaluated metrics differ.  Updating in place
                # matters: creating a new run for the same content hash lost
                # every prior human acknowledgement and made Delivery report
                # "20 new confirmations" immediately after a signed render.
                if loaded.get("metrics") != metrics:
                    old_issues = {i.get("key"): i for i in loaded.get("issues", [])}
                    for fresh in issues:
                        prior = old_issues.get(fresh.get("key"))
                        if (
                            prior
                            and prior.get("status") == "acknowledged"
                            and fresh.get("severity") != "blocker"
                            and all(
                                prior.get(field) == fresh.get(field)
                                for field in ("code", "severity", "title", "detail", "evidence", "location")
                            )
                        ):
                            for field in (
                                "status", "acknowledgedBy", "acknowledgedAt", "acknowledgementNote",
                            ):
                                if field in prior:
                                    fresh[field] = prior[field]
                    blocker = sum(1 for i in issues if i["severity"] == "blocker")
                    confirm = sum(1 for i in issues if i["severity"] == "confirm")
                    warning = sum(1 for i in issues if i["severity"] == "warning")
                    cur.execute(
                        "UPDATE bp_check_runs SET issues_json=%s, blocker_count=%s, "
                        "confirm_count=%s, warning_count=%s, metrics_json=%s WHERE id=%s",
                        (
                            json.dumps(issues, ensure_ascii=False),
                            blocker, confirm, warning,
                            json.dumps(metrics, ensure_ascii=False),
                            existing["id"],
                        ),
                    )
                    row = dict(existing)
                    row.update(
                        issues_json=json.dumps(issues, ensure_ascii=False),
                        blocker_count=blocker, confirm_count=confirm, warning_count=warning,
                        metrics_json=json.dumps(metrics, ensure_ascii=False),
                    )
                    # Material-sharing and other content events can be newer
                    # than the stored check while yielding the same canonical
                    # content hash. Seal that confirmed hit with a checks_run
                    # marker; otherwise every /checks request would recompute
                    # the full evaluation and never satisfy the cache predicate.
                    event(conn, project_id, "checks_run",
                          "机检结果已复核：内容指纹未变，复用当前检查快照")
                    return _load_issues(row)
                else:
                    # EXPORT-MISSING is deliberately outside the content
                    # fingerprint, so the same check run may be reused after a
                    # delivery file is created.  Refresh that process warning
                    # instead of serving the stale pre-export snapshot.
                    if exports_exist(cur, project_id) and any(
                        i["code"] == "EXPORT-MISSING" for i in loaded["issues"]
                    ):
                        loaded["issues"] = [
                            i for i in loaded["issues"] if i["code"] != "EXPORT-MISSING"
                        ]
                        loaded["warningCount"] = sum(
                            1 for i in loaded["issues"] if i["severity"] == "warning"
                        )
                        cur.execute(
                            "UPDATE bp_check_runs SET issues_json=%s, warning_count=%s WHERE id=%s",
                            (
                                json.dumps(loaded["issues"], ensure_ascii=False),
                                loaded["warningCount"],
                                existing["id"],
                            ),
                        )
                    event(conn, project_id, "checks_run",
                          "机检结果已复核：内容指纹未变，复用当前检查快照")
                    return loaded
            blocker = sum(1 for i in issues if i["severity"] == "blocker")
            confirm = sum(1 for i in issues if i["severity"] == "confirm")
            warning = sum(1 for i in issues if i["severity"] == "warning")
            cur.execute(
                "INSERT INTO bp_check_runs(project_id,ruleset_version,content_hash,issues_json,"
                "blocker_count,confirm_count,warning_count,metrics_json,created_at) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (project_id, RULESET_VERSION, content_hash,
                 json.dumps(issues, ensure_ascii=False), blocker, confirm, warning,
                 json.dumps(metrics, ensure_ascii=False), utcnow()),
            )
            check_id = cur.lastrowid
            event(conn, project_id, "checks_run",
                  f"机检完成：阻断 {blocker}、需确认 {confirm}、提醒 {warning}")
            cur.execute("SELECT * FROM bp_check_runs WHERE id=%s", (check_id,))
            return _load_issues(cur.fetchone())


# Events which do not alter the inputs (or output) of the check engine.  A
# check run is reusable until one of the remaining events lands after it.
# This is intentionally conservative: a newly introduced content event is
# treated as a change and recomputes the run once, instead of risking stale
# blockers/confirmations.
_NON_CONTENT_EVENTS = (
    "checks_run", "check_issue_acknowledged", "job_queued", "job_started",
    "job_progress", "job_succeeded", "job_failed", "job_cancelled",
    "model_call_started", "model_call_finished", "export_created",
    "export_rendered", "render_completed", "render_failed", "export_deleted",
    "signoff_created", "signoff_revoked",
)


def _check_is_stale(cur, project_id: int) -> bool:
    """Whether accepted/material content changed after the latest check."""
    placeholders = ",".join(["%s"] * len(_NON_CONTENT_EVENTS))
    cur.execute(
        f"SELECT MAX(id) AS event_id FROM bp_events WHERE project_id=%s "
        f"AND event_type NOT IN ({placeholders})",
        (project_id, *_NON_CONTENT_EVENTS),
    )
    latest_change = int((cur.fetchone() or {}).get("event_id") or 0)
    cur.execute(
        "SELECT MAX(id) AS event_id FROM bp_events WHERE project_id=%s AND event_type='checks_run'",
        (project_id,),
    )
    latest_check = int((cur.fetchone() or {}).get("event_id") or 0)
    return latest_change > latest_check


def _refresh_export_warning(cur, project_id: int, loaded: dict, run_id: int) -> dict:
    if not exports_exist(cur, project_id):
        return loaded
    issues = loaded.get("issues", [])
    if not any(i.get("code") == "EXPORT-MISSING" for i in issues):
        return loaded
    issues = [i for i in issues if i.get("code") != "EXPORT-MISSING"]
    loaded["issues"] = issues
    loaded["warningCount"] = sum(1 for i in issues if i.get("severity") == "warning")
    cur.execute(
        "UPDATE bp_check_runs SET issues_json=%s, warning_count=%s WHERE id=%s",
        (json.dumps(issues, ensure_ascii=False), loaded["warningCount"], run_id),
    )
    return loaded


def run_checks_if_stale(project_id: int):
    """Reuse the signed snapshot while nothing has changed; otherwise rebuild.

    The expensive rule/governance evaluation is skipped only when the latest
    run for this ruleset exists and no content-changing event happened after
    that run.  Explicit ``refresh=1`` actions still call :func:`run_checks`.
    """
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM bp_check_runs WHERE project_id=%s AND ruleset_version=%s "
                "ORDER BY id DESC LIMIT 1",
                (project_id, RULESET_VERSION),
            )
            existing = cur.fetchone()
            if existing and not _check_is_stale(cur, project_id):
                loaded = _load_issues(existing)
                # Exporting is a delivery event outside the content fingerprint.
                loaded = _refresh_export_warning(cur, project_id, loaded, existing["id"])
                return loaded
    return run_checks(project_id)


def acknowledge_issue(check_id: int, issue_key: str, actor: str, note: str = ""):
    actor = str(actor or "").strip()[:120]
    if len(actor) < 2:
        raise ValueError("请填写确认人姓名（至少 2 个字符）")
    note = str(note or "").strip()[:2000]
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_check_runs WHERE id=%s", (check_id,))
            row = cur.fetchone()
            if not row:
                raise LookupError("检查记录不存在")
            issues = json.loads(row["issues_json"] or "[]")
            target = next((i for i in issues if i["key"] == issue_key), None)
            if not target:
                raise LookupError("问题项不存在或检查结果已更新")
            if target["severity"] == "blocker":
                raise ValueError("阻断项不能通过人工确认跳过；请修复正文或来源后重新检查")
            target["status"] = "acknowledged"
            target["acknowledgedBy"] = actor
            target["acknowledgedAt"] = iso(utcnow())
            target["acknowledgementNote"] = note
            cur.execute(
                "UPDATE bp_check_runs SET issues_json=%s WHERE id=%s",
                (json.dumps(issues, ensure_ascii=False), check_id),
            )
            event(conn, row["project_id"], "check_issue_acknowledged",
                  f"人工确认问题 {target['code']}：{target['title']}")
            row["issues_json"] = json.dumps(issues, ensure_ascii=False)
            return _load_issues(row)


def acknowledge_issues(check_id: int, keys, actor: str, note: str = ""):
    """Acknowledge several confirmation/warning items in one audited action.

    Blockers can never be skipped.  ``keys=None`` means all currently
    unacknowledged non-blocker items; an explicit list lets the UI submit its
    current selection.  The acknowledgement fields remain per issue so that
    later signatures and audit logs can trace exactly who accepted what.
    """
    actor = str(actor or "").strip()[:120]
    if len(actor) < 2:
        raise ValueError("请填写确认人姓名（至少 2 个字符）")
    note = str(note or "").strip()[:2000]
    wanted = None if keys is None else {str(key) for key in keys if str(key)}
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_check_runs WHERE id=%s", (check_id,))
            row = cur.fetchone()
            if not row:
                raise LookupError("检查记录不存在")
            issues = json.loads(row["issues_json"] or "[]")
            if wanted is not None:
                by_key = {issue["key"]: issue for issue in issues}
                missing = [key for key in wanted if key not in by_key]
                if missing:
                    raise LookupError("部分问题项不存在或检查结果已更新，请重新加载后重试")
                protected = [key for key in wanted if by_key[key].get("severity") == "blocker"]
                if protected:
                    raise ValueError("所选问题包含阻断项，阻断项必须先修复，不能人工确认跳过")
            targets = [
                issue for issue in issues
                if issue.get("severity") != "blocker" and (wanted is None or issue.get("key") in wanted)
            ]
            if not targets:
                raise ValueError("当前没有可确认的非阻断问题")
            now = iso(utcnow())
            for target in targets:
                target["status"] = "acknowledged"
                target["acknowledgedBy"] = actor
                target["acknowledgedAt"] = now
                target["acknowledgementNote"] = note
            cur.execute(
                "UPDATE bp_check_runs SET issues_json=%s WHERE id=%s",
                (json.dumps(issues, ensure_ascii=False), check_id),
            )
            event(
                conn, row["project_id"], "check_issue_acknowledged",
                f"人工确认 {len(targets)} 项非阻断问题",
            )
            row["issues_json"] = json.dumps(issues, ensure_ascii=False)
            return _load_issues(row)


class SignoffBlocked(Exception):
    status = 409


def _check_blockers(run) -> list[dict]:
    return [i for i in run["issues"] if i["severity"] == "blocker"]


def create_signoff(project_id: int, body: dict):
    signer = str(body.get("signer") or "").strip()[:120]
    if len(signer) < 2:
        raise ValueError("请填写签认人姓名（至少 2 个字符）")
    mode = str(body.get("mode") or "self_review")
    if mode not in {"self_review", "independent"}:
        raise ValueError("签认模式只支持自审或独立复核")
    if body.get("attest") is not True:
        raise ValueError("请先确认签认声明")
    note = str(body.get("note") or "").strip()[:4000]
    run = run_checks(project_id)
    blockers = _check_blockers(run)
    if blockers:
        raise SignoffBlocked(
            "当前检查仍有阻断项，不能签认：" + "；".join(b["title"] for b in blockers[:4])
        )
    open_cautions = [
        i for i in run["issues"]
        if i["severity"] == "confirm" and i.get("status") != "acknowledged"
    ]
    if open_cautions:
        raise SignoffBlocked(
            "当前检查仍有需人工确认项，请逐项确认后再签认："
            + "；".join(i["title"] for i in open_cautions[:4])
        )
    with transaction() as conn:
        with conn.cursor() as cur:
            # Recompute inside the same transaction so a concurrent accepted
            # edit cannot be signed under the previous check hash.
            content_hash, issues, _metrics = _evaluate(cur, project_id)
            if content_hash != run["contentHash"]:
                raise SignoffBlocked("正文或检查依据已变化，请重新检查后再签认")
            cur.execute(
                "SELECT * FROM bp_check_runs WHERE id=%s FOR UPDATE",
                (run["id"],),
            )
            fresh_run = cur.fetchone()
            if not fresh_run or fresh_run["content_hash"] != content_hash:
                raise SignoffBlocked("检查结果已更新，请重新检查后再签认")
            fresh_issues = json.loads(fresh_run["issues_json"] or "[]")
            if any(i["severity"] == "blocker" for i in fresh_issues):
                raise SignoffBlocked("当前检查仍有阻断项，不能签认")
            if any(
                i["severity"] == "confirm" and i.get("status") != "acknowledged"
                for i in fresh_issues
            ):
                raise SignoffBlocked("当前检查仍有需人工确认项，请逐项确认后再签认")
            cur.execute(
                "SELECT * FROM bp_signoffs WHERE project_id=%s AND content_hash=%s "
                "AND revoked_at IS NULL ORDER BY id DESC LIMIT 1",
                (project_id, content_hash),
            )
            existing = cur.fetchone()
            if existing:
                return existing
            statement = (
                "本人已核对技术响应正文、来源和机检未通过项；"
                "本记录是系统内签认，不是电子签章或对技术方案真实性的外部证明。"
            )
            cur.execute(
                "INSERT INTO bp_signoffs(project_id,check_id,content_hash,signer,mode,"
                "statement,note,signed_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
                (project_id, run["id"], content_hash, signer, mode, statement, note, utcnow()),
            )
            signoff_id = cur.lastrowid
            event(conn, project_id, "signoff_created",
                  f"已记录候选签认：{signer}（{'自审' if mode == 'self_review' else '独立复核'}）")
            cur.execute("SELECT * FROM bp_signoffs WHERE id=%s", (signoff_id,))
            row = cur.fetchone()
    return _signoff_json(row)


def _signoff_json(row):
    result = dict(row)
    result["projectId"] = result.pop("project_id")
    result["checkId"] = result.pop("check_id")
    result["contentHash"] = result.pop("content_hash")
    result["signedAt"] = iso(result.pop("signed_at"))
    result["revokedAt"] = iso(result.pop("revoked_at"))
    result["modeLabel"] = "自审" if result.get("mode") == "self_review" else "独立复核"
    return result


def list_signoffs(project_id: int):
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM bp_signoffs WHERE project_id=%s ORDER BY id DESC",
                (project_id,),
            )
            return [_signoff_json(r) for r in cur.fetchall()]


def latest_current_signoff(project_id: int, content_hash: str):
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM bp_signoffs WHERE project_id=%s AND content_hash=%s "
                "AND revoked_at IS NULL ORDER BY id DESC LIMIT 1",
                (project_id, content_hash),
            )
            row = cur.fetchone()
            return _signoff_json(row) if row else None


def revoke_signoff(signoff_id: int):
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_signoffs WHERE id=%s", (signoff_id,))
            row = cur.fetchone()
            if not row:
                raise LookupError("签认记录不存在")
            if not row["revoked_at"]:
                cur.execute("UPDATE bp_signoffs SET revoked_at=%s WHERE id=%s", (utcnow(), signoff_id))
                event(conn, row["project_id"], "signoff_revoked", f"签认 #{signoff_id} 已撤回；原记录保留")
                cur.execute("SELECT * FROM bp_signoffs WHERE id=%s", (signoff_id,))
                row = cur.fetchone()
            return _signoff_json(row)
