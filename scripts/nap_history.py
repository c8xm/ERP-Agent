"""Manual, bounded OneBot history backfill. stdout is aggregate counters only."""

import argparse
import asyncio
import json
import subprocess
from collections import Counter

from nap_trial import LAB, configuration, make_app

from erp_agent.core.config import get_settings
from erp_agent.db.session import get_session_factory
from erp_agent.learning.nap_history import allowed, collect, learn_private, save_group


async def run(args):
    make_app(doubao=True)
    cfg = get_settings()
    scope = configuration()
    proc = await asyncio.create_subprocess_exec(
        "docker.exe",
        "--context",
        "desktop-linux",
        "compose",
        "exec",
        "-T",
        "--user",
        "node",
        "nap",
        "node",
        "/history.cjs",
        "read",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        limit=8 * 1024 * 1024,
        cwd=LAB,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    totals = Counter()

    async def query(action, peer="", cursor="0"):
        proc.stdin.write(
            (json.dumps(dict(action=action, peer=peer, cursor=cursor)) + "\n").encode()
        )
        await proc.stdin.drain()
        line = await asyncio.wait_for(proc.stdout.readline(), 70)
        if not line:
            raise RuntimeError("no_reader")
        response = json.loads(line)
        if "error" in response:
            raise RuntimeError(response["error"])
        return response["data"]

    try:
        await query("get_login_info")
        for kind, action in [("private", "get_friend_list"), ("group", "get_group_list")]:
            if args.kind not in ("both", kind):
                continue
            peers = [p for p in dict.fromkeys(await query(action)) if allowed(scope, cfg, kind, p)]
            totals[kind + "_eligible"] = len(peers)
            print(dict(totals), flush=True)
            if not args.apply:
                continue
            for peer in peers[args.offset : args.offset + args.conversations]:
                try:
                    rows, count = await collect(query, scope, cfg, kind, peer, args.pages)
                    totals[kind + "_read"] += count
                    totals[kind + "_usable"] += len(rows)
                    totals[kind + "_queried"] += 1
                    async with get_session_factory()() as db:
                        if kind == "group":
                            totals["group_staged"] += await save_group(db, rows)
                        else:
                            totals["private_candidates"] += await learn_private(db, rows)
                except RuntimeError as e:
                    if str(e) in ("wrong_account", "no_reader"):
                        raise
                    totals[kind + "_query_error"] += 1
                except (ValueError, KeyError, TypeError, OverflowError):
                    totals[kind + "_invalid"] += 1
                if totals[kind + "_queried"] % 10 == 0:
                    print(dict(totals), flush=True)
                await asyncio.sleep(0.6)
        print(dict(totals), flush=True)
    finally:
        proc.stdin.close()
        await proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--kind", choices=["group", "private", "both"], default="both")
    parser.add_argument("--pages", type=int, default=1)
    parser.add_argument("--conversations", type=int, default=10)
    parser.add_argument("--offset", type=int, default=0)
    args = parser.parse_args()
    if args.offset < 0 or not 1 <= args.pages <= 50 or not 1 <= args.conversations <= 500:
        raise SystemExit("Invalid range")
    try:
        asyncio.run(run(args))
    except Exception as exc:
        print(
            "stopped",
            str(exc) if type(exc) is RuntimeError and len(str(exc)) < 25 else type(exc).__name__,
        )
        raise SystemExit(1) from None
