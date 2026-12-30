from __future__ import annotations

import json
import hashlib
import os
import re
import socket
import threading
import time
from datetime import timedelta
from functools import lru_cache
from html import unescape as html_unescape

from .bridge import cancel_model_calls, enqueue_model_call
from .db import connect, event, iso, transaction, utcnow
from .export_jobs import build_export_from_request
from .filejobs import FILE_JOB_KINDS, process_file_job
from .model_configs import active_model_config
from .outline import list_outline
from .outline_links import inherited_links
from .prompting import resolve_section_prompt
from .rosters import confirmed_context as _confirmed_roster_context
from .renderer import render_export
from .task_details import clamp_scale
from .template_refs import _score as _term_score, _terms as _text_terms, _title_chain, append_visual_markers, reference_for_section


SYSTEM_PROMPT = """你是国网及同类服务类投标技术文件的编写专家。你要交付的是能直接放进投标文件的中文技术响应正文，不是写作提纲、摘要、方法论介绍或对编写情况的说明。
硬规则：
1. 你只依据任务材料：已确认底册事实、采购公告/采购文件/技术规范书原文、参考模板库（含主格式模板）、企业素材、结构化证据、影像证据 OCR。不得编造资质、证书、案例、人员、数量、时限、百分比、免费承诺或技术指标。
2. 先检索全部已给材料。图片证据的 OCR、结构化证据字段/富文本、企业素材正文只要已经提供，就应作为可引用的事实使用；不要忽略它们，也不要写“未提供/请补充”来替代已有的姓名、证书编号、业绩、金额或制度内容。只有全部分配材料中确无依据的个别事实才写“待补充：……”，并指明所缺材料，不得整段留白或把已有内容笼统写“待补充”。
3. 写作不是解释本章“要怎么写”。除技术偏差表按采购文件规定制表外，必须直接写出本章节应有的事实、方案、组织、流程、人员安排、服务措施、频次、交付物、控制点和承诺。不要只给写作思路、方法步骤、理论意义或审查清单总结，而要把每个要点展开为可执行的完整段落：针对本项目哪些对象、哪类业务或数据、由什么岗位在什么周期执行、形成什么记录、异常如何闭环、如何验收。通用方法必须落到本项目的电力数据管理/应用场景和驻场服务安排，不能全章用“加强、完善、及时、确保”等空泛套话替代具体做法。除技术偏差表须逐条列示外，不要反复复述“编制依据/适用范围/判定原则”等写作元信息。每个二级/三级小标题下都必须有完整、具体、连贯的正文或表格，不能只有一两句原则性总结，更不能写“本章将如何编写”的说明代替正文。
4. 必须完整参考“模板参考内容”。主格式模板中的章节名称、顺序、说明、通用管理文字和表格是必须遵循的格式与业务骨架；参考模板库（含主格式模板和对应章节模板）中的通用制度、业务细节、服务流程、检查频次、岗位职责、交付物、记录表单和服务承诺，必须按本章主题消化后写成成稿的实质内容，不得只留标题、缩写几句或声称“参考模板”。与当前项目事实不冲突的通用内容应保留并扩写；模板中针对旧项目、旧人员、旧编号、旧日期或旧数字的示例改为本项目事实，不得张冠李戴，也不得把旧示例抄成当前事实。模板业务表应转成正文中的规则、清单或 Markdown 表，原样照排由导出器负责。
5. 技术规范书逐条响应时，用“响应：完全满足。”开头，逐项复述关键要求后写具体实现、岗位/频次/记录/交付物和已有证据；不得负偏离。技术规范比模板本章更具体时，以技术规范书的强制要求为准并把它展开为本项目专属正文。
6. 引用具体条款或材料时在相关句末加“[来源：文件名 条款/页]”或“[来源：企业素材《标题》]”“[来源：结构化证据《记录》]”。OCR 文字仅作线索，需按语义核对；不要把 OCR 识别残字当专名，不要虚构看不清的字符。通用制度性表述可无引用。
7. 只输出本章节正文 Markdown，不输出本章标题，不输出思考过程，不输出“作为AI”。需要表格时用 Markdown 表格；模板配图由系统自动排入，不要自行输出图片地址或占位符标记。
8. 篇幅务实充分，约 2200–4200 个汉字；复杂章节可到 5500 字。不得重复灌水，也不得用一句总结代替整章方案。
9. 企业素材/结构化证据只能证明投标人自身能力、人员、业绩、资质、知识产权和制度；不得将参考模板的旧项目名称、采购人、日期、旧业绩、旧金额、旧人员或未核实的承诺写入本项目。"""

GENERATION_MAX_TOKENS = 16000
GENERATION_ATTEMPTS = 2

_EVIDENCE_LABEL = {
    "name": "名称/姓名", "certName": "证书名称", "certNo": "证书编号", "level": "等级",
    "major": "专业/方向", "issuer": "发证机关", "amount": "金额", "start": "开始日期",
    "end": "结束日期", "status": "状态", "direction": "投标方向", "requirementCode": "对应条款",
    "contractKey": "对应合同", "invoiceNo": "发票号码", "date": "开票日期", "regNo": "登记号/专利号",
    "type": "类型", "category": "类别", "model": "型号/版本", "holder": "持证主体",
    "qualificationType": "证书类型", "scope": "认证范围", "issueDate": "发证日期",
    "validUntil": "有效期至", "queryUrl": "查询网址", "gender": "性别", "age": "年龄",
    "education": "学历", "degree": "学位", "title": "职称", "workStart": "参加工作时间",
    "workYears": "工作年限", "school": "毕业院校", "graduationDate": "毕业时间",
}
_EVIDENCE_KIND = {
    "employee": "人员一览", "personnel": "人员证书", "contract": "业绩合同", "invoice": "发票",
    "ip": "知识产权", "product": "自主产品", "qualification": "企业资质",
}
_MEDIA_KIND = {
    "qualification": "资质证照", "performance": "业绩证明", "personnel": "人员证明",
    "invoice": "发票", "IP": "知识产权", "ip": "知识产权", "product": "产品", "diagram": "方案图示",
    "case": "项目案例", "other": "其他", "service_commitment": "服务保障",
}


