"""Final outbound boundary for the opt-in Ark trial."""

import json
import re
import unicodedata

from erp_agent.learning.pii_redactor import redact_pii

ARK_URL = "https://ark.cn-beijing.volces.com/api/v3"


def scrub(value: str) -> str:
    text = unicodedata.normalize("NFKC", value)
    text = re.sub(r"^测试[A-Z]{6}(?:\s+|$)", "", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    text = redact_pii(text).redacted_text
    text = re.sub(r"(?i)(?:https?://|www\.)\S+|@[^\s,。!?]+", "[隐藏]", text)
    text = re.sub(
        r"(?i)(?:收货地址|地址|收件人|联系人(?!工客服(?:[？?。！!，,]|$))|姓名|我是|我叫|昵称|群名片|群号|"
        r"微信|手机号|电话|联系我|QQ号?|wx号?|微信号|账号|验证码|密码|密钥|token)"
        r"\s*[:：]?[^\n,。;!?]*",
        "[隐藏]",
        text,
    )
    text = re.sub(r"(?<!\d)(?:\d[ ._()\-]*){5,}", "[隐藏]", text)
    text = re.sub(r"(?i)\b(?:ark|sk)-[\w-]+|[a-z0-9_-]{16,}", "[隐藏]", text)
    return redact_pii(text).redacted_text


def outbound(purpose: str, prompt: str) -> str | None:
    """Accept only short text fields. Never serialize a user, event or ERP object."""
    if purpose == "clarification":
        return scrub(prompt) if len(prompt) <= 40 else None
    try:
        payload = json.loads(prompt)
        if not isinstance(payload, dict):
            return None
        if purpose == "thread_review" and set(payload) == {"lines"}:
            lines = payload["lines"]
            if not isinstance(lines, list) or not 1 <= len(lines) <= 60:
                return None
            fields = []
            for i, line in enumerate(lines, 1):
                if (
                    not isinstance(line, list)
                    or len(line) != 5
                    or not all(type(n) is int for n in line[:4])
                    or not 1 <= line[0] <= len(lines)
                    or not 0 <= line[1] <= 9999
                    or not 0 <= line[2] < i
                    or not 0 <= line[3] <= len(lines)
                ):
                    return None
                fields.append(line[4])
        elif purpose == "group_triage" and set(payload) == {"context", "messages"}:
            context, messages = payload["context"], payload["messages"]
            if not (
                isinstance(context, list)
                and isinstance(messages, list)
                and len(context) <= 8
                and 1 <= len(messages) <= 6
            ):
                return None
            fields = context + messages
        elif purpose == "learning" and set(payload) == {"q", "a"}:
            fields = [payload["q"], payload["a"]]
        elif (
            purpose in ("chat", "faq_pick", "case_review")
            and set(payload) == {"question", "knowledge"}
            and isinstance(payload["knowledge"], list)
            and len(payload["knowledge"]) <= 2
        ):
            fields = [payload["question"], *payload["knowledge"]]
        else:
            return None
        if not all(isinstance(s, str) and len(s) <= 1000 for s in fields):
            return None
        clean = [scrub(s) for s in fields]
        if any(not re.search(r"[\w]", re.sub(r"\[[^\]]*\]", "", s)) for s in clean):
            return None
        if any(
            re.search(
                r"(?i)https?://|@|[省市县区].{0,30}[路街巷栋室号]|身份证|银行卡|[零一二三四五六七八九〇幺]{5,}",
                s,
            )
            for s in clean
        ):
            return None
        if purpose == "thread_review":
            return json.dumps(
                {"lines": [[*line[:4], text] for line, text in zip(lines, clean, strict=True)]},
                ensure_ascii=False,
            )
        if purpose == "group_triage":
            return json.dumps(
                {"context": clean[: len(context)], "messages": clean[len(context) :]},
                ensure_ascii=False,
            )
        result = (
            {"q": clean[0], "a": clean[1]}
            if purpose == "learning"
            else {"question": clean[0], "knowledge": clean[1:]}
        )
        return json.dumps(result, ensure_ascii=False)
    except (ValueError, TypeError):
        return None
