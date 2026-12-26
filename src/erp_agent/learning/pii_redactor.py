"""PII redactor and static-vs-dynamic knowledge classifier.

Iron rule of ERP-Agent v3:
- Volatile dynamic data (live stock counts, specific customer quotes, order/tracking
  statuses) MUST NEVER enter static RAG embeddings; those always come live from MCP tools.
- All static knowledge learned from conversations or human-edited replies MUST be
  PII-redacted before persisting into `knowledge_documents`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_PII_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Mainland China 11-digit mobile numbers
    (re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)"), "[PHONE]"),
    # Email addresses
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[EMAIL]"),
    # 18-digit China Resident ID
    (re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"), "[ID_CARD]"),
    # Order numbers (ORD-XXXX)
    (re.compile(r"(?i)ORD-[A-Z0-9-]{4,}"), "[ORDER_NO]"),
    # Shipment / tracking numbers (SF/JD/YT/ZT/ST + 8+ digits)
    (re.compile(r"(?:SF|JD|YT|ZT|ST|EMS)\d{6,}", re.IGNORECASE), "[TRACKING_NO]"),
    # Hardware serial numbers (SN-XXXX)
    (re.compile(r"SN-[A-Z0-9-]{3,}", re.IGNORECASE), "[SN]"),
    (re.compile(r"<@[^>]+>"), "[MENTION]"),
    (re.compile(r"(?<!\d)1[3-9]\d[ -]?\d{4}[ -]?\d{4}(?!\d)"), "[PHONE]"),
    # Explicit QQ / WeChat handles
    (re.compile(r"(?i)(?:qq|微信|wx)\s*[:：号]?\s*[A-Za-z0-9_-]{5,20}"), "[SOCIAL_ID]"),
    (
        re.compile(
            r"(?i)(?:姓名|收件人|联系人(?!工客服(?:[？?。！!，,]|$))|我叫)\s*[:：]?\s*[\u4e00-\u9fff]{2,5}"
        ),
        "[NAME]",
    ),
    (re.compile(r"(?i)(?:单号|订单号|序列号|SN码)\s*[:：]?\s*[a-z0-9-]{4,}"), "[REFERENCE]"),
    (re.compile(r"(?<!\d)\d{6,}(?!\d)"), "[NUMBER]"),
    # Detailed Chinese street addresses (省/市/区 + 路/街/号/栋/室)
    (
        re.compile(
            r"[\u4e00-\u9fff]{2,8}(?:省|市|区|县)[\u4e00-\u9fff0-9A-Za-z]{2,30}(?:路|街|道|巷|号|栋|单元|室)"
        ),
        "[ADDRESS]",
    ),
]

# Dynamic/volatile query indicators that must stay in live ERP MCP tools, never static RAG
_DYNAMIC_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?:现货|库存).{0,6}(?:还剩|还有|多少|几台|几个|有没有)"),
    re.compile(r"(?:今天|现在|目前).{0,6}(?:多少钱|报价|单价|有货)"),
    re.compile(r"(?:我的订单|查订单|运单号|单号|发货了吗|到哪了|物流)"),
    re.compile(r"\b(?:ORD-|SF\d+|JD\d+|SHP-)\b", re.IGNORECASE),
    re.compile(r"(?:还剩|库存为|可用库存)\s*\d+\s*(?:台|件|个|pcs)"),
]

# Static reusable knowledge indicators (specs, policy, warranty, troubleshooting, shipping SLA)
_STATIC_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?:保修|质保|退换|售后|发票|开票|发货时效|截单|顺丰|包邮|关税)"),
    re.compile(r"(?:参数|材质|镁合金|塑料壳|电池|续航|屏幕|分辨率|刷机|固件|充电|按键|教程)"),
    re.compile(r"(?:warranty|return|policy|spec|firmware|battery|charging|shipping)"),
]


@dataclass(frozen=True)
class RedactionResult:
    redacted_text: str
    redaction_count: int


def redact_pii(text: str) -> RedactionResult:
    """Mask PII and instance-specific identifiers before persisting to RAG."""
    cleaned = text
    total_hits = 0
    for pattern, token in _PII_PATTERNS:
        cleaned, count = pattern.subn(token, cleaned)
        total_hits += count
    return RedactionResult(redacted_text=cleaned, redaction_count=total_hits)


def is_static_knowledge_candidate(question: str, answer: str) -> tuple[bool, str]:
    """Enforce static vs dynamic separation.

    Returns (is_static, reason).
    """
    combined = f"{question}\n{answer}".strip()
    if len(answer.strip()) < 10:
        return False, "answer_too_short"

    # Reject if answer primarily reports dynamic real-time numbers/order status
    has_dynamic = any(p.search(combined) for p in _DYNAMIC_PATTERNS)
    has_static = any(p.search(combined) for p in _STATIC_PATTERNS)

    if has_dynamic and not has_static:
        return False, "dynamic_erp_data_excluded"

    if not has_static and any(tok in answer for tok in ("[ORDER_NO]", "[TRACKING_NO]", "[SN]")):
        return False, "instance_specific_order_reply"

    return True, "static_knowledge"
