"""Offline self-learning pipeline: distills static FAQ knowledge from conversations
and human-edited replies with mandatory PII redaction and static/dynamic filtering.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.db.base import utcnow
from erp_agent.db.models import ConversationTurn
from erp_agent.learning.pii_redactor import is_static_knowledge_candidate, redact_pii
from erp_agent.learning.rag_store import KnowledgeRAGStore


@dataclass(frozen=True)
class LearningBatchReport:
    tenant_id: str
    scanned_turns: int
    learned_docs: int
    skipped_dynamic: int
    skipped_empty: int
    redactions_applied: int


class SelfLearningPipeline:
    """Batch processor turning human edits & resolved conversations into clean static RAG."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._rag = KnowledgeRAGStore(session)

    async def run_batch(self, tenant_id: str, *, limit: int = 100) -> LearningBatchReport:
        turns = (
            await self._session.scalars(
                select(ConversationTurn)
                .where(
                    ConversationTurn.tenant_id == tenant_id,
                    ConversationTurn.learned_at.is_(None),
                )
                .order_by(ConversationTurn.created_at.asc())
                .limit(limit)
            )
        ).all()

        learned = 0
        skipped_dynamic = 0
        skipped_empty = 0
        total_redactions = 0
        now = utcnow()

        for turn in turns:
            # Prefer human-edited reply over AI draft as gold-standard answer
            source_answer = (turn.human_edited_reply or turn.final_reply or "").strip()
            source_type = "human_edit" if turn.human_edited_reply else "conversation_distill"

            if not turn.user_message.strip() or not source_answer:
                skipped_empty += 1
                turn.learned_at = now
                continue

            red_q = redact_pii(turn.user_message)
            red_a = redact_pii(source_answer)
            total_redactions += red_q.redaction_count + red_a.redaction_count

            is_static, _reason = is_static_knowledge_candidate(
                red_q.redacted_text, red_a.redacted_text
            )
            if not is_static:
                skipped_dynamic += 1
                turn.learned_at = now
                continue

            title = red_q.redacted_text[:120]
            content = f"Q: {red_q.redacted_text}\nA: {red_a.redacted_text}"
            await self._rag.upsert_document(
                tenant_id,
                title=title,
                content=content,
                category="faq",
                source_type=source_type,
                source_ref=turn.id,
                auto_commit=False,
            )
            turn.learned_at = now
            learned += 1

        await self._session.commit()
        return LearningBatchReport(
            tenant_id=tenant_id,
            scanned_turns=len(turns),
            learned_docs=learned,
            skipped_dynamic=skipped_dynamic,
            skipped_empty=skipped_empty,
            redactions_applied=total_redactions,
        )