def _html_plain(value: str) -> str:
    """Extract readable text from a sanitized rich snapshot, dropping data URIs."""
    raw = str(value or "")
    if not raw:
        return ""
    raw = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.I | re.S)
    raw = re.sub(r"<img\b[^>]*>", "（原图）", raw, flags=re.I)
    raw = re.sub(r"</t[dh]\s*>", " | ", raw, flags=re.I)
    raw = re.sub(r"</?(?:p|div|section|article|li|h[1-6]|table|tr|br|ul|ol)\b[^>]*>", "\n", raw, flags=re.I)
    raw = re.sub(r"<[^>]+>", "", raw)
    raw = html_unescape(raw).replace("\xa0", " ")
    raw = re.sub(r"[ \t]+", " ", raw)
    raw = re.sub(r" *\| *\| *", " | ", raw)
    raw = re.sub(r"\n\s*\n+", "\n", raw)
    return raw.strip()


@lru_cache(maxsize=96)
def _rich_plain_cached(rel: str) -> str:
    try:
        from .config import settings
        root = settings.data_root.resolve()
        path = (root / str(rel or "")).resolve()
        if not rel or root not in path.parents or not path.is_file():
            return ""
        return _html_plain(path.read_text("utf-8", errors="replace")[:2_000_000])[:18000]
    except Exception:
        return ""


def _gather_evidence_context(conn, project_id: int, section: dict, context_scale: float = 1.0) -> list[str]:
    """Return current-project and global structured/media evidence prompt parts.

    The function is intentionally local and bounded: records are ordered by
    relevance to the outline branch and clipped per record.  Images themselves
    are never fed to the text model; their OCR text, captions and structured
    declarations are.  This is the same evidence a human sees in the workbench.
    """
    scale = clamp_scale(context_scale) if context_scale < 1 else 1.0
    chain = _title_chain(conn, project_id, section)
    terms = _text_terms(chain)

    def ranked(rows, fields, limit, per_record):
        scored = []
        for row in rows:
            # Structured evidence and media are already normalized to their
            # renderable text in ``__text__`` (payload + rich snapshot, or
            # caption + OCR).  Passing an empty field list must therefore mean
            # "rank the prepared text", not "drop every record".
            text = (
                "\n".join(str(row.get(field) or "") for field in fields if row.get(field))
                if fields else str(row.get("__text__") or "")
            )
            if not text.strip():
                continue
            scored.append((_term_score(text, terms), int(row.get("id") or 0), row, text))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        out, used, added = [], 0, 0
        for _, __, row, _text in scored:
            if added >= limit or used >= per_record[0]:
                break
            # Fair share for many people/contract records: early high-scoring
            # rows get a larger slice, later records still receive a slice.
            remaining_slots = max(1, limit - added)
            share = max(320, min(per_record[1], (per_record[0] - used) // remaining_slots))
            if isinstance(row.get("__text__"), str) and row["__text__"]:
                body = row["__text__"][:share]
                if len(row["__text__"]) > share:
                    body += "\n……（该记录后续内容已按上下文预算节选）"
                out.append(row.get("__header__", "") + "\n" + body)
                used += len(out[-1])
                added += 1
        return out

    parts: list[str] = []
    roster_text, chosen_roster = _confirmed_roster_context(conn, project_id)
    if roster_text:
        parts.append(roster_text)
    structured = []
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id,project_id,kind,record_key,payload_json,rich_rel,"
                "LEFT(COALESCE(rich_html,''),160000) rich_inline "
                "FROM bp_structured_evidence WHERE project_id IN (%s,0) AND status='active' "
                "ORDER BY project_id=0 DESC,kind,id",
                (project_id,),
            )
            for row in cur.fetchall():
                if chosen_roster and int(row["id"]) not in set(chosen_roster.get(row.get("kind"), [])):
                    continue
                payload = {}
                try:
                    payload = json.loads(row.get("payload_json") or "{}")
                except Exception:
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {}
                fields = []
                for key, value in payload.items():
                    if value is None or value == "" or value == [] or value == {}:
                        continue
                    if isinstance(value, (list, dict)):
                        value = json.dumps(value, ensure_ascii=False)
                    text = re.sub(r"\s+", " ", str(value)).strip()
                    if len(text) > 800:
                        text = text[:800] + "…"
                    fields.append(f"{_EVIDENCE_LABEL.get(key, key)}：{text}")
                rich = _rich_plain_cached(str(row.get("rich_rel") or "")) if row.get("rich_rel") else _html_plain(row.get("rich_inline") or "")
                body = "\n".join(fields)
                if rich:
                    body += ("\n【原始富文本快照提取】\n" if body else "【原始富文本快照提取】\n") + rich
                if not body.strip():
                    continue
                scope = "全局" if int(row.get("project_id") or 0) == 0 else "本项目"
                header = (
                    f"【结构化证据｜{scope}｜{_EVIDENCE_KIND.get(row.get('kind'), row.get('kind'))}"
                    f"｜记录标识：{row.get('record_key') or ('#'+str(row['id']))}】"
                )
                structured.append({"id": row.get("id"), "__text__": body, "__header__": header})
    except Exception:
        # A database from before migration 0014 may lack rich_rel; the normal
        # deployment migrates on start, and generation must not crash if an
        # operator opens an old backup database in read-only mode.
        structured = []
    if structured:
        structured_count = max(4, int(round(18 * scale))) if scale < 1 else 18
        structured_budget = (
            (max(4200, int(10500 * scale)), max(1200, int(2200 * scale)))
            if scale < 1 else (10500, 2200)
        )
        chunks = ranked(structured, [], structured_count, structured_budget)
        if chunks:
            parts.append("【结构化证据（可引用；必须逐条核对原始记录）】\n" + "\n\n".join(chunks))

    media_rows = []
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id,project_id,kind,title,caption,group_title,ocr_status,ocr_text,ocr_confidence "
                "FROM bp_media WHERE project_id IN (%s,0) AND status='active' AND include_in_export=1 "
                "AND COALESCE(TRIM(ocr_text),'')<>'' ORDER BY id DESC",
                (project_id,),
            )
            for row in cur.fetchall():
                text = " ".join(
                    str(row.get(field) or "")
                    for field in ("ocr_text", "caption", "title", "group_title")
                ).strip()
                if not text:
                    continue
                scope = "全局" if int(row.get("project_id") or 0) == 0 else "本项目"
                header = (
                    f"【影像证据｜{scope}｜{_MEDIA_KIND.get(row.get('kind'), row.get('kind'))}"
                    f"｜《{row.get('title') or ('#'+str(row['id']))}》】"
                )
                body = ""
                if row.get("caption"):
                    body += "图注：" + str(row.get("caption")).strip() + "\n"
                if row.get("group_title"):
                    body += "所属原件章节：" + str(row.get("group_title")).strip() + "\n"
                body += "OCR：" + str(row.get("ocr_text") or "").strip()
                media_rows.append({"id": row.get("id"), "__text__": body, "__header__": header})
    except Exception:
        media_rows = []
    if media_rows:
        media_count = max(4, int(round(10 * scale))) if scale < 1 else 10
        media_budget = (
            (max(3000, int(7000 * scale)), max(600, int(1300 * scale)))
            if scale < 1 else (7000, 1300)
        )
        chunks = ranked(media_rows, [], media_count, media_budget)
        if chunks:
            parts.append("【影像证据 OCR（仅作事实线索；引用时以证据标题与原件为准）】\n" + "\n\n".join(chunks))
    return parts


