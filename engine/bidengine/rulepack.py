"""Versioned execution contract for the service-bid v22 final gates.

The contract reports what the current build can actually prove.  A rule is never
"passed" just because it was not evaluated.  Unimplemented or undefined gates
stay visible as ``error`` / ``not_applicable`` and are not converted into green
states or into human sign-off acknowledgements.
"""
from __future__ import annotations

import re
from collections import Counter

from .patterns import FACT_PATTERNS


RULESET_VERSION = "service-core-2026.12-m7"

# status -> short label used in API/UI.  The five allowed result states come
# from docs/02-数据与生成契约.md §7.2.
STATUS_LABELS = {
    "pass": "通过",
    "fail": "未通过",
    "needs_human": "待人工判断",
    "not_applicable": "不适用",
    "error": "未执行/规则未定义",
}

# mode explains who can decide the gate; implementation explains whether this
# build has any executable coverage for it.
DEFINITIONS = (
    {"id": "G1", "title": "结构门", "mode": "mixed", "implementation": "partial", "note": "已接入结构阻断与 G12 编号检查；模板节点和评分落点唯一性尚未结构化。"},
    {"id": "G2", "title": "证据门", "mode": "mixed", "implementation": "partial", "note": "仅做了字面来源锚定和数字存在性，不证明三证、在职、周期或语义充分。"},
    {"id": "G3", "title": "一致性门", "mode": "mixed", "implementation": "partial", "note": "新增项目事实的显式口径比对；不覆盖未带标签的语义冲突和报价。"},
    {"id": "G4", "title": "合规门", "mode": "mixed", "implementation": "partial", "note": "支持生成暗标脱敏稿、清空文档属性和按人工允许清单过滤影像；不执行电子签章、平台上传或扫描件可视标志自动识别。"},
    {"id": "G5", "title": "文字门", "mode": "mixed", "implementation": "partial", "note": "支持来源可追溯的项目必含/禁用词表和仅技术类/标题范围；不计算专有名词密度，不替代语义审查。"},
    {"id": "G6", "title": "反雷同门", "mode": "mixed", "implementation": "partial", "note": "可对本系统已采纳章节做字符三元组近重复检测；不采集设备/IP/制作机器，也不查询外部雷同库。"},
    {"id": "G7", "title": "递交门", "mode": "not_applicable", "implementation": "out_of_scope", "note": "本系统不登录招标平台、不签章、不上传、不保存平台回执。"},
    {"id": "G8", "title": "自检门", "mode": "manual", "implementation": "partial", "note": "抽取到的否决风险必须人工逐项复核；不自动判定法律/商务满足。"},
    {"id": "G9", "title": "G9（v17 前置门）", "mode": "undefined", "implementation": "undefined", "note": "所读 v22 提示词未给出定义，不能判定通过。"},
    {"id": "G10", "title": "G10（v17 前置门）", "mode": "undefined", "implementation": "undefined", "note": "所读 v22 提示词未给出定义，不能判定通过。"},
    {"id": "G11", "title": "应答覆盖", "mode": "mixed", "implementation": "partial", "note": "新增映射章节的应答标记存在性；不解析紧邻原文块或标段计数。"},
    {"id": "G12", "title": "编号连续", "mode": "automatic", "implementation": "implemented", "note": "机器检查一级章连续、同级不重号、子编号由父号派生。"},
    {"id": "G13", "title": "凭证清点", "mode": "mixed", "implementation": "partial", "note": "已联结影像证据台账、导出范围、OCR 状态和实际文件存在性；仍不把 OCR 成功当作证照真实或完整。"},
    {"id": "G14", "title": "结构标杆核销", "mode": "mixed", "implementation": "partial", "note": "可按项目策略或已启用模板的可见目录标题核销标准节名；不保证未录入的模板格式、封面字段与视觉版式完全一致。"},
    {"id": "G15", "title": "旧值残留", "mode": "mixed", "implementation": "partial", "note": "只全文反查已裁决驳回或修订前的底册事实值，不是通用旧项目词典。"},
    {"id": "G16", "title": "数字自洽", "mode": "mixed", "implementation": "partial", "note": "只比对带字段标签的显式写法；不把无标签段落伪装成语义理解。"},
    {"id": "G17", "title": "评分原名节名", "mode": "mixed", "implementation": "partial", "note": "支持项目评分要素/别名与固定目录标题比对、命中率门槛和未落点清单；评分表语义拆项仍需人工确认。"},
    {"id": "G18", "title": "凭证图片占比", "mode": "mixed", "implementation": "partial", "note": "已按登记类型区分资格证明类影像与方案图示，输出凭证占比；具体要求阈值仍按项目文件人工判断。"},
    {"id": "G19", "title": "应答四要素", "mode": "mixed", "implementation": "partial", "note": "可运行项目配置的线索词覆盖、字数和段内结构检查；线索命中不等于责任人真实/内容充分，只有显式启用后才阻断。"},
    {"id": "G20", "title": "评分节字数/表数", "mode": "mixed", "implementation": "partial", "note": "按项目策略阈值检查已采纳的评分命中原名节正文字数、内容表数量，支持核心要素单独下限；不硬编码示例阈值，不评价表文质量。"},
    {"id": "G21", "title": "G21（v22 清单未见定义）", "mode": "undefined", "implementation": "undefined", "note": "本轮清单未见定义，不能判定通过。"},
    {"id": "G22", "title": "不接受材料不生成附件", "mode": "mixed", "implementation": "partial", "note": "停用或未纳入导出的影像不会进入附件；图片勾选纳入后才进入导出，其他交付物清单仍须人工核对。"},
    {"id": "G23", "title": "同题素材库继承", "mode": "manual", "implementation": "partial", "note": "可登记往期同题成稿，按节名匹配生成续用候选并计算节级候选/采纳率；不自动复制旧稿图片，候选仍须人工采纳。"},
    {"id": "G24", "title": "骨架对齐", "mode": "mixed", "implementation": "partial", "note": "支持项目策略或启用模板目录的二级节名、缺项、额外项和顺序比对；不保证复杂模板全部 Word 格式/封面字段原样复刻。"},
    {"id": "G25", "title": "层级深度", "mode": "mixed", "implementation": "partial", "note": "正文导出支持 Markdown 1–5 级标题映射到 Word 3–6 级（章节本身为 2 级），并支持 1–6 级目录域；目录结构仍主要为一级/二级。"},
    {"id": "G26", "title": "评分章字表数", "mode": "mixed", "implementation": "partial", "note": "按评分要素命中的已采纳叶节汇总到根章，检查项目配置的字数和内容表下限；当前不单独统计图片数。"},
    {"id": "G27", "title": "图片与页数", "mode": "mixed", "implementation": "partial", "note": "PDF 回读记录真实页数、含图页数、嵌入图次数和整页凭证登记；不把 OCR 图片视为已证明评审阈值。"},
    {"id": "G28", "title": "证号回填", "mode": "manual", "implementation": "partial", "note": "可检查人员六字段、证号在企业素材原文和已采纳正文中的字面回填及证书转交附件措辞；不验证发证机关真实性或证书有效期。"},
    {"id": "G29", "title": "业绩全量与逐票汇算", "mode": "manual", "implementation": "partial", "note": "可逐票汇总结构化合同/发票金额、结算率、合同数策略与超合同额；发票真实性、付款事实与发票查验仍需人工。"},
    {"id": "G30", "title": "方向化对比", "mode": "manual", "implementation": "partial", "note": "可按结构化合同的方向、规范书对应条款生成方向化比较表Markdown并检查字段完整性；方向划分与条款匹配需人工确认。"},
    {"id": "G31", "title": "软著/专利/产品逐项", "mode": "manual", "implementation": "partial", "note": "可登记软著、专利、产品逐项结构并检查命名章节、原始素材和启用截图/证书页关联；不判断权属、产品归属或证据画面内容。"},
    {"id": "G32", "title": "8.1 紧凑响应", "mode": "mixed", "implementation": "partial", "note": "可按项目策略检查指定紧凑响应节的采纳状态和正文字数上限；原表样式/章节页数上限仍由人工核对。"},
    {"id": "G33", "title": "短条目不扩写", "mode": "mixed", "implementation": "partial", "note": "对采购要求字面含“如有/若有/如涉及/如需”等信号的映射节检查项目配置的字数上限；条款写法选择和偏差表仍须人工。"},
    {"id": "G34", "title": "目录洁净", "mode": "mixed", "implementation": "partial", "note": "支持项目白名单/允许来源/二级节数量上限检查；不自动校验模板封面字段或判断自造章节的实质必要性。"},
    {"id": "G35", "title": "机检先行", "mode": "mixed", "implementation": "partial", "note": "签认、导出和渲染前强制运行服务端规则并记录阻断；当前没有独立命令行复核工具、独立退出码或自检表一比一核对。"},
)

