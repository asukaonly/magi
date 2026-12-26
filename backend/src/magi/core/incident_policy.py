"""Shared report signal used by admission and response style selection."""

from __future__ import annotations

import re

# Match a report about an affected asset, rather than a general security topic.
_SECURITY_ASSET_ZH = r"(?:账号|账户|密码|凭据|密钥|令牌|个人信息|隐私|客户数据|数据库|手机|服务器)"
_SECURITY_ASSET_EN = r"(?:accounts?|passwords?|credentials?|tokens?|api keys?|private keys?|customer data|phones?|servers?)"
_INCIDENT_REPORT = re.compile(
    r"^(?:紧急|救命|emergency|urgent)(?:[：:]|$)"
    rf"|{_SECURITY_ASSET_ZH}(?:可能|好像|刚刚?|已经|意外|全都)?(?:被盗|被黑|被入侵|被公开|泄[露漏])"
    rf"|(?:我|我们)(?:刚刚?|不小心|意外|误|已经)*(?:把|将){_SECURITY_ASSET_ZH}"
    r"(?:发到|贴到|发错|公开|泄[露漏])"
    r"|(?:发生了|刚发现|确认发生)(?:数据泄[露漏]|安全事故|入侵事件)"
    rf"|\b(?:my|our) {_SECURITY_ASSET_EN} (?:was |were |got |is |has been |have been |may have been )?"
    r"(?:hacked|stolen|leaked|compromised|exposed)\b"
    r"|\b(?:i|we) (?:just |accidentally |mistakenly |have )*(?:leaked|posted|exposed|published|pasted) "
    rf"(?:(?:my|our|the|an?|production) )*{_SECURITY_ASSET_EN}\b"
    r"|\b(?:i|we) (?:just |have )*(?:found|detected|discovered|suffered) (?:an? )?(?:data breach|data leak)\b"
    r"|\b(?:i was|we were|i got|we got) hacked\b"
    r"|\b(?:we are|we're|I'm|I am|this is|there is) (?:in |an? )?(?:immediate danger|emergency|crisis)\b",
    re.IGNORECASE,
)
_INCIDENT_DISCUSSION = re.compile(
    r"假如|假设|如果|解释|什么是|举例|\b(?:if|what is|explain|suppose|imagine)\b", re.IGNORECASE,
)


def reports_incident(message: str) -> bool:
    """Recognize a reported incident independently of response style."""
    for clause in re.split(r"[。！？.!?，,；;\n]+", message):
        clause = clause.strip()
        report = _INCIDENT_REPORT.search(clause)
        if report and not _INCIDENT_DISCUSSION.search(clause[:report.start()]):
            return True
    return False
