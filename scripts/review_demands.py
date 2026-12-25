"""Resume historical demand extraction up to a fixed local snapshot."""

import asyncio

from nap_trial import make_app

from erp_agent.core.config import get_settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import DemandCheck
from erp_agent.db.session import get_engine, get_session_factory
from erp_agent.learning.demand import extract
from erp_agent.learning.demand_topics import cluster


async def run():
    make_app(doubao=True)
    until = utcnow()
    print("snapshot", until.isoformat(), flush=True)
    async with get_engine().begin() as conn:
        await conn.run_sync(DemandCheck.__table__.create, checkfirst=True)
    count = 0
    retries = 0
    while True:
        async with get_session_factory()() as db:
            try:
                n = await extract(db, get_settings(), until=until)
            except ValueError:
                n = -1
        if n == 0:
            break
        if n < 0:
            retries += 1
            if retries > 10:
                raise RuntimeError("Paused, check budget or provider")
            await asyncio.sleep(12)
            continue
        count += n
        retries = 0
        print("checked", count, flush=True)
    while True:
        async with get_session_factory()() as db:
            n = await cluster(db, get_settings())
        if n <= 0:
            break
        print("grouped", n, flush=True)


if __name__ == "__main__":
    asyncio.run(run())
