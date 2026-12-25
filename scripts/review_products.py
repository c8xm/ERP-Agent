"""Resume the isolated trial's historical product review without opening a channel."""

import asyncio

from nap_trial import make_app

from erp_agent.core.config import get_settings
from erp_agent.db.models import ProductCheck
from erp_agent.db.session import get_engine, get_session_factory
from erp_agent.learning.product_focus import scan


async def run():
    make_app(doubao=True)
    async with get_engine().begin() as conn:
        await conn.run_sync(ProductCheck.__table__.create, checkfirst=True)
    total = 0
    retries = 0
    while True:
        async with get_session_factory()() as db:
            try:
                n = await scan(db, get_settings())
            except ValueError:
                n = -1
        if n == 0:
            break
        if n < 0:
            retries += 1
            if retries > 6:
                raise RuntimeError("Review paused; check quota and output")
            await asyncio.sleep(15)
            continue
        retries = 0
        total += n
        print("reviewed", total, flush=True)


if __name__ == "__main__":
    asyncio.run(run())
