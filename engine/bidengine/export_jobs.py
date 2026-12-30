from __future__ import annotations

"""Export request validation shared by the synchronous API and background worker.

The request thread validates once before queueing.  The worker validates again
immediately before building, so a signature or source state that changed while
the job was waiting can never be used to produce a signed candidate.
"""

from .db import transaction
from .exporter import build_export
from .renderer import render_export
from .review import latest_current_signoff, run_checks


class ExportBlocked(Exception):
    """A user-actionable precondition failure (maps to the HTTP status)."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = int(status)


def prepare_export_payload(project_id: int, body: dict | None) -> dict:
    """Validate an export request and return its canonical, JSON-safe snapshot."""
    body = dict(body or {})
    mode = str(body.get("mode") or "accepted")
    if mode not in {"accepted", "draft", "signed"}:
        raise ExportBlocked("不支持的导出模式", 400)

    template_id = body.get("templateId")
    if template_id not in (None, ""):
        try:
            template_id = int(template_id)
        except (TypeError, ValueError):
            raise ExportBlocked("参考模板编号无效", 400)
        if template_id <= 0:
            raise ExportBlocked("参考模板编号无效", 400)
    else:
        template_id = None

    signoff_id = None
    if mode == "signed":
        checks = run_checks(project_id)
        blockers = [i for i in checks["issues"] if i["severity"] == "blocker"]
        if blockers:
            raise ExportBlocked(
                "当前仍有阻断项，不能生成签认候选稿：" + "；".join(i["title"] for i in blockers[:3]),
                409,
            )
        open_cautions = [
            item for item in checks["issues"]
            if item["severity"] == "confirm" and item.get("status") != "acknowledged"
        ]
        if open_cautions:
            raise ExportBlocked(
                f"当前仍有 {len(open_cautions)} 项需人工确认，请逐项确认后再生成签认候选稿",
                409,
            )
        current = latest_current_signoff(project_id, checks["contentHash"])
        if not current:
            raise ExportBlocked("请先完成人工签认，且签认必须对应当前检查/正文版本", 409)
        requested_signoff = body.get("signoffId")
        if requested_signoff not in (None, ""):
            try:
                requested_signoff = int(requested_signoff)
            except (TypeError, ValueError):
                raise ExportBlocked("签认编号无效", 400)
            if requested_signoff != int(current["id"]):
                raise ExportBlocked("原签认已失效，请重新检查并完成人工签认后再生成", 409)
        signoff_id = current["id"]

    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bp_projects WHERE id=%s", (project_id,))
            project = cur.fetchone()
            if not project:
                raise LookupError("项目不存在")
            if mode == "accepted":
                cur.execute(
                    "SELECT COUNT(*) n FROM bp_outline_items o WHERE o.project_id=%s "
            "AND o.level BETWEEN 2 AND 5 "
                    "AND o.accepted_content IS NOT NULL AND o.accepted_content<>''",
                    (project_id,),
                )
                if not cur.fetchone()["n"]:
                    raise ExportBlocked("还没有人工采纳的章节，不能导出已采纳草案", 409)
            elif mode == "draft":
                if project["stage"] not in {"outline_confirmed", "writing", "review"}:
                    raise ExportBlocked("请先确认目录并生成至少一份候选，再导出未签认草案", 409)
                cur.execute(
                    "SELECT COUNT(*) n FROM bp_candidates c JOIN bp_outline_items o ON o.id=c.section_id "
            "WHERE c.project_id=%s AND o.project_id=%s AND o.level BETWEEN 2 AND 5 "
                    "AND NOT EXISTS (SELECT 1 FROM bp_outline_items child WHERE child.parent_id=o.id) "
                    "AND c.status<>'rejected'",
                    (project_id, project_id),
                )
                has_candidate = bool(cur.fetchone()["n"])
                cur.execute(
                    "SELECT COUNT(*) n FROM bp_outline_items o WHERE o.project_id=%s "
                    "AND o.level BETWEEN 2 AND 5 "
                    "AND o.accepted_content IS NOT NULL AND o.accepted_content<>''",
                    (project_id,),
                )
                if not has_candidate and not cur.fetchone()["n"]:
                    raise ExportBlocked("还没有可汇总的章节候选或已采纳正文；请先生成整篇草案", 409)

    return {
        "mode": mode,
        "templateId": template_id,
        "signoffId": signoff_id,
        "darkMode": bool(body.get("darkMode")),
        "includeMedia": body.get("includeMedia", True) is not False,
        "includeToc": body.get("includeToc", True) is not False,
        "preserveTemplate": body.get("preserveTemplate", True) is not False,
    }


def build_export_from_request(project_id: int, payload: dict) -> dict:
    """Revalidate and build one export; signed candidates include render readback."""
    valid = prepare_export_payload(project_id, payload)
    result = build_export(
        project_id,
        valid["mode"],
        signoff_id=valid["signoffId"],
        template_id=valid["templateId"],
        dark_mode=valid["darkMode"],
        include_media=valid["includeMedia"],
        include_toc=valid["includeToc"],
        preserve_template=valid["preserveTemplate"],
    )
    if valid["mode"] == "signed":
        result["render"] = render_export(result["id"])
    return result
