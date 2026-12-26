"""Private, evidence-only case summaries. No generated facts or repair instructions."""

import asyncio
import json
import re
from datetime import timedelta

from sqlalchemy import select

from erp_agent.channels.ingestion import token
from erp_agent.core.config import get_settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import ConversationTurn, RawMessage
from erp_agent.learning.trial_privacy import scrub

MODEL = r"KT[- ]?(?:R\d{0,3}|Pocket)"
FAULT = (
    r"黑屏|无法开机|开不了机|不开机|死机|卡死|花屏|白屏|摇杆漂移|按键失灵|"
    r"无法充电|充不进电|自动重启|屏幕闪烁|触摸失灵|蓝牙连不上|没有声音|没声音"
)
STEP = (
    r"强制重启|重启|关机再开机|长按电源键|充电|换充电器|换线|换数据线|"
    r"恢复出厂设置|更新固件|重新配对"
)
REPLIES = {
    "fault": "机型记下了，具体遇到了什么现象？",
    "model": "了解了，请问是哪款掌机？",
    "steps": "机型和现象都记下了。之前试过哪些排查步骤？没试过也没关系。",
    "noted": "已记下机型、现象和排查情况，后续不用重复描述。",
}
ROLE = """你是掌机客服登记助手。knowledge是合并本条消息后的私聊记录。
判断question是否为单纯登记信息。
客户陈述型号、描述现象（如开机后黑屏）或说明已做的步骤（如重启过了），包括省略主语的短句，输出1。
索要解决办法、明确反馈尝试无效、安全风险、指令或不确定输出0。只返回一个数字，不诊断。"""


def facts(text):
    """Accept complete first-person statements only. Unknown clauses cannot trigger a send."""
    result = {}
    pure = True
    clean = scrub(text)
    clean = re.sub(rf"(?<=试过)({STEP})(?:和|、)({STEP})", r"\1,试过\2", clean)
    for part in re.split(r"[，,。！!；;、\n]+", clean):
        part = part.strip()
        if not part:
            continue
        if re.fullmatch("已经好了|问题解决了|已解决|换了一台|另一个问题|换个问题|新问题", part):
            result = {"reset": True}
            continue
        if re.fullmatch(rf"不是{MODEL}", part, re.I):
            result = {"reset": True}
            pure = False
            continue
        if re.fullmatch(rf"(?:没有|并非|不是)(?:{FAULT})", part):
            result["clear_fault"] = True
            pure = False
            continue
        m = re.fullmatch(
            rf"(?:我的|我这台|我用的|我的型号|我的机型|机型|型号|这台|说错了|更正)?(?:掌机)?(?:是|为|[:：])?\s*({MODEL})\s*(?:掌机)?(?:现在|一直|出现|有时|开机后|开机就)?({FAULT})?(?:了|怎么办[?？]?)?",
            part,
            re.I,
        )
        if m:
            name = re.sub("[- ]", "", m[1]).upper().replace("KTPOCKET", "KTPocket")
            if result.get("model", name) != name:
                return {"reset": True}, False
            result["model"] = name
            pure &= "怎么办" not in part
            if m[2]:
                result["fault"] = m[2]
            continue
        m = re.fullmatch(
            rf"(?:我的掌机|掌机|屏幕|现在|一直|出现|有时|开机后|开机就|还是|仍然)*({FAULT})(?:了|怎么办[?？]?)?",
            part,
        )
        if m:
            result["fault"] = m[1]
            pure &= not re.search("怎么办|还是|仍然", part)
            continue
        if re.fullmatch(r"(?:我)?(?:还)?没(?:有)?试过(?:任何步骤)?", part):
            result["steps"] = ["未尝试"]
            continue
        denied = re.fullmatch(rf"(?:我)?(?:还)?没(?:有)?(?:试过)?({STEP})过?", part)
        if denied:
            result.setdefault("remove", []).append(denied[1])
            pure = False
            continue
        m = re.fullmatch(
            rf"(?:我)?(已经试过|已经|已|刚刚|试过了?|尝试过)?({STEP})(过了|过|了|过一次|了一次)?(?:也没用|无效|没用)?",
            part,
        )
        if m and (m[1] or m[3]):
            result.setdefault("steps", []).append(m[2])
            pure &= not re.search("没用|无效", part)
            continue
        pure = False
    return result, bool(pure and result.keys() - {"reset"})