class JobCancelled(Exception):
    pass


class JobPaused(Exception):
    """Cooperative pause request observed while waiting for the model gateway."""


def _clean_markdown(text: str) -> str:
    text = (text or "").strip()
    text = re.sub(r"^```(?:markdown|md)?\s*\n", "", text, flags=re.I)
    text = re.sub(r"\n```\s*$", "", text)
    return text.strip()


_WRITING_META_RE = re.compile(
    r"(?:本章|本节|本部分|本文|本方案|本报告)\s*(?:将|拟|旨在|主要)?\s*"
    r"(?:围绕|从|对|就|针对)?.{0,24}?"
    r"(?:写作思路|编写思路|写作说明|写作提纲|撰写提纲|如何编写|如何撰写|"
    r"主要介绍|简要说明|统筹介绍|围绕.{0,12}展开)"
)


def _quality_issues(content: str) -> list[dict]:
    """Reject a generated 'how I would write this chapter' answer.

    These checks deliberately target explicit writing-plan language and
    headings with almost no body.  They are not a semantic fact checker and
    must not reject legitimate short sentences or a genuine table.
    """
    issues: list[dict] = []
    meta = _WRITING_META_RE.search(content)
    if meta:
        issues.append({
            "code": "meta_writing",
            "message": "正文仍是“本章/本节将如何编写”的说明或提纲，不是可直接审查的本项目响应正文",
            "sample": meta.group(0)[:60],
        })
    headings = list(re.finditer(r"(?m)^#{2,6}\s+([^\n]+)\n", content))
    for i, heading in enumerate(headings):
        end = headings[i + 1].start() if i + 1 < len(headings) else len(content)
        body = re.sub(r"\s+", "", content[heading.end():end])
        if not body:
            continue
        # Markdown table rows still carry cell text here; an empty prose stub
        # under a heading is the failure signature, not a plain short sentence.
        if len(body) < 36 and "|" not in body:
            issues.append({
                "code": "thin_section",
                "message": f"小标题“{heading.group(1).strip()[:40]}”下正文过薄，需展开为可执行的完整响应",
            })
    return issues


def _validate(content: str, finish_reason: str) -> tuple[bool, dict]:
    issues: list[dict] = []
    warnings: list[dict] = []
    if len(content) < 120:
        issues.append({"code": "too_short", "message": "候选正文过短，无法形成有效技术响应"})
    if re.search(r"\{\{[^}]+\}\}|\[待插入|TODO[:：]|PLACEHOLDER", content, re.I):
        issues.append({"code": "placeholder", "message": "检测到未替换的模板占位符"})
    if finish_reason == "max-tokens":
        issues.append({"code": "truncated", "message": "模型达到输出上限，候选正文未写完，不能作为可采纳正文"})
    issues.extend(_quality_issues(content))
    if not re.search(r"来源[：:]|技术规范|采购文件|响应[：:]", content):
        warnings.append({"code": "traceability", "message": "未识别到来源标记，请人工核对事实依据"})
    return not issues, {"issues": issues, "warnings": warnings, "chars": len(content), "finishReason": finish_reason}


