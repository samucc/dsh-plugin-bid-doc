from __future__ import annotations

from datetime import date
from pathlib import Path
import re

from .config import settings
from .db import event, iso, transaction, utcnow
from .outline import list_outline
from .outline_links import DIRECTORY_BLOCK_TITLE, directory_block, inherited_links
from .template_refs import match_templates


MAX_PROMPT_CHARS = 12000
REFERENCE_RE = re.compile(r"@(素材|模板|证据|影像)\[([^\]\r\n]{1,300})\]")
KIND_LABELS = {
    "asset": "企业素材",
    "template": "参考模板",
    "evidence": "结构化证据",
    "media": "影像证据",
}


def _safe_rel_exists(rel: str | None) -> bool:
    if not rel:
        return False
    root = settings.data_root.resolve()
    path = (settings.data_root / rel).resolve()
    return root in path.parents and path.is_file()


def _section_info(conn, project_id: int, section_id: int) -> tuple[dict, list[dict]]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id,parent_id,requirement_id,code,title,level,origin,status "
            "FROM bp_outline_items WHERE id=%s AND project_id=%s",
            (section_id, project_id),
        )
        section = cur.fetchone()
        if not section:
            raise LookupError("章节不存在或不属于当前项目")
        cur.execute(
            "SELECT id,parent_id,code,title,level FROM bp_outline_items WHERE project_id=%s ORDER BY order_index,id",
            (project_id,),
        )
        items = [dict(r) for r in cur.fetchall()]
    by_id = {int(r["id"]): r for r in items}
    chain, cursor = [], by_id[int(section["id"])]
    while cursor:
        chain.append(cursor)
        parent_id = cursor.get("parent_id")
        cursor = by_id.get(int(parent_id)) if parent_id is not None else None
    chain.reverse()
    if any(int(r["id"]) != int(section["id"]) for r in items if r.get("parent_id") == section["id"]):
        raise ValueError("只能为末级应答章节设置写作提示词")
    return dict(section), chain


def _template_names(conn, project_id: int, section: dict) -> list[str]:
    return [str(r.get("name") or r.get("original_name") or "") for r in match_templates(conn, project_id, section)
            if r.get("name") or r.get("original_name")]


def default_section_prompt(
    conn, project_id: int, section: dict, *, template_names: list[str] | None = None, chain: list[dict] | None = None
) -> str:
    """The transparent, editable logic used when a section has no custom prompt."""
    with conn.cursor() as cur:
        cur.execute("SELECT name,tender_no FROM bp_projects WHERE id=%s", (project_id,))
        project = cur.fetchone() or {}
    if chain is None:
        _, chain = _section_info(conn, project_id, int(section["id"]))
    path = " / ".join(f"{r.get('code', '')} {r.get('title', '')}".strip() for r in chain)
    names = template_names if template_names is not None else _template_names(conn, project_id, section)
    role = (
        "技术条款逐条应答：按对应要求/否决条款逐条回应，先复述要求再给出措施、频次、时限、成果和证据。"
        if section.get("requirement_id") is not None or section.get("origin") == "requirement"
        else "通用方案或模板章节：写成可直接投标的具体方案，不写泛泛介绍；涉及事实与成果时必须落到本项目和企业已提供的材料。"
    )
    template_line = "无自动匹配模板；按本章定位和规范条款编写。" if not names else "；".join(names)
    tender = str(project.get("tender_no") or "").strip()
    return f"""请撰写《{project.get('name') or '本项目'}》技术响应文件的章节：{section.get('code', '')} {section.get('title', '')}。

一、章节定位
- 所属路径：{path or section.get('title', '')}
- 章节角色：{role}
- 项目编号：{ tender or '以已确认采购文件为准'}

二、写作逻辑（必须执行）
1. 围绕本项目技术规范书、采购文件、已确认事实、本章模板参考及企业已提供材料编写；先判断本章要回答的技术要求和评分/交付/考核要点，再写具体内容。
2. 每项要求都要说清“做什么、怎么做、谁来做、何时做、做到什么标准、留下什么成果、如何检查或验收”。逐条响应时保留对应条款号，不遗漏、不偏离、不改变采购要求的含义。
3. 优先使用已提供的企业素材、结构化证据、影像/文字识别材料中能证明的能力和同类业绩，并写明依据来源；不得把未提供的经历、资质、人员、业绩、软件产品、数据或成果编造为事实。
4. 参考模板中可复用的通用结构、表格、流程和表述可以保留；涉及项目名称、服务对象、期限、范围、要求、指标的内容必须改写为当前项目口径，不得残留其他项目的内容。
5. 输出可直接并入正式技术文件的完整正文，不要写“本章概述”“本总结介绍……”之类的元说明，不用空话替代技术要求的具体响应。
6. 只有在本项目材料、模板参考和已提供证据中确实没有对应事实时，才可在具体位置写“待补充：说明缺少什么材料”；凡已提供材料能够支持的事实，不要留下占位符。

三、自动参考模板
{template_line}

四、引用与可核对性
- 可在正文或本提示词中以“@素材”或“@模板”或“@证据”加方括号写明真实名称或记录标识，便于系统校验文件是否存在、素材是否被使用。
- 写到本项目无法编造的事实（例如人员、合同、发票、知识产权、历史业绩、验收数据）时，必须来自已确认事实、企业素材或结构化/影像证据。"""


