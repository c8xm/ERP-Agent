"""Reconcile the current small-account group's receive log in memory only."""

import argparse
import asyncio
import re
import subprocess
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from erp_agent.channels.ingestion import token
from erp_agent.core.config import get_settings
from erp_agent.db.base import utcnow
from erp_agent.db.models import RawMessage
from erp_agent.db.session import get_session_factory
from erp_agent.learning.group_study import TRUST, aware
from erp_agent.learning.group_triage import TENANT
from erp_agent.learning.nap_history import allowed, save_group
from erp_agent.learning.trial_privacy import scrub

PATTERN = re.compile(
    r"^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z)\] 接收 <- 群聊 \[群(\d+)\] \[用户(\d+)\]： (.*)$"
)


def parse(line):
    m = PATTERN.fullmatch(line)
    if not m:
        return None
    stamp, peer, sender, text = m.groups()
    text = re.sub(
        r"\[(?:image|face|unknown|video|reply|file|record|forward|marketface|json|xml)\]", " ", text
    )
    text = re.sub(r"@\S+", " ", text)
    return datetime.fromisoformat(stamp), peer, sender, scrub(" ".join(text.split())).strip()


def reconcile(lines, existing, scope, cfg, start, end, *, login_sync=False):
    counts = Counter()
    staged = []
    used = set()
    # Login snapshots repeat older history at nearly identical reception times.
    # Find each group's last known pre-outage anchor before comparing live rows.
    boundaries = {}
    seen = {}
    if login_sync:
        for r in existing:
            normalized = "".join(scrub(r.body).split())
            if normalized:
                seen.setdefault((r.conversation_key, r.sender_key, normalized), []).append(r)
        for index, line in enumerate(lines):
            event = parse(line)
            if not event or not start <= event[0] < end:
                continue
            _, peer, sender, text = event
            key = token(
                cfg, TENANT, "onebot_v11", scope.account, f"lab-{scope.account}-group:{peer}"
            )
            matches = seen.get((key, token(cfg, key, sender), "".join(text.split())), [])
            if any(aware(r.sent_at) < start for r in matches):
                boundaries[key] = index
    for index, line in enumerate(lines):
        event = parse(line)
        if not event:
            continue
        ts, peer, sender, text = event
        if not start <= ts < end:
            continue
        counts["received"] += 1
        if not (allowed(scope, cfg, "group", peer) and allowed_scope_sender(cfg, scope, sender)):
            counts["excluded"] += 1
            continue
        if not text:
            counts["no_text"] += 1
            continue
        key = token(cfg, TENANT, "onebot_v11", scope.account, f"lab-{scope.account}-group:{peer}")
        who = token(cfg, key, sender)
        mid = token(cfg, key, "log", ts.isoformat(), who, text)
        if login_sync:
            if index <= boundaries.get(key, -1):
                counts["prior_history"] += 1
                continue
            if any(x.id == mid for x in existing):
                counts["recovered_before"] += 1
                continue
            matches = seen.get((key, who, "".join(text.split())), [])
            if matches:
                used.add(matches[0].id)
                counts["matched"] += 1
                continue
        nearby = [
            r
            for r in existing
            if r.conversation_key == key
            and r.sender_key == who
            and (
                abs((aware(r.created_at) - ts).total_seconds()) <= 4
                or abs((aware(r.sent_at) - ts).total_seconds()) <= 4
            )
        ]
        if any(r.id == mid for r in nearby):
            counts["recovered_before"] += 1
            continue
        similar = [
            r
            for r in nearby
            if r.id not in used and "".join(scrub(r.body).split()) == "".join(text.split())
        ]
        if similar:
            used.add(min(similar, key=lambda r: abs((aware(r.sent_at) - ts).total_seconds())).id)
            counts["matched"] += 1
            continue
        close = [
            r
            for r in nearby
            if r.id not in used and abs((aware(r.created_at) - ts).total_seconds()) <= 1
        ]
        if close and not login_sync:
            used.add(close[0].id)
            counts["ambiguous"] += 1
            continue
        if any(
            r.sender_key == who and r.body == text and abs((r.sent_at - ts).total_seconds()) <= 4
            for r in staged
        ):
            counts["possible_replay"] += 1
            continue
        staged.append(
            RawMessage(
                id=mid,
                tenant_id=TENANT,
                # The log has no original send time. Never pair this burst with live traffic.
                conversation_key=token(cfg, key, "sync", start.isoformat()) if login_sync else key,
                sender_key=who,
                role="group_peer",
                body=text,
                mentions=[],
                sent_at=ts,
                expires_at=utcnow() + timedelta(days=1),
            )
        )
    counts["eligible"] = len(staged)
    counts["distinct_text"] = len({(r.sender_key, r.body) for r in staged})
    counts["previously_seen_text"] = sum(
        any(x.sender_key == r.sender_key and x.body == r.body for x in existing) for r in staged
    )
    counts["existing_unmatched"] = sum(
        r.id not in used and start <= aware(r.created_at) < end for r in existing
    )
    return counts, staged