def _asset_excerpt(text: str, terms: set[str], budget: int) -> str:
    """Pick a bounded, relevant excerpt from one enterprise material.

    Real bid libraries contain very large qualification/case books.  Taking the
    first N characters of whichever document sorts first hid the very people,
    certificates and project facts a chapter needed.  Scan overlapping windows
    and return the window with the strongest section-term overlap instead; if
    there is no lexical signal, keep the opening for readability.
    """
    text = str(text or "").strip()
    if budget <= 0:
        return ""
    if len(text) <= budget:
        return text
    span = max(320, budget)
    stride = max(160, span // 2)
    best_start, best_score = 0, -1
    starts = list(range(0, max(0, len(text) - span) + 1, stride))
    # A stride may not land exactly on the final full window, where a
    # certificate or delivery clause often sits at the end of a long book.
    starts.append(max(0, len(text) - span))
    for start in starts:
        score = _term_score(text[start:start + span], terms)
        if score > best_score:
            best_start, best_score = start, score
    if best_score <= 0:
        best_start = 0
    excerpt = text[best_start:best_start + span].strip()
    if best_start > 0:
        excerpt = "……（前文略，已按本节相关性截取）\n" + excerpt
    if best_start + span < len(text):
        excerpt += "\n……（后文略，已按上下文预算截取）"
    return excerpt[:budget]


def _gather_context(conn, project_id: int, section: dict, context_scale: float = 1.0) -> tuple[list[str], list[dict]]:
    scale = clamp_scale(context_scale) if context_scale < 1 else 1.0
    sources: list[str] = []
    facts: list[dict] = []
    with conn.cursor() as cur:
        # Confirmed baseline facts are authoritative for every writer role.
        # Previously only clause-bound sections received their own requirement
        # text, so generic chapters invented claims such as "招标编号未填写"
        # even after the user had confirmed the tender number and service
        # period.  Keep these small, high-signal facts at the head of context
        # so the model cannot confuse "not in this excerpt" with "not supplied".
        cur.execute(
            "SELECT f.field,f.label,f.value,b.clause_no,s.original_name "
            "FROM bp_facts f LEFT JOIN bp_source_blocks b ON b.id=f.source_block_id "
            "LEFT JOIN bp_sources s ON s.id=b.source_id "
            "WHERE f.project_id=%s AND f.status='confirmed' "
            "ORDER BY FIELD(f.field,'projectName','tenderNo','ownerName','servicePeriod','deadline','budget'),f.id",
            (project_id,),
        )
        pinned = cur.fetchall()
        if pinned:
            lines = []
            for row in pinned:
                where = " ".join(
                    part for part in (row.get("original_name") or "", row.get("clause_no") or "") if part
                )
                lines.append(
                    f"- {row['label'] or row['field']}：{row['value']}"
                    + (f"（{where}）" if where else "")
                )
            sources.append("【已确认底册事实（权威，优先于模型假设）】\n" + "\n".join(lines))
        cur.execute(
            "SELECT kind,original_name,status,block_count FROM bp_sources "
            "WHERE project_id=%s ORDER BY FIELD(kind,'notice','procurement','spec','template','other'),id",
            (project_id,),
        )
        inventory = cur.fetchall()
        if inventory:
            sources.append(
                "【已上传来源清单】\n"
                + "\n".join(
                    f"- {row['original_name']}｜{row['kind']}｜{row['status']}｜{row.get('block_count') or 0} 个来源块"
                    for row in inventory
                )
            )
        if section.get("requirement_id"):
            cur.execute(
                "SELECT r.*,b.ordinal,b.source_id,b.page_no,b.clause_no,s.original_name,s.kind "
                "FROM bp_requirements r LEFT JOIN bp_source_blocks b ON b.id=r.source_block_id "
                "LEFT JOIN bp_sources s ON s.id=b.source_id WHERE r.id=%s AND r.project_id=%s",
                (section["requirement_id"], project_id),
            )
            primary = cur.fetchone()
            if primary:
                facts.append(
                    {
                        "type": "requirement",
                        "code": primary["code"],
                        "category": primary["category"],
                    }
                )
                if primary.get("section_block_id"):
                    # Real specifications usually put several obligation
                    # paragraphs under one numbered heading.  The generated
                    # section must answer the whole group, not only its first
                    # paragraph.  Requirements without section provenance use
                    # the original single-requirement path below.
                    cur.execute(
                        "SELECT r.*,b.ordinal,b.source_id,b.page_no,b.clause_no,s.original_name,s.kind "
                        "FROM bp_requirements r LEFT JOIN bp_source_blocks b ON b.id=r.source_block_id "
                        "LEFT JOIN bp_sources s ON s.id=b.source_id "
                        "WHERE r.project_id=%s AND r.section_block_id=%s "
                        "AND r.category='technical' AND r.status<>'dismissed' ORDER BY r.id",
                        (project_id, primary["section_block_id"]),
                    )
                    reqs = cur.fetchall() or [primary]
                else:
                    reqs = [primary]
                req = reqs[0]
                location = " ".join(
                    piece
                    for piece in [
                        req.get("original_name") or "",
                        f"条款 {req['clause_no']}" if req.get("clause_no") else "",
                        f"第 {req['page_no']} 页" if req.get("page_no") else "",
                    ]
                    if piece
                )
                group_label = (
                    f"规范书条款组 {primary.get('section_no') or '（无编号）'}"
                    if len(reqs) > 1
                    else f"条款编号：{req['code']}"
                )
                body_parts = []
                for member in reqs:
                    body_parts.append(
                        f"【{member['code']}】{member['body'][:9000]}"
                    )
                sources.append(
                    f"【必须逐条响应的底册依据｜{req['category']}｜{location or '来源文件'}】\n"
                    f"{group_label}（共 {len(reqs)} 条原文）\n" + "\n\n".join(body_parts)
                )
                if not primary.get("section_block_id") and req.get("source_id") and req.get("ordinal") is not None:
                    cur.execute(
                        "SELECT b.ordinal,b.clause_no,b.page_no,b.content,s.original_name,s.kind "
                        "FROM bp_source_blocks b JOIN bp_sources s ON s.id=b.source_id "
                        "WHERE b.source_id=%s AND b.ordinal BETWEEN %s AND %s ORDER BY b.ordinal",
                        (req["source_id"], max(1, int(req["ordinal"]) - 2), int(req["ordinal"]) + 2),
                    )
                    for row in cur.fetchall():
                        sources.append(
                            f"【相邻原文｜{row['original_name']}｜{row.get('clause_no') or ''}"
                            f"｜{('第 '+str(row['page_no'])+' 页') if row.get('page_no') else ''}】\n"
                            + row["content"][:4000]
                        )
        else:
            # Generic (non-clause-bound) chapters used to receive only the first
            # sixteen spec blocks.  On a real 250-block specification the model
            # concluded that the rest of the project had not been supplied and
            # duplicated a random personnel clause.  Give generic chapters a
            # clean scope index instead of raw clause bodies: the clause-bound
            # sections remain the only place for line-by-line commitments.
            cur.execute(
                "SELECT section_no,section_title,COUNT(*) n,MIN(code) first_code "
                "FROM bp_requirements WHERE project_id=%s AND category='technical' "
                "AND status<>'dismissed' GROUP BY section_no,section_title "
                "ORDER BY MIN(id)",
                (project_id,),
            )
            clause_groups = cur.fetchall()
            if clause_groups:
                sources.append(
                    "【技术规范书条款范围索引（仅用于理解全貌，不要在通用章节中逐条重写）】\n"
                    + "\n".join(
                        f"- {row['section_no'] or '未编号'} {row['section_title'] or '未命名'}（{row['n']} 条）"
                        for row in clause_groups
                    )
                )
            cur.execute(
                "SELECT code,title,body FROM bp_requirements "
                "WHERE project_id=%s AND category='scoring' AND status<>'dismissed' ORDER BY id",
                (project_id,),
            )
            scoring = cur.fetchall()
            if scoring:
                sources.append(
                    "【本项目适用评分要点（用于把握方案的详略与主线）】\n"
                    + "\n\n".join(
                        f"【{row['code']}】{(row.get('title') or '')[:180]}\n{(row.get('body') or '')[:2400]}"
                        for row in scoring
                    )
                )
            cur.execute(
                "SELECT category,COUNT(*) n FROM bp_requirements WHERE project_id=%s GROUP BY category",
                (project_id,),
            )
            facts.append({"type": "requirementSummary", "rows": cur.fetchall()})
    total = 0
    trimmed = []
    source_budget = max(14000, int(26000 * scale)) if scale < 1 else 26000
    for source in sources:
        if total + len(source) > source_budget:
            break
        trimmed.append(source)
        total += len(source)
    # Enterprise assets are a second, clearly labelled evidence channel.  They
    # can supply the bidder's own qualifications, cases and staffing facts,
    # never requirements that only a procurement document can impose.  Expired
    # or disabled assets are deliberately omitted, matching the check rules.
    asset_labels = {
        "qualification": "资质/证照", "case": "项目案例", "personnel": "人员/团队",
        "performance": "业绩证明", "service_commitment": "服务保障", "other": "其他企业材料",
    }
    asset_budget = max(4000, int(12000 * scale)) if scale < 1 else 12000
    directory_links = inherited_links(conn, project_id, int(section["id"]))
    linked_asset_ids = {
        int(link["resourceId"]) for link in directory_links
        if link.get("resourceKind") == "asset" and link.get("usable")
    }
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id,title,kind,text_content,valid_until FROM bp_enterprise_assets "
            "WHERE project_id IN (%s,0) AND status='active' AND (valid_until IS NULL OR valid_until>=CURDATE()) "
            "ORDER BY FIELD(kind,'qualification','performance','case','personnel','service_commitment','other'),id",
            (project_id,),
        )
        assets = cur.fetchall()
        if assets:
            asset_terms = _text_terms(
                _title_chain(conn, project_id, section) + " " + str(section.get("title") or "")
            )
            inventory_lines = []
            for row in assets:
                validity = f"，有效期至 {row['valid_until']}" if row.get("valid_until") else ""
                inventory_lines.append(
                    f"- 《{row['title']}》｜{asset_labels.get(row['kind'], row['kind'])}{validity}"
                )
            manifest = "【可用企业素材清单（仅限投标人自身事实）】\n" + "\n".join(inventory_lines)
            trimmed.append(manifest)
            asset_budget -= len(manifest)
            ranked_assets = sorted(
                assets,
                key=lambda row: (
                    1 if int(row.get("id") or 0) in linked_asset_ids else 0,
                    _term_score(str(row.get("title") or ""), asset_terms) * 3
                    + _term_score(str(row.get("text_content") or ""), asset_terms),
                    -int(row.get("id") or 0),
                ),
                reverse=True,
            )
            for index, row in enumerate(ranked_assets):
                if asset_budget <= 0:
                    break
                validity = f"；有效期至 {row['valid_until']}" if row.get("valid_until") else "；未填写有效期"
                prefix = (
                    f"【企业素材｜《{row['title']}》｜{asset_labels.get(row['kind'], row['kind'])}{validity}】\n"
                    "使用边界：只能用于核对投标人自身资质、案例、人员或保障能力；不得据此虚构本项目承诺。\n"
                )
                remaining_rows = max(1, len(ranked_assets) - index)
                proposed = max(0, asset_budget - len(prefix))
                allowance = min(6000, max(400, proposed // remaining_rows))
                if proposed <= 0:
                    break
                text = _asset_excerpt(str(row.get("text_content") or ""), asset_terms, allowance)
                chunk = (prefix + text)[:asset_budget]
                trimmed.append(chunk)
                asset_budget -= len(chunk)
    # M14: structured declarations and OCR records are first-class writing
    # facts, not just check evidence.  They are appended after the corporate
    # assets and before the template reference, with their own bounded budget.
    trimmed.extend(_gather_evidence_context(conn, project_id, section, scale))
    return trimmed, facts


def _build_user_prompt(conn, project: dict, section: dict, sources: list[str], facts: list[dict], instruction: str,
                       template_context: str = "", context_scale: float = 1.0) -> str:
    scale = clamp_scale(context_scale) if context_scale < 1 else 1.0
    summary_rows = next((item.get("rows") for item in facts if item.get("rows")), [])
    summary = ", ".join(f"{row['category']} {row['n']} 条" for row in summary_rows)
    parts = [
        f"项目：{project['name']}",
        f"招标编号：{project.get('tender_no') or '（未填写）'}；包名称：{project.get('package_name') or '（未填写）'}",
        f"本章节目录编码：{section['code']}；章节标题：{section['title']}",
        f"底册统计：{summary or '无结构化条款'}。",
    ]
    if instruction.strip():
        instruction_limit = max(4000, int(14000 * scale)) if scale < 1 else 14000
        parts.append(
            "章节写作提示词（本次按此组织写作逻辑；不得越过来源事实边界）：\n"
            + instruction.strip()[:instruction_limit]
        )
    if section.get("parent_title"):
        parts.append(f"上级章节：{section['parent_title']}")
    parts.append("来源材料与企业素材（只能据此写具体事实；两者都须保留来源标识）：\n\n" + ("\n\n".join(sources) or "（本次没有可用来源；只能写明确标注待补充的通用框架）"))
    if template_context:
        base_template_len = min(len(template_context), 16000)
        template_limit = (
            max(min(3000, len(template_context)), int(base_template_len * scale))
            if scale < 1 else 16000
        )
        parts.append(
            "模板参考内容（来自投标人已启用的 Word 模板库）。标为“主格式模板”的内容是本文必须遵循的章节名称、顺序、表格和通用业务说明；"
            "与当前项目不冲突的通用内容应保留并展开，涉及旧项目、旧人员、旧编号、旧日期或旧数字的示例必须改用当前项目事实，不能照搬示例事实。"
            "参考模板务必实际吸收其内容、措施、频次、表格与承诺，不能只在正文里说“参考模板”。模板仅作格式和写作依据，不具有本项目事实效力；图由系统自动补入：\n\n"
            + template_context[:template_limit]
        )
    if section.get("requirement_id"):
        assignment = (
            "2. 本章是规则绑定的技术条款响应章节，必须逐条对应上方“必须逐条响应的底册依据”；存在多条时不要合并或漏项。\n"
            "3. 以“响应：完全满足。”明示满足性；然后把本条款展开成本项目可执行的正式应答正文，写清具体做法、岗位/人员姓名与分工、频次、服务时限、流程、记录、交付物和考核证据。优先使用结构化证据中的人员/证书/业绩、企业素材和模板中的可用制度内容，不要丢开这些材料另写空泛概述。\n"
        )
    else:
        assignment = (
            "2. 本章是通用方案章节，未绑定单个技术条款。不要总结本章“将写什么”，要直接写出本章标题要求的正式内容；从主格式模板保留并展开模板中的通用制度、组织、流程、计划、表格、频次、交付物和服务承诺，再结合本项目采购范围、服务期、技术和评分要点调整为本项目专属正文。不要逐条复制规范书条款，也不要把整章写成泛泛的方法论。\n"
            "3. 不得把“本章上下文未展开”写成“项目未提供/未上传”。项目事实以上方已确认底册事实为准，规范书范围以上方条款范围索引为准；人员、业绩、证书、制度和案例事实须先用结构化证据、企业素材和影像OCR中的已有内容，只有这些渠道均无依据时才写“待补充：……”，不得用“待补充”代替已提供的信息。\n"
        )
    parts.append(
        "写作任务：\n"
        "1. 先通读所有材料，列出本章可直接使用的模板通用内容、项目强制要求、结构化证据、企业素材和影像OCR事实，再写正式正文；不要输出这个分析过程。已有材料没有支撑的具体承诺不得编造，只有全无依据时才局部写“待补充：”。\n"
        + assignment
        + "4. 企业素材、结构化证据和OCR只能证明投标人自身资质/案例/人员/保障能力及其可核内容，不能替代采购文件的强制要求或成果义务；引用时标注来源，不得扩写材料没有的范围、人员数量或有效期。\n"
        "5. 输出可直接用于投标的本章正文 Markdown，不写本章标题和解释，不复述写作要求。\n"
        "6. 成稿质量硬约束：直接写该章的业务内容；每个二级/三级小标题下都必须有完整、具体、连贯的正文或表格，不能只有一两句原则性总结。将模板中可复用的通用内容与当前项目技术规范要求融合改写；不得保留与当前章节无关的旧项目内容，不得抄一串标题充当内容。"
    )
    return "\n\n".join(parts)


def _wait_model_call(call_id: int, job_id: int, timeout_seconds: int = 600) -> dict:
    deadline = time.monotonic() + timeout_seconds
    last_check = 0.0
    while True:
        if time.monotonic() > last_check + 2:
            with transaction() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE bp_jobs SET lease_until=%s WHERE id=%s AND status='running'",
                        (utcnow() + timedelta(minutes=10), job_id),
                    )
                    cur.execute("SELECT cancel_requested,pause_requested FROM bp_jobs WHERE id=%s", (job_id,))
                    row = cur.fetchone()
                    if row and (row["cancel_requested"] or row["pause_requested"]):
                        cancel_model_calls(cur, job_id)
            # 事务提交后再中断等待，确保取消标记不会随异常回滚。
            if row and row["cancel_requested"]:
                raise JobCancelled()
            if row and row["pause_requested"]:
                raise JobPaused()
            last_check = time.monotonic()
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status,result_text,finish_reason,error_text,lease_until,cancel_requested,usage_json "
                    "FROM bp_model_calls WHERE id=%s",
                    (call_id,),
                )
                row = cur.fetchone()
        if not row:
            raise RuntimeError("模型调用记录丢失")
        if row["status"] == "succeeded":
            return row
        if row["status"] == "failed":
            raise RuntimeError("模型调用失败：" + (row["error_text"] or "未知错误"))
        if row["status"] == "cancelled":
            raise JobCancelled()
        if time.monotonic() >= deadline:
            with transaction() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE bp_model_calls SET status='failed',error_text=%s,finished_at=%s,lease_until=NULL,claim_token=NULL "
                        "WHERE id=%s AND status IN ('queued','running')",
                        ("模型网关 10 分钟未返回；请检查 DSH 模型配置或服务状态", utcnow(), call_id),
                    )
            raise RuntimeError("模型网关超时，请确认 DSH 已启动且模型可用")
        time.sleep(0.7)


