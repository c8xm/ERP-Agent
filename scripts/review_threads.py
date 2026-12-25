"""Generate local proposals using Ark. No message delivery or publishing."""

import argparse
import asyncio
import json
from collections import Counter

from nap_trial import LAB, make_app

from erp_agent.core.config import get_settings
from erp_agent.db.session import get_session_factory
from erp_agent.learning.thread_review import (
    SYSTEM,
    TENANT,
    decode,
    fingerprint,
    prompt,
    snapshot,
    windows,
)
from erp_agent.llm import OpenAIProvider


async def run(limit, apply=False):
    make_app(doubao=True)
    cfg = get_settings()
    async with get_session_factory()() as db:
        rows = await snapshot(db, limit)
        if len(rows) != limit:
            raise ValueError("incomplete snapshot")
        batches = list(windows(rows))
        folder = LAB / "reanalysis" / fingerprint(rows)
        folder.mkdir(parents=True, exist_ok=True)
        if apply:
            from erp_agent.learning.thread_candidates import stage

            if not all((folder / f"{n}.json").is_file() for n in range(len(batches))):
                raise ValueError("Missing window")
            selection = json.loads((folder / "checked.json").read_text(encoding="utf-8-sig"))
            print("pending added", await stage(db, rows, selection))
            return
        print(
            dict(
                rows=len(rows),
                eligible=len(set(sum(batches, []))),
                windows=len(batches),
                prior=dict(Counter(i.kind for r, i in rows)),
            ),
            flush=True,
        )
        await db.commit()
        model = OpenAIProvider(db, cfg)
        for n, indices in enumerate(batches):
            file = folder / f"{n}.json"
            if file.exists():
                continue
            payload = prompt(rows, indices)
            for _attempt in range(4):
                raw = await model.complete(
                    TENANT, rows[indices[0]][0].conversation_key, "thread_review", SYSTEM, payload
                )
                if not raw:
                    await asyncio.sleep(22)
                    continue
                try:
                    proposals = decode(raw, indices)
                except ValueError:
                    continue
                tmp = file.with_suffix(".tmp")
                tmp.write_text(json.dumps(proposals, ensure_ascii=False), encoding="utf-8")
                tmp.replace(file)
                print("window", n + 1, "proposals", len(proposals), flush=True)
                break
            else:
                raise RuntimeError("paused: budget, provider or invalid output")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, required=True)
    parser.add_argument("--stage-checked", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.limit <= 5000:
        parser.error("limit must be between 1 and 5000")
    asyncio.run(run(args.limit, args.stage_checked))