def allowed_scope_sender(cfg, scope, sender):
    from dataclasses import replace

    return allowed(replace(scope, mode="all"), cfg, "private", sender)


async def audit_login(health, login):
    """Estimate omissions only for the login burst, never replay on a timer."""
    scope = health.scope()
    path = f"/app/.napuketto/{scope.account}/napuketto-boot.log"
    raw = await asyncio.to_thread(
        health.docker, "exec", "-T", "--user", "node", "nap", "awk", "/接收 <- 群聊/ {print}", path
    )
    start = datetime.fromtimestamp(login, UTC)
    end = start + timedelta(seconds=5)
    lines = [
        line
        for line in raw.splitlines()
        if start.isoformat()[:16] <= line[1:17] <= end.isoformat()[:16]
        and line[1:24] >= start.isoformat(timespec="milliseconds")[:23]
    ]
    async with get_session_factory()() as db:
        rows = (
            await db.scalars(
                select(RawMessage).where(
                    RawMessage.tenant_id == TENANT, RawMessage.role.in_(list(TRUST))
                )
            )
        ).all()
        before = max(
            (aware(r.created_at) for r in rows if aware(r.created_at) < start),
            default=start - timedelta(seconds=1),
        )
        counts, _ = reconcile(
            lines,
            rows,
            scope,
            get_settings(),
            min(start, before + timedelta(microseconds=1)),
            end,
            login_sync=True,
        )
        return {
            k: counts[k]
            for k in ("received", "eligible", "recovered_before", "no_text", "prior_history")
        }


async def run(args):
    from nap_trial import LAB, configuration, make_app

    make_app(doubao=True)
    scope = configuration()
    cfg = get_settings()
    start, end = map(datetime.fromisoformat, [args.start, args.end])
    if not start.tzinfo or not end.tzinfo or not timedelta(0) < end - start <= timedelta(hours=12):
        raise ValueError("Expected explicit timezone and <=12 hour window")
    if not re.fullmatch(r"\d{5,12}", scope.account):
        raise ValueError("Invalid account")
    cmd = [
        "docker.exe",
        "--context",
        "desktop-linux",
        "compose",
        "exec",
        "-T",
        "--user",
        "node",
        "nap",
        "grep",
        "-F",
        "接收 <- 群聊",
        f"/app/.napuketto/{scope.account}/napuketto-boot.log",
    ]
    raw = await asyncio.to_thread(
        subprocess.run,
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=LAB,
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=30,
        check=True,
    )
    async with get_session_factory()() as db:
        rows = (
            await db.scalars(
                select(RawMessage).where(
                    RawMessage.tenant_id == TENANT, RawMessage.role.in_(list(TRUST))
                )
            )
        ).all()
        counts, staged = reconcile(
            raw.stdout.decode().splitlines(),
            rows,
            scope,
            cfg,
            start.astimezone(UTC),
            end.astimezone(UTC),
            login_sync=args.login_sync,
        )
        if args.apply:
            counts["added"] = await save_group(db, staged)
        print(dict(counts))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--login-sync",
        action="store_true",
        help="Ordered login snapshot only; start at the outage boundary",
    )
    asyncio.run(run(parser.parse_args()))