def get_saved_prompt(conn, project_id: int, section_id: int) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM bp_section_prompts WHERE project_id=%s AND section_id=%s",
            (project_id, section_id),
        )
        row = cur.fetchone()
    return dict(row) if row else None


def resolve_section_prompt(conn, project_id: int, section: dict, *, template_reference=None) -> dict:
    names = None
    if template_reference is not None and template_reference.get("refs"):
        names = [str(r.get("name") or r.get("original_name") or "") for r in template_reference["refs"]
                 if r.get("name") or r.get("original_name")]
    default_text = default_section_prompt(conn, project_id, section, template_names=names)
    saved = get_saved_prompt(conn, project_id, int(section["id"]))
    if saved and str(saved.get("prompt_text") or "").strip():
        base_text = str(saved["prompt_text"])
        source = "custom"
        updated_at = iso(saved.get("updated_at"))
    else:
        base_text = default_text
        source = "default"
        updated_at = None
    links = inherited_links(conn, project_id, int(section["id"]))
    block = directory_block(links)
    effective = base_text.rstrip() + ("\n\n" + block if block else "")
    return {
        "text": effective,
        "editableText": base_text,
        "source": source,
        "updatedAt": updated_at,
        "defaultPrompt": default_text,
        "directoryLinks": links,
        "directoryBlock": block,
    }


def get_section_prompt(project_id: int, section_id: int) -> dict:
    with transaction() as conn:
        section, chain = _section_info(conn, project_id, section_id)
        default_text = default_section_prompt(conn, project_id, section, chain=chain)
        # Build the effective prompt and linked directory references in the
        # same connection so the returned values match what a writer receives.
        # ``template_reference`` is intentionally omitted here: template names
        # are already populated by default_section_prompt via match_templates.
        tpl_ref = match_templates(conn, project_id, section)
        resolved = resolve_section_prompt(
            conn, project_id, section, template_reference={"refs": tpl_ref}
        )
    custom = resolved["source"] == "custom"
    return {
        "sectionId": int(section_id),
        "sectionCode": section.get("code"),
        "sectionTitle": section.get("title"),
        "promptText": resolved["text"],
        "editableText": resolved["editableText"],
        "defaultPrompt": default_text,
        "custom": custom,
        "updatedAt": resolved["updatedAt"] if custom else None,
        "directoryLinks": resolved.get("directoryLinks") or [],
        "directoryBlock": resolved.get("directoryBlock") or "",
        "maxChars": MAX_PROMPT_CHARS,
    }


