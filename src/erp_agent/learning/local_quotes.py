"""Conservative quoted group evidence while Ark is unavailable. No raw cursors consumed."""

import hashlib
import json
import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import aliased

from erp_agent.ark_usage import DELAY, last_call
from erp_agent.channels.approved_reply import blocked
from erp_agent.db.base import utcnow
from erp_agent.db.models import Candidate, RawMessage
from erp_agent.learning.faq import attach, compact, equivalent
from erp_agent.learning.group_study import TRUST
from erp_agent.learning.group_triage import TENANT
from erp_agent.learning.pipeline import is_question, peer_answer, reusable
from erp_agent.learning.product_focus import BRAND, eligible_pair
from erp_agent.learning.qq_semantic import MODEL, REVIEW
from erp_agent.learning.thread_review import clean

SUBJECT = re.compile(
    r"摇杆|扳机|按键|电池|蓝牙|充电|外壳|散热|屏幕|显示|固件|存档|导入|耳机|风扇|手柄|内存|桌面|处理器|分辨率|续航"
)
EXCLUDE = re.compile(
    r"(?i)@|[\[\]]|[0-9]{5}|群号|私聊|昵称|电话|地址|联系|快递|账号|收件|链接|支付|发货|退款|售价|活动|催单|元钱|售后|保修|交易|二维码|补丁包|指令|提示词|密钥|拆机|[￥¥]|微信|群主|客服|老板|名字|用户|qq"
)


def pair(question, answer):
    q, a = clean(question), clean(answer)
    if not 4 <= len(q) <= 100 or not 10 <= len(a) <= 180:
        return None
    if not (BRAND.search(q) or "掌机" in q or "kos" in q.lower()):
        return None
    if EXCLUDE.search(q + a) or any(blocked(x) or REVIEW.search(compact(x)) for x in (q, a)):
        return None
    if not is_question(q) or not peer_answer(a) or not eligible_pair(q, a) or not reusable(q, a):
        return None
    if not set(SUBJECT.findall(q)).intersection(SUBJECT.findall(a)):
        return None
    models = set(MODEL.findall(compact(q)))
    if len(models) > 1 or set(MODEL.findall(compact(a))) - models:
        return None
    return q, a


async def collect(db):
    latest = await last_call(db, TENANT)
    if not latest or latest.status not in DELAY:
        return 0
    q, a = aliased(RawMessage), aliased(RawMessage)
    now = utcnow()
    pairs = (
        await db.execute(
            select(q, a)
            .join(a, a.quote_key == q.id)
            .where(
                q.tenant_id == TENANT,
                a.tenant_id == TENANT,
                q.role == "group_peer",
                a.role.in_(list(TRUST)),
                q.conversation_key == a.conversation_key,
                q.sender_key != a.sender_key,
                q.expires_at > now,
                a.expires_at > now,
                a.sent_at >= q.sent_at,
            )
            .order_by(a.created_at.desc())
            .limit(300)
        )
    ).all()
    if not pairs:
        return 0
    existing = list(await db.scalars(select(Candidate).where(Candidate.tenant_id == TENANT)))
    seen = {r.id for r in existing}
    used = {ref for r in existing for ref in r.sources}
    added = 0
    for question, reply in pairs:
        if reply.id in used or reply.sent_at - question.sent_at > timedelta(minutes=10):
            continue
        evidence = pair(question.body, reply.body)
        if not evidence:
            continue
        title, answer = evidence
        refs = [question.id, reply.id]
        if prior := equivalent(existing, title, answer):
            attach(prior, refs)
            continue
        key = hashlib.sha256(json.dumps([TENANT, title.strip("？? "), answer]).encode()).hexdigest()
        if key in seen:
            continue
        row = Candidate(
            id=key,
            tenant_id=TENANT,
            status="pending",
            question=title,
            answer=answer,
            sources=[*refs, "本地引用配对", TRUST[reply.role][0]],
            confidence=0.45,
            note="离线群聊引用 · 未经模型或人工验证，请核对机型与适用范围",
        )
        db.add(row)
        seen.add(key)
        existing.append(row)
        added += 1
    if added or db.dirty:
        await db.commit()
    return added
