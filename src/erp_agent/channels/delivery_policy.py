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