def save_section_prompt(project_id: int, section_id: int, prompt_text: str | None, *, reset: bool = False) -> dict:
    text = str(prompt_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > MAX_PROMPT_CHARS:
        raise ValueError(f"章节写作提示词不能超过 {MAX_PROMPT_CHARS} 字")
    with transaction() as conn:
        section, chain = _section_info(conn, project_id, section_id)
        with conn.cursor() as cur:
            if reset or not text:
                cur.execute(
                    "DELETE FROM bp_section_prompts WHERE project_id=%s AND section_id=%s",
                    (project_id, section_id),
                )
                action = "reset"
            else:
                now = utcnow()
                cur.execute(
                    "INSERT INTO bp_section_prompts(project_id,section_id,prompt_text,updated_at) "
                    "VALUES(%s,%s,%s,%s) ON DUPLICATE KEY UPDATE prompt_text=VALUES(prompt_text),updated_at=VALUES(updated_at)",
                    (project_id, section_id, text, now),
                )
                action = "saved"
            event(
                conn, project_id, "section_prompt_saved",
                "已保存章节写作提示词" if action == "saved" else "已恢复章节默认写作提示词",
                __import__("json").dumps(
                    {"sectionId": int(section_id), "action": action, "custom": action == "saved"},
                    ensure_ascii=False,
                ),
            )
    return get_section_prompt(project_id, section_id)


def _display_evidence(row: dict) -> tuple[str, list[str]]:
    import json

    try:
        payload = json.loads(row.get("payload_json") or "{}")
    except (TypeError, ValueError):
        payload = {}
    fields = [
        "name", "title", "projectName", "contractName", "productName", "softwareName",
        "patentName", "certName", "contractKey", "invoiceNo", "regNo", "certNo",
    ]
    aliases = [str(row.get("record_key") or ""), str(row.get("rich_name") or "")]
    aliases += [str(payload.get(k) or "") for k in fields if payload.get(k)]
    display = str(payload.get("projectName") or payload.get("contractName") or payload.get("productName") or
                  payload.get("softwareName") or payload.get("patentName") or payload.get("name") or
                  payload.get("title") or row.get("record_key") or f"证据{row.get('id')}")
    return display[:300], [a.strip() for a in aliases if str(a).strip()]


def _catalog(project_id: int) -> list[dict]:
    today = date.today()
    entries: list[dict] = []
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id,project_id,title,original_name,stored_rel,status,valid_until FROM bp_enterprise_assets "
                "WHERE project_id IN (%s,0) ORDER BY project_id=0 DESC,id DESC",
                (project_id,),
            )
            for r in cur.fetchall():
                exists = _safe_rel_exists(r.get("stored_rel"))
                expired = bool(r.get("valid_until") and r["valid_until"] < today)
                usable = r.get("status") == "active" and not expired and exists
                entries.append({
                    "key": f"asset:{r['id']}", "category": "asset", "categoryLabel": KIND_LABELS["asset"],
                    "id": int(r["id"]), "name": str(r.get("title") or r.get("original_name") or r["id"]),
                    "aliases": [str(r.get("title") or ""), str(r.get("original_name") or ""),
                                Path(str(r.get("original_name") or "")).stem],
                    "exists": exists, "usable": usable,
                    "note": "" if usable else ("文件缺失" if not exists else ("已过期" if expired else "已停用")),
                    "isGlobal": not bool(r.get("project_id")),
                })
            cur.execute(
                "SELECT id,project_id,original_name,stored_rel,status,role FROM bp_templates "
                "WHERE project_id IN (%s,0) ORDER BY id",
                (project_id,),
            )
            for r in cur.fetchall():
                exists = _safe_rel_exists(r.get("stored_rel"))
                usable = r.get("status") == "active" and exists
                entries.append({
                    "key": f"template:{r['id']}", "category": "template", "categoryLabel": KIND_LABELS["template"],
                    "id": int(r["id"]), "name": str(r.get("original_name") or r["id"]),
                    "aliases": [str(r.get("original_name") or ""), Path(str(r.get("original_name") or "")).stem],
                    "exists": exists, "usable": usable, "note": "" if usable else ("文件缺失" if not exists else "已停用"),
                    "isGlobal": not bool(r.get("project_id")), "role": r.get("role"),
                })
            cur.execute(
                "SELECT * FROM bp_structured_evidence WHERE project_id IN (%s,0) AND status='active' ORDER BY id",
                (project_id,),
            )
            for r in cur.fetchall():
                display, aliases = _display_evidence(dict(r))
                if r.get("rich_rel"):
                    exists = _safe_rel_exists(r.get("rich_rel"))
                else:
                    exists = True
                entries.append({
                    "key": f"evidence:{r['id']}", "category": "evidence", "categoryLabel": KIND_LABELS["evidence"],
                    "id": int(r["id"]), "name": display, "aliases": aliases, "exists": exists, "usable": exists,
                    "note": "" if exists else "材料文件缺失", "isGlobal": not bool(r.get("project_id")),
                    "kind": r.get("kind"), "recordKey": r.get("record_key"),
                })
            cur.execute(
                "SELECT id,project_id,group_key,original_name,group_title,stored_rel,status FROM bp_media "
                "WHERE project_id IN (%s,0) AND status='active' ORDER BY id",
                (project_id,),
            )
            for r in cur.fetchall():
                gkey = str(r.get("group_key") or f"media:{r['id']}")
                if any(e["key"] == f"media:{gkey}" for e in entries):
                    continue
                exists = _safe_rel_exists(r.get("stored_rel"))
                names = [str(r.get("group_title") or r.get("original_name") or f"影像{r['id']}"),
                         str(r.get("original_name") or ""), Path(str(r.get("original_name") or "")).stem]
                entries.append({
                    "key": f"media:{gkey}", "category": "media", "categoryLabel": KIND_LABELS["media"],
                    "id": int(r["id"]), "name": names[0], "aliases": [n for n in names if n], "exists": exists,
                    "usable": exists, "note": "" if exists else "影像原件缺失", "isGlobal": not bool(r.get("project_id")),
                })
    for entry in entries:
        entry["aliases"] = sorted({a for a in entry["aliases"] if len(a) >= 2}, key=len, reverse=True)
    return entries