RULE_IDS = [d["id"] for d in DEFINITIONS]

STRUCTURAL_CODES = {
    "SRC-EMPTY", "SRC-FAIL", "BASELINE-UNFIXED", "REQ-EMPTY", "OUTLINE-EMPTY",
    "OUTLINE-UNFIXED", "OUTLINE-NO-LEAF", "COVERAGE-GAP", "CHAPTER-TODO",
}

RESPONSE_MARKER_RE = re.compile(
    r"完全(?:理解并)?(?:响应|满足)|(?:响应|应答|回复)\s*[：:]|"
    r"我方[^。；\n]{0,18}(?:响应|应答|承诺)|承诺(?:满足|响应|完全|为|[：:])"
)


def _fact_norm(value) -> str:
    text = re.sub(r"[\s，,。；;：:、“”‘’\"'（）()《》【】\[\]<>]+", "", str(value or ""))
    return text.replace("％", "%")


def _value_norm(field: str, value) -> str:
    text = _fact_norm(value)
    if field == "budget":
        text = re.sub(r"^(?:人民币|RMB|￥|¥)+", "", text, flags=re.I)
        text = re.sub(r"整$|（含税）$|\(含税\)$", "", text)
    return text


def _values_equivalent(field: str, candidate: str, allowed: list[str]) -> bool:
    cand = _value_norm(field, candidate)
    for value in allowed:
        known = _value_norm(field, value)
        if not cand or not known:
            continue
        if cand == known or cand.startswith(known) or known.startswith(cand):
            return True
        if field in {"budget", "servicePeriod"}:
            # "120 万元（含税）" / "12 个月" compare by the quantity token.
            cand_quantities = tuple(re.findall(r"\d+(?:\.\d+)?(?:个?工作日|个月|小时|分钟|年|天|周|次|人|名|项|万元|元|%|台|套|份|页)", cand))
            known_quantities = tuple(re.findall(r"\d+(?:\.\d+)?(?:个?工作日|个月|小时|分钟|年|天|周|次|人|名|项|万元|元|%|台|套|份|页)", known))
            if cand_quantities and known_quantities and cand_quantities == known_quantities:
                return True
    return False


