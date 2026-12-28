import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.channels.guards import AggregatedMessage
from erp_agent.core.config import get_settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import Silence


def sensitive(text: str) -> bool:
    return bool(
        re.search(
            "退款|退钱|退货|取消订单|差价|价格争议|贵了|投诉|维权|律师|诉讼|法律|起诉|赔偿|拒付|鼓包|冒烟|着火|便宜给|别人.*便宜|refund|complaint",
            text,
            re.I,
        )
    )


def specialist_draft(agg: AggregatedMessage, state: dict, status: str, score: float, reply: str):
    """Return an operator-only acknowledgement for uncertain QQ support requests."""
    if agg.platform != "qq" or status not in {"draft", "handoff"}:
        return None, reply
    text = agg.merged_text.strip("！!？?。 ")
    if sensitive(text) or status == "handoff":
        reason = "敏感或需人工确认"
    elif state.get("model_failed"):
        reason = "模型未给出可靠答案"
    elif state.get("draft_source") == "本地追问 · 需人工核实":
        return "缺少可靠依据，需人工复核", reply
    elif text in {"你好", "您好", "在吗", "在不在", "哈喽", "谢谢", "好的", "收到"} or any(
        state.get(k) for k in ("orders", "price_quotes", "stock_snapshots")
    ):
        return None, reply
    elif score < get_settings().rag_auto_threshold:
        reason = "知识不足"
    else:
        return None, reply
    if re.search(r"冒烟|着火|鼓包", text):
        reason = "安全问题，优先人工处理"
    elif (
        re.search(r"固件|刷机|开机|黑屏|故障|死机|充电|电池|按键|摇杆|维修", text)
        and reason == "知识不足"
    ):
        reason = "技术问题，需专业客服"
    # Preserve an existing manually authored FAQ draft for the legacy private workbench.
    # Its operator still sees a review task and the draft cannot be dispatched.
    hits = state.get("static_hits") or []
    if (
        agg.adapter_name == "langbot_proxy"
        and not agg.is_group
        and status == "draft"
        and hits
        and hits[0].get("source_type") == "manual"
        and not state.get("model_failed")
        and hits[0].get("content")
        and hits[0]["content"] in reply
    ):
        return reason, reply
    if agg.is_group:
        answer = (
            "您好，这个问题需要 KTR 客服进一步核实。"
            "请私聊客服补充具体情况，群里请勿公开订单或联系方式。"
        )
    elif status == "handoff":
        answer = "您好，您的情况已收到。这个问题需要由 KTR 人工客服核实后再答复，感谢您的理解。"
    else:
        ask = (
            reply
            if (
                agg.adapter_name == "qq_uia"
                or (get_settings().trial_doubao and agg.tenant_id == "nap-trial")
            )
            and reply.endswith(("？", "?"))
            and not state.get("model_failed")
            else ""
        )
        answer = "您好，这个问题需要 KTR 专业客服进一步核实。" + ask.removeprefix("您好，")
    return reason, answer


def decide(agg: AggregatedMessage, state: dict, reply: str) -> tuple[str, float]:
    cfg = get_settings()
    hits = state.get("static_hits") or []
    score = hits[0]["score"] if hits else 0.0
    if not reply or not agg.merged_text.strip() or sensitive(agg.merged_text) or sensitive(reply):
        return "handoff", score
    # Only a verified transport can opt into automatic delivery of approved static answers.
    safe = (
        cfg.qq_reply_mode == "auto"
        and cfg.auto_reply_enabled
        and agg.adapter_name == cfg.qq_auto_adapter
        and agg.adapter_name in {"qq_official", "onebot_v11"}
        and bool(cfg.qq_internal_ids and cfg.qq_system_ids)
        and (
            agg.adapter_name != "onebot_v11"
            or bool(cfg.onebot_webhook_secret and cfg.onebot_api_url)
        )
        and cfg.embedding_provider != "deterministic"
        and len(agg.merged_text.strip()) >= 4
        and not agg.media_urls
        and score >= cfg.rag_auto_threshold
        and (len(hits) == 1 or (len(hits) > 1 and score - hits[1]["score"] > 0.08))
        and hits
        and hits[0].get("source_type") == "approved"
        and not any(
            state.get(k) for k in ("orders", "price_quotes", "stock_snapshots", "model_failed")
        )
        and not re.search(r"价格|物流|订单|库存|发货|快递|报价|多少钱|刷机|固件", agg.merged_text)
        and not re.search(
            r"[0-9]{6,}|成本|采购价|\[CQ:|@全体|https?://", reply + hits[0]["content"]
        )
    )
    return ("sending" if safe else "draft"), score


async def cooling_down(db: AsyncSession, agg: AggregatedMessage, current_id: str) -> bool:
    from erp_agent.db.models import ConversationTurn, ReplyDraft

    return bool(
        await db.scalar(
            select(ReplyDraft.id)
            .join(ConversationTurn)
            .where(
                ReplyDraft.tenant_id == agg.tenant_id,
                ReplyDraft.id != current_id,
                ConversationTurn.conversation_id == agg.conversation_id,
                ConversationTurn.external_user_id == agg.external_user_id,
                ReplyDraft.created_at >= utcnow() - timedelta(seconds=15),
                ReplyDraft.status.in_(("replied", "sending", "unknown")),
            )
        )
    )


async def persist_silence(
    db: AsyncSession, tenant: str, platform: str, conversation: str, ttl: int
) -> None:
    await db.merge(
        Silence(
            id=f"{tenant}:{platform}:{conversation}",
            tenant_id=tenant,
            until=utcnow() + timedelta(seconds=ttl),
        )
    )
    await db.commit()


async def muted(db: AsyncSession, msg: AggregatedMessage) -> bool:
    return bool(
        await db.scalar(
            select(Silence.id).where(
                Silence.id == f"{msg.tenant_id}:{msg.platform}:{msg.conversation_id}",
                Silence.tenant_id == msg.tenant_id,
                Silence.until > utcnow(),
            )
        )
    )