def _generate_one(conn, job: dict, section_id: int, instruction: str) -> int:
    project_id = job["project_id"]
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM bp_projects WHERE id=%s", (project_id,))
        project = cur.fetchone()
        cur.execute("SELECT * FROM bp_outline_items WHERE id=%s AND project_id=%s", (section_id, project_id))
        section = cur.fetchone()
        if not section:
            raise RuntimeError("章节不存在")
        cur.execute("SELECT COUNT(*) n FROM bp_outline_items WHERE parent_id=%s", (section_id,))
        if int(section["level"]) < 2 or cur.fetchone()["n"]:
            raise RuntimeError("请选择末级正文节生成应答；带子目录的章节按目录聚合")
        selected_config = active_model_config(cur, project_id)
    if selected_config:
        provider = str(selected_config.get("provider") or "").strip()
        model = str(selected_config.get("model") or "").strip()
        max_tokens = int(selected_config.get("maxTokens") or GENERATION_MAX_TOKENS)
        temperature = selected_config.get("temperature")
        reasoning_effort = str(selected_config.get("reasoningEffort") or "auto")
    else:
        provider = (project.get("model_provider") or os.environ.get("BIDDOC_DEFAULT_PROVIDER") or "").strip()
        model = (project.get("model_id") or os.environ.get("BIDDOC_DEFAULT_MODEL") or "").strip()
        max_tokens = GENERATION_MAX_TOKENS
        temperature = None
        reasoning_effort = "auto"
    if not provider or not model:
        raise RuntimeError("项目尚未配置写作模型，请先在页头“写作模型”中添加并启用配置")
    try:
        job_payload = json.loads(job.get("input_json") or "{}")
    except Exception:
        job_payload = {}
    compaction = job_payload.get("contextCompaction") if isinstance(job_payload, dict) else None
    context_scale = 1.0
    if isinstance(compaction, dict):
        context_scale = clamp_scale(compaction.get("scale", 0.55))
        if not compaction.get("appliedAt"):
            compaction["appliedAt"] = iso(utcnow())
            job_payload["contextCompaction"] = compaction
            updated_json = json.dumps(job_payload, ensure_ascii=False, default=str)
            job["input_json"] = updated_json
            with conn.cursor() as cur:
                cur.execute("UPDATE bp_jobs SET input_json=%s WHERE id=%s", (updated_json, job["id"]))
            conn.commit()
    sources, facts = _gather_context(conn, project_id, section, context_scale)
    with conn.cursor() as cur:
        if section.get("parent_id"):
            cur.execute("SELECT title FROM bp_outline_items WHERE id=%s", (section["parent_id"],))
            parent = cur.fetchone()
            section["parent_title"] = parent["title"] if parent else ""
        template_reference = reference_for_section(conn, project_id, section)
        resolved_prompt = resolve_section_prompt(conn, project_id, section, template_reference=template_reference)
        prompt_instruction = resolved_prompt["text"]
        if instruction.strip():
            prompt_instruction += "\n\n本次任务的临时补充要求（优先执行，但不得突破事实和来源边界）：\n" + instruction.strip()
        prompt = _build_user_prompt(conn, project, section, sources, facts, prompt_instruction,
                                    template_context=template_reference.get("prompt") or "",
                                    context_scale=context_scale)

    # One truncated / over-short attempt must never become a candidate or fail
    # an otherwise healthy whole-document job. Retry once with a shorter brief;
    # structural errors still fail immediately because repeating them verbatim
    # cannot repair the problem.
    validation: dict = {}
    content = ""
    retry_codes: set[str] = set()
    for attempt in range(1, GENERATION_ATTEMPTS + 1):
        attempt_prompt = prompt
        if attempt > 1:
            if "meta_writing" in retry_codes or "thin_section" in retry_codes:
                attempt_prompt += (
                    "\n\n上一次输出仍是写作说明/提纲，或小标题下只有一两句原则性总结。"
                    "请直接重写为正式、完整、可执行的技术响应正文：删除“本章将/本节将/"
                    "主要介绍/写作思路”等元说明，不再解释打算怎么写；逐段写出具体职责、"
                    "对象、业务场景、实施步骤、工作频次、成果记录、异常闭环和验收方法，"
                    "承接模板中的通用制度并替换为本项目事实。不要删减已给材料中的可用信息。"
                )
            else:
                attempt_prompt += (
                    "\n\n上一次生成没有完整收尾。请重新输出一份完整正文，"
                    "严格控制在 1800–2600 个汉字，保留必要条款与来源引用；"
                    "不要复述任务，不要输出思考过程，不要在句末留下未完成内容。"
                )
        with conn.cursor() as cur:
            call_id = enqueue_model_call(
                conn,
                project_id=project_id,
                job_id=job["id"],
                provider=provider,
                model=model,
                system_prompt=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": [{"type": "text", "text": attempt_prompt}]}],
                max_tokens=max_tokens,
                temperature=temperature,
                reasoning_effort=reasoning_effort,
            )
        conn.commit()
        result = _wait_model_call(call_id, job["id"])
        content = _clean_markdown(result.get("result_text") or "")
        finish = result.get("finish_reason") or "stop"
        if finish in {"error", "aborted"}:
            raise RuntimeError(f"模型未正常完成：{finish}")
        ok, validation = _validate(content, finish)
        if ok:
            break
        codes = {issue.get("code") for issue in validation.get("issues", [])}
        retryable = bool(codes) and codes <= {"too_short", "truncated", "meta_writing", "thin_section"}
        retry_codes = codes
        if attempt < GENERATION_ATTEMPTS and retryable:
            continue
        prefix = "重试后仍未生成完整正文：" if attempt > 1 else ""
        raise RuntimeError(prefix + "；".join(issue["message"] for issue in validation["issues"]))

    content = append_visual_markers(content, template_reference)
    validation["promptSource"] = resolved_prompt["source"]
    validation["promptUpdatedAt"] = resolved_prompt.get("updatedAt")
    validation["promptSha256"] = hashlib.sha256(resolved_prompt["text"].encode("utf-8")).hexdigest()
    if selected_config:
        validation["modelConfig"] = {
            "id": selected_config["id"],
            "name": selected_config["name"],
            "provider": provider,
            "model": model,
            "maxTokens": max_tokens,
            "temperature": temperature,
            "reasoningEffort": reasoning_effort,
        }
    validation["directoryLinks"] = [
        {"kind": link["resourceKind"], "id": link["resourceId"], "name": link["name"]}
        for link in resolved_prompt.get("directoryLinks") or []
    ]
    now = utcnow()
    with transaction() as inner:
        with inner.cursor() as cur:
            cur.execute(
                "SELECT COALESCE(MAX(version),0) v FROM bp_candidates WHERE section_id=%s FOR UPDATE",
                (section_id,),
            )
            version = int(cur.fetchone()["v"]) + 1
            cur.execute(
                "INSERT INTO bp_candidates"
                "(project_id,section_id,version,content,source,status,job_id,validation_json,created_at,updated_at) "
                "VALUES(%s,%s,%s,%s,'worker','candidate',%s,%s,%s,%s)",
                (
                    project_id,
                    section_id,
                    version,
                    content,
                    job["id"],
                    json.dumps(validation, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            candidate_id = cur.lastrowid
            cur.execute(
                "UPDATE bp_outline_items SET status='candidate',updated_at=%s WHERE id=%s",
                (now, section_id),
            )
            event(
                inner,
                project_id,
                "candidate_ready",
                f"{section['code']} {section['title']} 已生成候选 r{version}",
                json.dumps({"sectionId": section_id, "candidateId": candidate_id, "version": version, "jobId": job["id"]}, ensure_ascii=False),
            )
        inner.commit()
    return candidate_id


def _claim_job():
    now = utcnow()
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE bp_jobs SET status='cancelled',finished_at=%s "
                "WHERE cancel_requested=1 AND status IN ('queued','running','paused')",
                (now,),
            )
            cur.execute(
                "SELECT * FROM bp_jobs WHERE (status='queued' OR (status='running' AND lease_until<%s)) "
                "AND cancel_requested=0 ORDER BY id LIMIT 1 FOR UPDATE",
                (now,),
            )
            job = cur.fetchone()
            if not job:
                return None
            owner = f"{socket.gethostname()}:{os.getpid()}:{threading.get_ident()}"
            cur.execute(
                "UPDATE bp_jobs SET status='running',attempts=attempts+1,lease_owner=%s,lease_until=%s,"
                "started_at=COALESCE(started_at,%s),error_text=NULL WHERE id=%s",
                (owner, now + timedelta(minutes=10), now, job["id"]),
            )
        conn.commit()
    job["status"] = "running"
    return job


def _cancel_requested(job_id: int) -> bool:
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT cancel_requested FROM bp_jobs WHERE id=%s", (job_id,))
            row = cur.fetchone()
            return bool(row and row["cancel_requested"])


def _pause_requested(job_id: int) -> bool:
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pause_requested FROM bp_jobs WHERE id=%s", (job_id,))
            row = cur.fetchone()
            return bool(row and row["pause_requested"])


def _pause_job(job_id: int, project_id: int, resume_index: int | None = None) -> None:
    """Release a running job at a safe checkpoint; resuming keeps its cursor."""
    now = utcnow()
    with transaction() as conn:
        with conn.cursor() as cur:
            if resume_index is None:
                cur.execute(
                    "UPDATE bp_jobs SET status='paused',pause_requested=0,paused_at=%s,finished_at=NULL,"
                    "lease_owner=NULL,lease_until=NULL WHERE id=%s AND status='running'",
                    (now, job_id),
                )
            else:
                cur.execute(
                    "UPDATE bp_jobs SET status='paused',pause_requested=0,paused_at=%s,resume_index=%s,"
                    "finished_at=NULL,lease_owner=NULL,lease_until=NULL WHERE id=%s AND status='running'",
                    (now, max(0, int(resume_index)), job_id),
                )
            cancel_model_calls(cur, job_id)
        event(conn, project_id, "job_paused", f"任务 #{job_id} 已暂停；可在任务管理中继续执行")
        conn.commit()


def _finish(job_id: int, project_id: int, status: str, error: str | None = None, result: dict | None = None) -> None:
    now = utcnow()
    result_json = json.dumps(result, ensure_ascii=False, default=str) if result is not None else None
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE bp_jobs SET status=%s,finished_at=%s,lease_until=NULL,lease_owner=NULL,error_text=%s,"
                "pause_requested=0,paused_at=NULL,"
                "progress=CASE WHEN %s='succeeded' THEN 100 ELSE progress END,result_json=COALESCE(%s,result_json) WHERE id=%s",
                (status, now, error[:4000] if error else None, status, result_json, job_id),
            )
            if status in {"failed", "cancelled"}:
                cancel_model_calls(cur, job_id)
        if status == "failed":
            event(conn, project_id, "job_failed", f"任务 #{job_id} 失败：{error or '未知错误'}"[:500])
        elif status == "cancelled":
            event(conn, project_id, "job_cancelled", f"任务 #{job_id} 已取消")
        else:
            event(conn, project_id, "job_succeeded", f"任务 #{job_id} 已完成")
        conn.commit()


def process_job(job_id: int) -> None:
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_jobs WHERE id=%s", (job_id,))
            job = cur.fetchone()
        if not job or job["status"] != "running":
            return
        try:
            payload = json.loads(job["input_json"] or "{}")
            if job["kind"] in FILE_JOB_KINDS:
                result = process_file_job(job)
                _finish(job["id"], job["project_id"], "succeeded", result=result)
                return
            if job["kind"] == "export_document":
                with conn.cursor() as cur:
                    cur.execute("UPDATE bp_jobs SET progress=5 WHERE id=%s", (job["id"],))
                event(conn, job["project_id"], "job_progress",
                      f"任务 #{job['id']} 正在后台生成技术文件并核对签认/正文状态")
                conn.commit()
                result = build_export_from_request(job["project_id"], payload)
                _finish(job["id"], job["project_id"], "succeeded", result=result)
                return
            if job["kind"] == "render_document":
                export_id = int(payload.get("exportId") or 0)
                if export_id <= 0:
                    raise ValueError("渲染任务缺少导出记录编号")
                with conn.cursor() as cur:
                    cur.execute("UPDATE bp_jobs SET progress=15 WHERE id=%s", (job["id"],))
                event(conn, job["project_id"], "job_progress",
                      f"任务 #{job['id']} 正在后台渲染文档并回读页数与章节定位")
                conn.commit()
                preferred = str(payload.get("renderer") or "").strip() or None
                result = render_export(export_id, preferred=preferred)
                if result.get("status") == "failed":
                    raise RuntimeError(str(result.get("error") or "渲染回读失败，请检查本机办公套件"))
                _finish(job["id"], job["project_id"], "succeeded", result=result)
                return
            if job["kind"] not in {"generate_sections", "generate_all"}:
                raise RuntimeError(f"不支持的任务类型：{job['kind']}")
            instruction = str(payload.get("instruction") or "")[:4000]
            # Freeze the work list on first execution.  Pausing and adding
            # another chapter, or accepting an earlier candidate while the
            # rest is paused, must not silently change what this job covers.
            planned = payload.get("plannedSectionIds")
            if not isinstance(planned, list):
                if job["kind"] == "generate_all":
                    planned = [
                        s["id"] for s in list_outline(job["project_id"])
                        if s.get("is_leaf") and (s.get("accepted_version") or 0) == 0
                        and not (s.get("accepted_content") or "").strip()
                    ]
                else:
                    planned = [int(x) for x in payload.get("sectionIds", [])]
                payload["plannedSectionIds"] = planned
                with conn.cursor() as cur:
                    cur.execute("UPDATE bp_jobs SET input_json=%s WHERE id=%s",
                                (json.dumps(payload, ensure_ascii=False), job["id"]))
                conn.commit()
            section_ids = [int(x) for x in planned]
            if not section_ids:
                raise RuntimeError("没有待生成的末级应答节（已采纳的章节不会重复生成）")
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE bp_projects SET stage='writing',updated_at=%s WHERE id=%s",
                    (utcnow(), job["project_id"]),
                )
            conn.commit()
            with conn.cursor() as cur:
                cur.execute("SELECT section_id FROM bp_candidates WHERE job_id=%s", (job["id"],))
                already = {int(r["section_id"]) for r in cur.fetchall()}
                cur.execute("SELECT resume_index FROM bp_jobs WHERE id=%s", (job["id"],))
                row = cur.fetchone()
                start_index = max(0, int(row["resume_index"] or 0)) if row else 0
            current_index = start_index
            for index, section_id in enumerate(section_ids):
                if index < start_index or section_id in already:
                    continue
                current_index = index
                if _cancel_requested(job["id"]):
                    _finish(job["id"], job["project_id"], "cancelled")
                    return
                if _pause_requested(job["id"]):
                    _pause_job(job["id"], job["project_id"], index)
                    return
                progress = int(index * 100 / len(section_ids))
                with conn.cursor() as cur:
                    cur.execute("UPDATE bp_jobs SET progress=%s WHERE id=%s", (progress, job["id"]))
                conn.commit()
                _generate_one(conn, job, section_id, instruction)
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE bp_jobs SET resume_index=%s,progress=%s WHERE id=%s",
                        (index + 1, int((index + 1) * 100 / len(section_ids)), job["id"]),
                    )
                conn.commit()
                event(conn, job["project_id"], "job_progress", f"任务 #{job['id']} 正在生成第 {index+1}/{len(section_ids)} 节")
                conn.commit()
            _finish(job["id"], job["project_id"], "succeeded")
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE bp_projects SET stage='review',updated_at=%s WHERE id=%s",
                    (utcnow(), job["project_id"]),
                )
            conn.commit()
        except JobPaused:
            _pause_job(job["id"], job["project_id"], current_index)
        except JobCancelled:
            _finish(job["id"], job["project_id"], "cancelled")
        except Exception as exc:
            _finish(job["id"], job["project_id"], "failed", str(exc))


class WorkerThread:
    def __init__(self, poll_seconds: float = 1.2, process_job_fn=process_job):
        self.poll_seconds = poll_seconds
        self.process_job_fn = process_job_fn
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.heartbeat = None

    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="bid-doc-worker", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self):
        while not self._stop.is_set():
            job = None
            try:
                self.heartbeat = utcnow()
                job = _claim_job()
                if job:
                    self.process_job_fn(job["id"])
            except Exception:
                # 轮询线程不因数据库暂时不可用而退出；具体任务失败会由 _finish 记录。
                pass
            if not job:
                self._stop.wait(self.poll_seconds)
            else:
                self._stop.wait(0.15)