def numbering_findings(items: list[dict]) -> list[dict]:
    """Return deterministic G12 findings (empty means the visible tree is well formed)."""
    findings: list[dict] = []
    by_id = {int(x["id"]): x for x in items if x.get("id") is not None}
    root_sequence = 0
    for node in items:
        if node.get("parent_id") in (None, 0):
            root_sequence += 1
            expected = str(root_sequence)
            if str(node.get("code") or "") != expected:
                findings.append({"location": node.get("code") or f"item:{node.get('id')}", "expected": expected,
                                 "actual": str(node.get("code") or ""), "message": "一级章编号必须从 1 起连续"})
    children: dict[int, list[dict]] = {}
    for node in items:
        pid = node.get("parent_id")
        if pid not in (None, 0):
            children.setdefault(int(pid), []).append(node)
    for parent in items:
        pid = parent.get("id")
        if pid is None:
            continue
        for idx, child in enumerate(sorted(children.get(int(pid), []), key=lambda x: (int(x.get("order_index") or 0), int(x.get("id") or 0))), start=1):
            expected = f"{parent.get('code')}.{idx}"
            if str(child.get("code") or "") != expected:
                findings.append({"location": child.get("code") or f"item:{child.get('id')}", "expected": expected,
                                 "actual": str(child.get("code") or ""), "message": "子章节编号必须由父号与同级连续序号组成"})
            try:
                if int(child.get("level") or 0) != int(parent.get("level") or 0) + 1:
                    findings.append({"location": child.get("code") or f"item:{child.get('id')}", "expected": str(int(parent.get("level") or 0) + 1),
                                     "actual": str(child.get("level") or ""), "message": "目录层级不连续"})
            except (TypeError, ValueError):
                pass
    seen: dict[str, dict] = {}
    for node in items:
        code = str(node.get("code") or "")
        if code in seen:
            findings.append({"location": code, "expected": "唯一编号", "actual": code, "message": "同级或跨级出现重复编号"})
        seen[code] = node
    for node in items:
        pid = node.get("parent_id")
        if pid not in (None, 0) and int(pid) not in by_id:
            findings.append({"location": node.get("code") or f"item:{node.get('id')}", "expected": "已有父节点", "actual": str(pid),
                             "message": "子节点的父级不存在"})
    return findings


