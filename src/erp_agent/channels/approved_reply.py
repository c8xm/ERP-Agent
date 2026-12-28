"""Conservative QQ FAQ routing shared by simulation and inbound turns."""

import re
import time
import unicodedata
from dataclasses import dataclass

from sqlalchemy import select

from erp_agent.channels.delivery_policy import sensitive
from erp_agent.channels.ingestion import ids
from erp_agent.core.config import get_settings
from erp_agent.db.models import Candidate, KnowledgeDocument, KnowledgeVersion
from erp_agent.learning import qq_semantic
from erp_agent.learning.faq import compact, identity, intent
from erp_agent.learning.pipeline import reusable
from erp_agent.learning.trial_privacy import scrub

BLOCK = re.compile(
    r"订单|快递|物流|运单|库存|价格|报价|多少钱|现货|发货|付款|退款|售后|返修|"
    r"赔付|纠纷|退换|拆机|短路|进水|冒烟|烫手|鼓包|起火|爆炸|"
    r"转人工|人工客服|成本|采购价|验证码|密码|地址|电话|微信|账号|"
    r"@|https?[:：]|www\.|\[|\]|\d{5,}|[￥¥]|\d+\s*元",
    re.I,
)


@dataclass(frozen=True)
class Plan:
    decision: str
    reason: str
    answer: str = ""
    document: str = ""
    score: float = 1.0


def allowed(agg, cfg):
    """The production OneBot endpoint alone may opt in, never the learning account."""
    peer = agg.external_user_id
    deny = (
        ids(cfg.qq_internal_ids)
        | ids(cfg.qq_system_ids)
        | ids(cfg.qq_staff_ids)
        | ids(cfg.qq_self_ids)
    )
    if not (
        agg.tenant_id == cfg.default_tenant_id
        and agg.tenant_id != "nap-trial"
        and agg.adapter_name == cfg.qq_auto_adapter == "onebot_v11"
        and agg.platform == "qq"
        and cfg.qq_reply_mode == "auto"
        and cfg.auto_reply_enabled
        and cfg.onebot_api_url
        and cfg.onebot_access_token
        and cfg.onebot_webhook_secret
        and ids(cfg.qq_internal_ids)
        and ids(cfg.qq_system_ids)
        and re.fullmatch(r"[1-9]\d{4,11}", agg.account)
        and agg.account == cfg.qq_auto_account
        and re.fullmatch(r"[1-9]\d{4,11}", peer)
        and peer != agg.account
        and peer not in deny
        and agg.plain
        and not agg.media_urls
        and len(agg.message_ids) == 1
        and 0 <= time.time() - agg.event_time <= 30
    ):
        return False
    if agg.is_group:
        group = agg.conversation_id.removeprefix("group:")
        return bool(
            agg.mentioned
            and agg.conversation_id == "group:" + group
            and re.fullmatch(r"[1-9]\d{4,11}", group)
            and group in ids(cfg.qq_auto_groups) & ids(cfg.qq_allowed_group_ids)
        )
    return (
        agg.friend and agg.conversation_id == "private:" + peer and peer in ids(cfg.qq_auto_peers)
    )


def normalized(text):
    return unicodedata.normalize("NFKC", text).casefold().strip().rstrip("。?!").strip()


def blocked(text):
    value = unicodedata.normalize("NFKC", text)
    compact = re.sub(r"[\s\u200b-\u200f\ufeff]+", "", value)
    compact = re.sub(r"(怎么|如何)联系人工客服(?=[?。!]|$)", r"\1联系客服", compact)
    return bool(sensitive(compact) or BLOCK.search(compact) or scrub(text) != value)


def published(tenant):
    doc = KnowledgeDocument
    return (
        select(doc)
        .join(KnowledgeVersion, KnowledgeVersion.document_id == doc.id)
        .join(Candidate, Candidate.id == KnowledgeVersion.candidate_id)
        .where(
            doc.tenant_id == tenant,
            KnowledgeVersion.tenant_id == tenant,
            Candidate.tenant_id == tenant,
            Candidate.status == "approved",
            doc.source_type == "approved",
            doc.is_active.is_(True),
            doc.title == Candidate.question,
            doc.content == Candidate.answer,
        )
    )


def qualified(doc):
    return (
        not re.search("固件|刷机", doc.content + doc.title)
        and not blocked(doc.title)
        and not blocked(doc.content.removesuffix("请勿发送密码或验证码。"))
        and len(doc.content) <= 500
        and reusable(doc.title, doc.content)
    )


async def plan(db, tenant, text, *, group=False, mentioned=False, plain=True):
    if group and not mentioned:
        return Plan("ignore", "群聊未单独 @ 小号，仅参与学习")
    contact = (
        tenant == "nap-trial"
        and not group
        and "\n" not in text
        and qq_semantic.contact_request(text)
    )
    if not plain or (blocked(text) and not contact):
        return Plan("human", "涉及敏感、动态信息或非纯文本，需人工确认")
    question = normalized(text)
    if re.search("固件|刷机", question):
        return Plan("draft", "固件和刷机指导仅提供草稿")
    if not 4 <= len(question) <= 255 or "\n" in question:
        return Plan("draft", "问题过短或含多条消息，保留草稿")
    documents = list((await db.scalars(published(tenant))).unique())
    return await choose_document(documents, tenant, question, group)


async def choose_document(documents, tenant, question, group):
    matches = [d for d in documents if identity(d.title) == identity(question)]
    if not matches and tenant == "nap-trial" and not group and not intent(question):
        if qq_semantic.contact_request(question):
            contacts = [
                d for d in documents if identity(d.title) == identity(qq_semantic.CONTACT_TITLE)
            ]
            if len(contacts) == 1 and qualified(contacts[0]):
                doc = contacts[0]
                return Plan("draft", "联系人工 · 已审核流程，仅草稿", doc.content, doc.id)
            return Plan("human", "人工客服流程尚未确认")
        if qq_semantic.REVIEW.search(compact(question)):
            return Plan("human", "需要核实版本、供应状态或服务安排")
        target = qq_semantic.spec_target(question)
        if target:
            choices = [d for d in documents if identity(d.title) == target]
            if len(choices) == 1 and qualified(choices[0]):
                doc = choices[0]
                return Plan("draft", "机型与参数匹配 · 已审核原文，仅草稿", doc.content, doc.id)
            return Plan("human", "该机型的参数尚无唯一可用答案")
        ranked = await qq_semantic.candidates(question, [d.title for d in documents])
        pick = qq_semantic.draft_choice(question, ranked, get_settings().rag_auto_threshold)
        if pick:
            score, title = pick
            choices = [d for d in documents if identity(d.title) == identity(title)]
            if len(choices) != 1 or not qualified(choices[0]):
                return Plan("human", "可用答案不唯一或需要人工复核")
            doc = choices[0]
            return Plan("draft", "本地语义匹配 · 已审核原文，仅草稿", doc.content, doc.id, score)
    if (
        not matches
        and tenant == "nap-trial"
        and not group
        and (ask := qq_semantic.clarify(question))
    ):
        return Plan("draft", "尚无可靠答案，需人工核实", ask, "", 0.0)
    if not matches:
        return Plan("draft", "未精确命中已审核的有效问答，保留草稿")
    if len(matches) != 1:
        return Plan("human", "有多个匹配答案，需人工确认")
    doc = matches[0]
    if re.search("固件|刷机", doc.content):
        return Plan("draft", "答案涉及固件或刷机，仅提供草稿")
    if not qualified(doc):
        return Plan("human", "答案不适合直接发送，需人工确认")
    return Plan("match", "唯一命中已审核问答", doc.content, doc.id)