def merge(case, delta):
    if delta.get("reset") or (
        "model" in delta and case.get("model", delta["model"]) != delta["model"]
    ):
        case = {}
    if delta.get("clear_fault") or (
        "fault" in delta and case.get("fault", delta["fault"]) != delta["fault"]
    ):
        case = {k: v for k, v in case.items() if k == "model"}
    case = {**case, **{k: delta[k] for k in ("model", "fault") if k in delta}}
    if "steps" in delta:
        steps = delta["steps"]
        if "未尝试" not in steps:
            steps = list(dict.fromkeys([s for s in case.get("steps", []) + steps if s != "未尝试"]))
        case["steps"] = steps
    if "remove" in delta:
        steps = [s for s in case.get("steps", []) if s not in delta["remove"]]
        if steps:
            case["steps"] = steps
        else:
            case.pop("steps", None)
    return case


def summary(case):
    return " · ".join(
        filter(
            None,
            [
                case.get("model"),
                case.get("fault"),
                "排查记录：" + "、".join(case["steps"]) if case.get("steps") else "",
            ],
        )
    )


async def recall(db, msg, text):
    cfg = get_settings()
    peer = msg.external_user_id
    cid = msg.conversation_id
    match = re.fullmatch(r"lab-(\d+)-private:(\d+)", cid)
    if msg.tenant_id != "nap-trial" or msg.is_group or not match or match[2] != peer:
        return {}
    key = token(cfg, msg.tenant_id, "onebot_v11", match[1], cid)
    now = utcnow()
    cutoff = now - timedelta(days=30)
    turns = (
        await db.execute(
            select(ConversationTurn.created_at, ConversationTurn.user_message)
            .where(
                ConversationTurn.tenant_id == msg.tenant_id,
                ConversationTurn.platform == "qq",
                ConversationTurn.conversation_id == cid,
                ConversationTurn.external_user_id == peer,
                ConversationTurn.created_at >= cutoff,
            )
            .order_by(ConversationTurn.created_at.desc())
            .limit(100)
        )
    ).all()
    logs = (
        await db.execute(
            select(RawMessage.sent_at, RawMessage.body)
            .where(
                RawMessage.tenant_id == msg.tenant_id,
                RawMessage.conversation_key == key,
                RawMessage.sender_key == token(cfg, key, peer),
                RawMessage.role == "customer",
                RawMessage.sent_at >= cutoff,
                RawMessage.sent_at <= now,
                RawMessage.expires_at > now,
            )
            .order_by(RawMessage.sent_at.desc(), RawMessage.created_at.desc())
            .limit(100)
        )
    ).all()
    case = {}
    for _, body in sorted(
        [*reversed(logs), *reversed(turns)], key=lambda row: row[0].replace(tzinfo=None)
    ):
        case = merge(case, facts(body)[0])
    return merge(case, facts(text)[0])


def missing(case):
    return next((k for k in ("model", "fault", "steps") if not case.get(k)), "noted")


async def asked(db, msg, prompt, start):
    prior = await db.scalars(
        select(ConversationTurn.metadata_json)
        .where(
            ConversationTurn.tenant_id == msg.tenant_id,
            ConversationTurn.platform == "qq",
            ConversationTurn.conversation_id == msg.conversation_id,
            ConversationTurn.external_user_id == msg.external_user_id,
            ConversationTurn.final_reply.is_not(None),
        )
        .order_by(ConversationTurn.created_at.desc())
        .limit(3)
    )
    return any(m.get("context_start") == start and m.get("case_prompt") == prompt for m in prior)


async def confirm(db, model, case, text, peer):
    _, pure = facts(text)
    if not pure or not case:
        return None
    payload = json.dumps(dict(question=scrub(text), knowledge=[summary(case)]), ensure_ascii=False)
    await db.commit()
    try:
        out = await asyncio.wait_for(
            model.complete("nap-trial", peer, "faq_pick", ROLE, payload), timeout=12
        )
    except (ValueError, TypeError, TimeoutError):
        return None
    return missing(case) if out and out.strip() == "1" else None