def confirmed_facts(facts: list[dict]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for fact in facts:
        if fact.get("status") == "confirmed" and fact.get("value"):
            grouped.setdefault(str(fact.get("field") or ""), []).append(str(fact["value"]))
    for field in grouped:
        grouped[field] = list(dict.fromkeys(grouped[field]))
    return grouped


def fact_conflict_findings(accepted: list[dict], facts: list[dict]) -> list[dict]:
    """G16: explicit, labelled fact claims must agree with the confirmed baseline."""
    grouped = confirmed_facts(facts)
    findings: list[dict] = []
    for leaf in accepted:
        content = str(leaf.get("accepted_content") or "")
        location = leaf.get("code") or f"section:{leaf.get('id')}"
        seen: set[tuple[str, str]] = set()
        for field, label, pattern in FACT_PATTERNS:
            allowed = grouped.get(field) or []
            if not allowed:
                continue
            for match in pattern.finditer(content):
                raw = str(match.group(1) or "").strip(" \t\r\n：:，,。；;")
                norm = _value_norm(field, raw)
                if len(norm) < 2 or _values_equivalent(field, raw, allowed):
                    continue
                key = (field, norm)
                if key in seen:
                    continue
                seen.add(key)
                findings.append({"location": location, "field": field, "label": label, "value": raw[:160],
                                 "allowed": allowed, "message": f"{label}与已确认底册不一致"})
    return findings


def old_value_residues(accepted: list[dict], facts: list[dict]) -> list[dict]:
    """G15: scan for values of rejected or pre-correction facts.

    This is deliberately narrower than a general old-project dictionary: only
    explicitly adjudicated values are called old here.  The limitation is
    stated in the rule result.
    """
    grouped = confirmed_facts(facts)
    old_by_field: dict[str, list[tuple[str, str]]] = {}
    for fact in facts:
        field = str(fact.get("field") or "")
        allowed = grouped.get(field) or []
        candidates: list[tuple[str, str]] = []
        if fact.get("status") == "dismissed" and fact.get("value"):
            candidates.append((str(fact["value"]), "已驳回"))
        if fact.get("original_value") and fact.get("original_value") != fact.get("value"):
            candidates.append((str(fact["original_value"]), "已修订前值"))
        for value, kind in candidates:
            norm = _value_norm(field, value)
            if len(norm) < 2:
                continue
            # A rejected short string that is merely part of the accepted value
            # is not evidence of a stale statement (e.g. old owner "某公司" vs
            # accepted "某公司运维服务项目").
            if any(norm in _value_norm(field, a) for a in allowed):
                continue
            old_by_field.setdefault(field, [])
            item = (norm, kind)
            if item not in old_by_field[field]:
                old_by_field[field].append(item)
    findings: list[dict] = []
    for leaf in accepted:
        content = _fact_norm(leaf.get("accepted_content") or "")
        location = leaf.get("code") or f"section:{leaf.get('id')}"
        for field, values in old_by_field.items():
            for norm, kind in values:
                if norm in content:
                    findings.append({"location": location, "field": field, "value": norm[:160], "kind": kind,
                                     "message": f"出现{kind}的旧值/被驳回值，必须确认并清理"})
    return findings


def response_missing(accepted: list[dict]) -> list[dict]:
    """G11 partial: mapped adopted chapters must contain a response marker."""
    findings: list[dict] = []
    for leaf in accepted:
        if not leaf.get("requirement_id"):
            continue
        content = str(leaf.get("accepted_content") or "")
        if not RESPONSE_MARKER_RE.search(content):
            findings.append({"location": leaf.get("code") or f"section:{leaf.get('id')}",
                             "message": "映射了技术要求的已采纳章节未检出响应/应答/承诺标记"})
    return findings


def _count_summary(issues: list[dict], codes: set[str]) -> list[str]:
    return [i["code"] for i in issues if i.get("code") in codes]


def build_rule_results(
    *, issues: list[dict], items: list[dict], accepted: list[dict], facts: list[dict],
    numbering: list[dict], metric_conflicts: list[dict], old_residues: list[dict],
    response_gaps: list[dict], vetoes: list[dict], active_assets: list[dict],
    numbers_checked: int = 0, ledger_count: int = 0, traced_count: int = 0,
    media_metrics: dict | None = None, media_ocr_pending: int = 0,
    render_readback: dict | None = None, render_pages: int = 0,
    governance: dict | None = None,
) -> list[dict]:
    media_metrics = media_metrics or {}
    render_readback = render_readback or {}
    gov = governance or {}
    gov_policy = gov.get("policy") or {}
    configured_rule = lambda rid: bool(gov_policy.get(rid))  # noqa: E731
    issue_codes = Counter(i.get("code") for i in issues)
    has = lambda *codes: any(issue_codes.get(c) for c in codes)  # noqa: E731
    results: list[dict] = []
    for d in DEFINITIONS:
        rid, impl, mode = d["id"], d["implementation"], d["mode"]
        findings: list[dict] = []
        summary = d["note"]
        if impl == "out_of_scope":
            status = "not_applicable"
            summary = d["note"]
        elif impl == "undefined":
            status = "error"
            summary = d["note"]
        elif impl == "missing":
            status = "error"
            summary = "本轮未实现，未执行，不能视为通过。" + d["note"]
        elif rid == "G1":
            fail = any(issue_codes.get(c) for c in STRUCTURAL_CODES) or bool(numbering)
            status = "fail" if fail else "needs_human"
            summary = ("结构或编号存在未通过项。" if fail else "结构阻断与编号连续通过；模板节点、评分落点仍须人工核对。")
        elif rid == "G2":
            fail = has("SRC-EMPTY", "SRC-FAIL", "NUMBER-UNSOURCED", "PLACEHOLDER-OPEN")
            status = "fail" if fail else "needs_human"
            summary = (f"字面检查有未通过项；数字 {numbers_checked} 次、台账 {traced_count}/{ledger_count} 有字面标签。" if fail else
                       f"字面数字已查 {numbers_checked} 次，台账 {traced_count}/{ledger_count} 有字面标签；不等于凭证真实/充分。")
        elif rid == "G3":
            fail = bool(metric_conflicts)
            status = "fail" if fail else "needs_human"
            summary = (f"检出 {len(metric_conflicts)} 处显式事实写法与已确认底册不一致。" if fail else
                       "显式项目事实口径比对通过；无标签语义冲突、报价与跨章同义指标仍需人工。")
        elif rid == "G8":
            status = "needs_human"
            findings = [{"location": v.get("code") or f"req:{v.get('id')}", "title": v.get("title") or ""} for v in vetoes]
            summary = f"抽取到 {len(vetoes)} 条否决/风险条款，必须逐项人工判断；不代表已经满足或已经违规。"
        elif rid == "G11":
            fail = has("COVERAGE-GAP", "CHAPTER-TODO") or bool(response_gaps)
            status = "fail" if fail else "needs_human"
            findings = response_gaps
            summary = (f"覆盖/应答有未通过项（缺标记章节 {len(response_gaps)} 个）；结构覆盖不等于逐条完整应答。" if fail else
                       "技术要求→章节均已有已采纳内容且检出应答标记；原文块紧邻关系、偏差表与标段计数仍待人工。")
        elif rid == "G12":
            status = "fail" if numbering else "pass"
            findings = numbering
            summary = f"目录树 {len(items)} 个节点：一级章/子编号/重号/父级连续性检查通过。" if not numbering else f"发现 {len(numbering)} 处编号或层级问题。"
        elif rid == "G4":
            allowed = int(media_metrics.get("darkAllowed") or 0)
            summary = (f"暗标导出已实现：清空文档属性、页眉页脚/正文身份词自动脱敏，仅 {allowed} 份人工放行影像进入暗标附件；"
                       "签章、平台上传、扫描件上可视标志仍需人工，不声明自动合规通过。")
            status = "needs_human"
        elif rid == "G13":
            summary = (f"影像台账：活跃 {media_metrics.get('active', 0)}，凭证类 {media_metrics.get('evidence', 0)}，"
                       f"纳入导出 {media_metrics.get('exportable', 0)}，OCR 完成 {media_metrics.get('ocrDone', 0)}，"
                       f"OCR 待核 {media_ocr_pending}，缺失文件 {media_metrics.get('missingFiles', 0)}。"
                       "机器清点不等于证照真实性、有效期或授权链通过。")
            status = "error" if int(media_metrics.get("missingFiles") or 0) else "needs_human"
            findings = [{"message": f"{media_ocr_pending} 份导出影像未形成有效 OCR 文本"}] if media_ocr_pending else []
        elif rid == "G18":
            ev = int(media_metrics.get("evidence") or 0); di = int(media_metrics.get("diagrams") or 0)
            summary = (f"按当前影像台账分类，凭证类 {ev} 份 / 方案图示 {di} 份，凭证占全部影像 {round(100 * float(media_metrics.get('evidenceRatio') or 0), 1)}%；"
                       "具体占比是否满足采购要求仍须人工对照。") if ev or di else "尚未登记图片证据或方案图示，无法统计凭证图片占比；可上传证照/业绩/人员等图片后重算。"
            status = "needs_human"
        elif rid == "G22":
            inactive_excluded = media_ocr_pending
            summary = "导出器仅使用已登记、状态为启用且纳入导出的影像；停用/未纳入项不会生成附件。非图片交付物清单仍须人工核对。"
            status = "needs_human"
        elif rid == "G25":
            summary = "导出器支持正文 1–5 级标题→Word 3–6 级标题并生成 1–6 级目录域；当前目录生成器主要产出 1–2 级，深度阈值由项目规范人工确认。"
            status = "needs_human"
        elif rid == "G27":
            pages = int(render_pages or 0)
            summary = (f"最近 PDF 回读 {pages} 页，含图页 {int(render_readback.get('imagePages') or 0)}，嵌入图 {int(render_readback.get('imageOccurrences') or 0)} 次；"
                       "影像台账中整页凭证登记 " + str(int(media_metrics.get("fullPages") or 0)) + " 份。真实回读不校验图片清晰度或评审阈值。") if pages else "尚无 PDF 回读页数；可导出入选影像并执行渲染回读后查看页数/图片统计。"
            status = "needs_human"
        elif rid == "G6":
            g = gov.get("G6") or {}
            findings = list(g.get("pairs") or [])
            if configured_rule("G6") and findings:
                status = "fail"
                summary = (f"已采纳章节本系统内局部近重复 {len(findings)} 对（阈值 {g.get('threshold', 0.72)}；最高 {g.get('maxPairSimilarity', 0)}）；"
                           "只查内部三元组重合，不查外部雷同库、不采集设备/IP/制作机器。")
            elif g.get("checked"):
                status = "needs_human"
                summary = (f"已对 {g.get('checked', 0)} 个已采纳长章节做内部近重复检测：超过阈值 {len(findings)} 对，最高 {g.get('maxPairSimilarity', 0)}；"
                           "外部雷同与制作机器溯源未覆盖，需人工查重。")
            else:
                status = "needs_human"
                summary = "暂无足够长的已采纳章节可做内部近重复检测；外部雷同库、设备/IP/制作机器均未接入，不能声称通过反雷同。"
        elif rid == "G23":
            g = gov.get("G23") or {}
            findings = list(g.get("findings") or [])
            if not g.get("available"):
                status = "needs_human"
                summary = "尚未登记往期同题成稿；无法计算节级继承率。请在企业素材上传往期DOCX并选“往期同题成稿”。"
            else:
                coverage = float(g.get("coverage") or 0)
                threshold = float(g.get("threshold") or 0.70)
                adopted_ratio = (int(g.get("adoptedInherited") or 0) / int(g.get("totalLeaves") or 1))
                if coverage < threshold:
                    status = "fail"
                    summary = (f"往期同题成稿 {g.get('previousAssets', 0)} 份，按节名匹配可继承 {g.get('matchedLeaves', 0)}/{g.get('totalLeaves', 0)} 节"
                               f"（{coverage:.0%}），低于阈值 {threshold:.0%}；需补充同题素材或人工扩写。")
                elif adopted_ratio >= threshold:
                    status = "pass"
                    summary = (f"可匹配继承 {g.get('matchedLeaves', 0)}/{g.get('totalLeaves', 0)} 节（{coverage:.0%}），"
                               f"已人工采纳继承候选 {g.get('adoptedInherited', 0)} 节（{adopted_ratio:.0%}），达到阈值 {threshold:.0%}。")
                else:
                    status = "needs_human"
                    summary = (f"往期同题成稿可匹配 {g.get('matchedLeaves', 0)}/{g.get('totalLeaves', 0)} 节（{coverage:.0%}），"
                               f"已人工采纳继承候选 {g.get('adoptedInherited', 0)} 节（{adopted_ratio:.0%}），尚未达到阈值 {threshold:.0%}；须人工审阅采纳。"
                               "旧稿图片只计数、未自动复制。")
        elif rid == "G28":
            g = gov.get("G28") or {}
            findings = list(g.get("findings") or [])
            if not g.get("records"):
                status = "needs_human"
                summary = "尚未登记结构化人员证书记录；不能核对证号回填。"
            else:
                status = "fail" if findings else "pass"
                summary = (f"人员证书 {g.get('records', 0)} 项：六字段完整 {g.get('complete', 0)} 项，"
                           f"证号经素材原文回查 {g.get('sourceBacked', 0)} 项，已采纳正文回填 {g.get('inAcceptedText', 0)} 项，"
                           f"转交附件措辞 {g.get('placeholderSections', 0)} 节。仅字面核对，不认证证书真实有效。")
        elif rid == "G29":
            g = gov.get("G29") or {}
            findings = list(g.get("findings") or [])
            notes = list(g.get("notes") or [])
            if not g.get("contracts"):
                status = "needs_human"
                summary = "尚未登记结构化业绩合同与发票，不能做逐票汇算。"
            elif findings:
                status = "fail"
                summary = f"合同 {g.get('contracts', 0)} 项、发票 {g.get('invoices', 0)} 张；金额/字段/归属/上限问题 {len(findings)} 项。"
            elif notes:
                status = "needs_human"
                summary = f"合同 {g.get('contracts', 0)} 项、发票 {g.get('invoices', 0)} 张；算术校验通过，但 {len(notes)} 项合同尚无发票记录，不能当作已结算。"
            else:
                status = "pass"
                summary = (f"合同 {g.get('contracts', 0)} 项、发票 {g.get('invoices', 0)} 张已逐票汇算；合同额合计 {g.get('contractTotal', '0.00')} 元，"
                           "发票合计与结算率已计算。仅算术自洽，不证明合同/发票真实或已收款。")
        elif rid == "G30":
            g = gov.get("G30") or {}
            findings = list(g.get("findings") or [])
            if not g.get("rows"):
                status = "needs_human"
                summary = "尚无结构化合同，不能生成方向化对比表。"
            else:
                status = "fail" if findings else "pass"
                summary = (f"已按方向生成 {len(g.get('directions') or [])} 组、{len(g.get('rows') or [])} 项业绩对比表；"
                           f"字段完整性问题 {len(findings)} 项。方向与规范条款对应关系仍须人工核对。")
        elif rid == "G31":
            g = gov.get("G31") or {}
            findings = list(g.get("findings") or [])
            if not g.get("records"):
                status = "needs_human"
                summary = "尚未登记结构化软著/产品记录，不能逐项核对章节与配图。"
            else:
                status = "fail" if findings else "pass"
                summary = (f"软著/知识产权 {g.get('ip', 0)} 项、专利 {g.get('patent', 0)} 项、产品 {g.get('product', 0)} 项；已核对命名章节、有效素材和启用影像的关联，"
                           f"问题 {len(findings)} 项。不判断登记权属或截图内容真实性。")
        elif rid == "G15":
            fail = bool(old_residues)
            status = "fail" if fail else "needs_human"
            findings = old_residues
            summary = (f"检出 {len(old_residues)} 处已裁决旧值/被驳回值残留。" if fail else
                       "未检出已裁决驳回或修订前的底册旧值；未登记旧项目、旧人名和模板残留仍需人工。")
        elif rid == "G16":
            fail = bool(metric_conflicts)
            status = "fail" if fail else "needs_human"
            findings = metric_conflicts
            summary = (f"检出 {len(metric_conflicts)} 处带标签指标与已确认底册不一致。" if fail else
                       "带标签的项目名称/编号/采购人/期限/预算显式写法一致；无标签数字的语义同指标仍需人工。")
        elif rid == "G35":
            status = "needs_human"
            summary = f"签认/导出前强制运行服务端检查（当前阻断 {issue_codes.get('blocker', 0)} 项）；没有独立 P0/P4/P6 脚本、退出码或自检表一比一核对。"
        elif rid == "G5":
            g = gov.get("G5") or {}
            findings = list(g.get("findings") or [])
            if configured_rule("G5"):
                status = "fail" if findings else "pass"
                summary = (f"项目词表：必含 {g.get('required', 0)} 项、禁用 {g.get('forbidden', 0)} 项；检出 {len(findings)} 项。"
                           "仅按显式词表做字面检查，不计算专有名词密度，不替代语义审查。")
            else:
                status = "needs_human"
                summary = "未配置项目必含/禁用词表，文字语义与专有名词密度仍未由机器证明。"
        elif rid == "G14":
            g = gov.get("G14") or {}
            findings = list(g.get("findings") or [])
            if configured_rule("G14"):
                status = "fail" if findings else "pass"
                summary = f"项目策略标准节 {g.get('expected', 0)} 项，目录标题命中 {g.get('matched', 0)} 项；仅核对可见节名，不代表模板全部视觉格式已还原。"
            elif g.get("source") == "template" and g.get("expected"):
                status = "needs_human"
                summary = f"已从启用模板读取 {g.get('expected', 0)} 个标准标题，命中 {g.get('matched', 0)} 个；未配置项目策略，作为人工对照项，不自动阻断。"
            else:
                status = "needs_human"
                summary = "尚无项目标准节策略或启用模板目录，无法核销标准章节；模板未全部还原模板格式。"
        elif rid == "G17":
            g = gov.get("G17") or {}
            if configured_rule("G17") and g.get("elements"):
                findings = [{"name": row["name"], "message": "评分要素未在固定目录命中原名/别名节"}
                            for row in g.get("rows", []) if not row.get("code")]
                status = "fail" if g.get("ratio", 0) < g.get("threshold", 1.0) else "pass"
                summary = f"评分要素 {g.get('total', 0)} 项，固定目录命中 {g.get('matched', 0)} 项（{round(100 * float(g.get('ratio', 0)), 1)}%），项目阈值 {round(100 * float(g.get('threshold', 1.0)), 1)}%。"
            elif g.get("elements"):
                findings = [{"name": row["name"], "message": "评分要素未在固定目录命中原名/别名节"}
                            for row in g.get("rows", []) if not row.get("code")]
                status = "needs_human"
                summary = (f"从评分要求标题自动得到 {g.get('total', 0)} 个评分要素，命中 {g.get('matched', 0)} 个；"
                           "自动标题可能只是分类头或长句，需项目策略确认评分原名和别名后才可作为阻断依据。")
            else:
                status = "needs_human"
                summary = "未配置评分要素/别名，也未从评分要求得到可用原名节；评分内容是否覆盖仍须人工核对。"
        elif rid == "G19":
            g = gov.get("G19") or {}
            findings = list(g.get("findings") or [])
            if configured_rule("G19") and g.get("enforce"):
                status = "fail" if findings else "pass"
                summary = (f"对 {g.get('checked', 0)} 个已采纳应答节执行项目配置的线索/长度检查，不符合 {len(findings)} 项。"
                           "线索词命中只是文字线索，不能证明责任人、成果或后果真实充分。")
            else:
                status = "needs_human"
                summary = (f"已回答 {g.get('checked', 0)} 个技术映射节，其中 {g.get('sectionsMissingCue', 0)} 节未同时出现四类线索；"
                           "结构化线索不是语义质量结论，需项目策略显式启用 enforcement。")
        elif rid == "G20":
            g = gov.get("G20") or {}
            findings = list(g.get("findings") or [])
            if configured_rule("G20") and g.get("enabled"):
                if not (gov.get("G17") or {}).get("total"):
                    status = "needs_human"
                    summary = "已配置评分阈值但没有评分要素映射结果，未执行；请先固定评分原名与章节。"
                else:
                    status = "fail" if findings else "pass"
                    summary = f"按项目策略检查评分命中原名节的已采纳正文字数和内容表数，问题 {len(findings)} 项；不评价表格内容质量。"
            else:
                status = "needs_human"
                summary = "未配置项目评分节字数/内容表下限，未执行；不得用示例阈值硬编码判定。"
        elif rid == "G24":
            g = gov.get("G24") or {}
            findings = list(g.get("findings") or [])
            if configured_rule("G24"):
                status = "fail" if findings else "pass"
                summary = f"按项目二级节策略比对 {g.get('leaves', 0)} 个二级节，期望 {g.get('expected', 0)} 项；仅目录标题/顺序，不代表模板视觉或字段完全还原。"
            elif g.get("source") == "template" and g.get("expected"):
                status = "needs_human"
                summary = f"启用模板解析出 {g.get('expected', 0)} 个二级标题，与固定目录存在 {len(findings)} 处差异；未配置策略时仅供人工对标。"
            else:
                status = "needs_human"
                summary = "未配置二级节标准骨架，启用模板也未解析出二级标题，无法机器对齐。"
        elif rid == "G26":
            g = gov.get("G26") or {}
            findings = list(g.get("findings") or [])
            if configured_rule("G26") and g.get("enabled"):
                if not g.get("chapters"):
                    status = "needs_human"
                    summary = "已配置评分章级阈值但未命中评分章节，未执行。"
                else:
                    status = "fail" if findings else "pass"
                    summary = f"按评分要素命中叶节向上汇总到根章，检查 {len(g.get('chapters', []))} 个章；问题 {len(findings)} 项；当前不含独立图片数统计。"
            else:
                status = "needs_human"
                summary = "未配置评分章级字数/表数下限，无法判定评分章份量。"
        elif rid == "G32":
            g = gov.get("G32") or {}
            findings = list(g.get("findings") or [])
            if configured_rule("G32"):
                status = "fail" if findings else "pass"
                summary = f"按项目策略检查 {g.get('targets', 0)} 个紧凑响应目标的字句上限；问题 {len(findings)} 项。原表样式、章节页数上限仍须人工核对。"
            else:
                status = "needs_human"
                summary = "未配置紧凑响应目标/字数上限，未判断；原表样式与章节页数上限未自动核验。"
        elif rid == "G33":
            g = gov.get("G33") or {}
            findings = list(g.get("findings") or [])
            if configured_rule("G33"):
                if not g.get("candidates"):
                    status = "needs_human"
                    summary = f"已配置短条目字数上限 {g.get('maxChars')}，但未检出映射到“如有/若有/如涉及”要求的已采纳节，无法判定；条款写法选择和偏差表仍须人工。"
                else:
                    status = "fail" if findings else "pass"
                    summary = f"对 {g.get('candidates', 0)} 个“如有/若有/如涉及”映射节检查字数上限 {g.get('maxChars')}，超限 {len(findings)} 项；条款写法选择仍须人工。"
            else:
                status = "needs_human"
                summary = "未配置“如有”类短条目字数上限；不把模型生成的长文自动视为合规或不合规。"
        elif rid == "G34":
            g = gov.get("G34") or {}
            findings = list(g.get("findings") or [])
            if configured_rule("G34"):
                status = "fail" if findings else "pass"
                summary = f"按项目策略检查固定目录：{g.get('leafCount', 0)} 个二级节，白名单/允许来源/数量问题 {len(findings)} 项；不判断模板封面字段或自造章节实质必要性。"
            else:
                status = "needs_human"
                summary = f"目录当前 {g.get('leafCount', len([x for x in items if x.get('level') == 2]))} 个二级节；未配置白名单/允许来源/上限，目录洁净度与模板封面字段仍须人工核对。"
        else:
            status = "needs_human"
        results.append({
            "id": rid,
            "title": d["title"],
            "mode": mode,
            "implementation": impl,
            "status": status,
            "summary": summary,
            "findings": findings[:20],
        })
    return results


def rulepack_public() -> dict:
    """Static contract for API/UI.  It carries no project data."""
    return {
        "version": RULESET_VERSION,
        "ruleCount": len(DEFINITIONS),
        "statusLabels": STATUS_LABELS,
        "rules": [dict(d) for d in DEFINITIONS],
    }
