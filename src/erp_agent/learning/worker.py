import asyncio
import logging

from sqlalchemy import delete

from erp_agent.core.config import Settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import RawMessage
from erp_agent.db.session import get_session_factory
from erp_agent.learning.pipeline import SelfLearningPipeline


async def run_worker(settings: Settings):
    factory = get_session_factory()
    while True:
        await asyncio.sleep(settings.learning_interval_seconds)
        try:
            async with factory() as db:
                await db.execute(delete(RawMessage).where(RawMessage.expires_at <= utcnow()))
                await db.commit()
                if settings.trial_group_analysis:
                    from erp_agent.learning.group_study import import_legacy, study

                    await import_legacy(db)
                await SelfLearningPipeline(db).run_batch(settings.default_tenant_id)
                if settings.trial_group_analysis:
                    await study(db, settings)
        except Exception as exc:
            logging.warning("Learning batch postponed (%s)", type(exc).__name__)