def _resolve_reference(names: list[str], entries: list[dict], category: str | None = None) -> list[dict]:
    out = []
    for e in entries:
        if category == "asset" and e["category"] != "asset":
            continue
        if category == "template" and e["category"] != "template":
            continue
        if category == "evidence" and e["category"] not in {"evidence", "media"}:
            continue
        if category == "media" and e["category"] != "media":
            continue
        if any(name == e["name"] or name in e["aliases"] for name in names):
            out.append(e)
    return out


def build_prompt_audit(project_id: int) -> dict:
    """Audit every leaf prompt against real library rows and on-disk files."""
    outline = list_outline(project_id)
    leaves = [r for r in outline if r.get("is_leaf")]
    entries = _catalog(project_id)
    used: dict[str, set[int]] = {}
    refs_by_section: list[dict] = []
    missing: dict[str, dict] = {}
    warnings: dict[str, dict] = {}
    with transaction() as conn:
        saved_rows = {}
        with conn.cursor() as cur:
            cur.execute("SELECT section_id,prompt_text,updated_at FROM bp_section_prompts WHERE project_id=%s", (project_id,))
            saved_rows = {int(r["section_id"]): r for r in cur.fetchall()}
        for leaf in leaves:
            refs = match_templates(conn, project_id, leaf)
            resolved = resolve_section_prompt(conn, project_id, leaf, template_reference={"refs": refs})
            text = resolved["text"]
            found: list[dict] = []
            seen: set[str] = set()
            # Explicit references are authoritative for the chosen category.
            for m in REFERENCE_RE.finditer(text):
                cat = {"素材": "asset", "模板": "template", "证据": "evidence", "影像": "media"}[m.group(1)]
                name = m.group(2).strip()
                targets = _resolve_reference([name], entries, cat)
                if not targets:
                    key = f"{cat}:{name}"
                    item = missing.setdefault(key, {"category": cat, "categoryLabel": m.group(1), "name": name, "sections": []})
                    item["sections"].append({"id": int(leaf["id"]), "code": leaf.get("code"), "title": leaf.get("title")})
                    found.append({"category": cat, "name": name, "exists": False, "usable": False, "note": "未找到对应文件或记录"})
                    continue
                for target in targets:
                    if target["key"] in seen:
                        continue
                    seen.add(target["key"])
                    found.append(_ref_out(target))
                    if target["usable"]:
                        used.setdefault(target["key"], set()).add(int(leaf["id"]))
                    elif not target["exists"]:
                        item = missing.setdefault(target["key"], {
                            "category": target["category"], "categoryLabel": target["categoryLabel"],
                            "name": target["name"], "sections": [],
                        })
                        item["sections"].append({"id": int(leaf["id"]), "code": leaf.get("code"), "title": leaf.get("title")})
                    elif target["exists"]:
                        wkey = target["key"]
                        w = warnings.setdefault(wkey, {"category": target["category"], "categoryLabel": target["categoryLabel"],
                                                       "name": target["name"], "note": target["note"], "sections": []})
                        w["sections"].append({"id": int(leaf["id"]), "code": leaf.get("code"), "title": leaf.get("title")})
            # Plain mentions made by the default prompt or the user's custom prompt.
            for target in entries:
                if target["key"] in seen:
                    continue
                if any(alias and alias in text for alias in target["aliases"]):
                    seen.add(target["key"])
                    found.append(_ref_out(target))
                    if target["usable"]:
                        used.setdefault(target["key"], set()).add(int(leaf["id"]))
                    elif not target["exists"]:
                        item = missing.setdefault(target["key"], {
                            "category": target["category"], "categoryLabel": target["categoryLabel"],
                            "name": target["name"], "sections": [],
                        })
                        item["sections"].append({"id": int(leaf["id"]), "code": leaf.get("code"), "title": leaf.get("title")})
                    elif target["exists"]:
                        w = warnings.setdefault(target["key"], {"category": target["category"], "categoryLabel": target["categoryLabel"],
                                                                 "name": target["name"], "note": target["note"], "sections": []})
                        w["sections"].append({"id": int(leaf["id"]), "code": leaf.get("code"), "title": leaf.get("title")})
            refs_by_section.append({
                "sectionId": int(leaf["id"]), "code": leaf.get("code"), "title": leaf.get("title"),
                "custom": resolved["source"] == "custom",
                "refs": found,
                "directoryRefs": [
                    {"category": l["resourceKind"], "id": l["resourceId"], "name": l["name"],
                     "usable": l["usable"], "note": l.get("note") or "", "source": "directory"}
                    for l in resolved.get("directoryLinks", [])
                ],
            })
    unused = [
        {
            "key": e["key"], "category": e["category"], "categoryLabel": e["categoryLabel"], "id": e["id"],
            "name": e["name"], "isGlobal": e.get("isGlobal", False), "note": e.get("note") or "未被任何章节提示词引用",
        }
        for e in entries if not e["usable"] or e["key"] not in used
    ]
    # Missing files are actionable too, but do not count as "unused".
    unused = [u for u in unused if next(e for e in entries if e["key"] == u["key"])["usable"]]
    counts = {
        "sections": len(leaves), "customPrompts": sum(1 for r in refs_by_section if r["custom"]),
        "machineReadableRefs": sum(len(r["refs"]) for r in refs_by_section),
        "missingRefs": len(missing), "warnings": len(warnings), "unused": len(unused),
    }
    return {
        "summary": counts,
        "missing": list(missing.values()),
        "warnings": list(warnings.values()),
        "unused": unused,
        "unusedAssets": [u for u in unused if u["category"] == "asset"],
        "unusedTemplates": [u for u in unused if u["category"] == "template"],
        "unusedEvidence": [u for u in unused if u["category"] in {"evidence", "media"}],
        "sections": refs_by_section,
        "directoryBlocks": [
            {"sectionId": r["sectionId"], "title": DIRECTORY_BLOCK_TITLE, "links": r.get("directoryRefs", [])}
            for r in refs_by_section if r.get("directoryRefs")
        ],
        "syntax": "在章节提示词中写 @素材[标题或文件名]、@模板[文件名]、@证据[记录标识或名称]；也可直接写材料名称。",
    }


def _ref_out(target: dict) -> dict:
    return {
        "key": target["key"], "category": target["category"], "categoryLabel": target["categoryLabel"],
        "id": target.get("id"), "name": target["name"], "exists": bool(target["exists"]),
        "usable": bool(target["usable"]), "note": target.get("note") or "",
    }
