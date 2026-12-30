"""Pure, source-inspectable fact patterns shared by extraction and review.

Kept free of database/config imports so the v22 rulepack can be unit-tested
without booting the application or touching a database.
"""
from __future__ import annotations

import re


# The model may draft prose later, but it never invents or silently rewrites
# these source-bound values.
FACT_PATTERNS = (
    ("projectName", "项目名称", re.compile(r"项目名称\s*(?:为|是)?\s*[：:]\s*([^\n，。；]{2,120})")),
    ("tenderNo", "项目编号", re.compile(r"(?:招标编号|采购编号|项目编号|招标项目编号)\s*[：:]\s*([A-Za-z0-9][A-Za-z0-9\-_/.]{2,80})")),
    ("ownerName", "采购人 / 招标人", re.compile(r"(?:招标人|采购人|采购单位|招标单位)\s*(?:为|是)?\s*[：:]\s*([^\n，。；]{2,120})")),
    ("deadline", "投标 / 响应截止时间", re.compile(r"(?:首次)?(?:投标|应答|响应|报价)(?:文件)?(?:提交|递交)?(?:的)?截止时间(?:[（(][^）)]{0,30}[）)])?\s*(?:为|是)?\s*[：:]\s*([^\n。；]{4,160})")),
    ("servicePeriod", "服务期限", re.compile(r"(?:服务期限|服务期|合同履行期限|项目周期)\s*(?:为|是)?\s*[：:]\s*([^\n。；]{2,160})")),
    ("servicePeriod", "服务期限", re.compile(r"(计划服务实施开始日期[^\n，,]{2,40}[，,]\s*计划服务实施完成日期[^\n，,。]{2,40})")),
    ("budget", "预算 / 最高限价", re.compile(r"(?:预算金额|采购预算|最高限价|预算)\s*[：:]\s*([^\n。；]{2,160})")),
)
