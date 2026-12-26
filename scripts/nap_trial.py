"""Local Windows trial reader. Run from the project root."""

import asyncio
import contextlib
import json
import os
import subprocess
import time
import tomllib
from collections import Counter
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from erp_agent.channels.friend_test import FriendTest
from erp_agent.channels.nap_lab import Scope, Trial
from erp_agent.core.config import get_settings
from erp_agent.db.base import Base
from erp_agent.db.session import get_engine, get_session_factory
from erp_agent.learning.worker import run_worker

LAB = Path(__file__).resolve().parents[1] / "data" / "nap-lab"


def configuration():
    cfg = tomllib.loads((LAB / "napuketto.toml").read_text(encoding="utf-8-sig"))
    (account,) = cfg["accounts"]
    ob = account["onebot11"]
    (target,) = ob["httpPostUrls"]
    if (
        set(account) != {"qq", "enabled", "onebot11"}
        or target.get("url") != "http://127.0.0.1:18375/event"
        or any(ob.get(k) != [] for k in ("httpServers", "wsServers", "wsReverseUrls"))
        or ob.get("reportSelfMessage") is not False
    ):
        raise ValueError("Expected receive-only test configuration")
    options = tomllib.loads((LAB / "scope.toml").read_text(encoding="utf-8-sig"))
    return Scope(account["qq"], **options)


async def main(friend_test=None):
    scope = configuration()
    trial = Trial(scope, get_session_factory(), friend_test=friend_test)
    counts = Counter()
    inbound = {"private": Counter(), "group": Counter(), "other": Counter()}
    status = LAB / "trial-status.json"

    def update(stage):
        status.write_text(
            json.dumps(
                dict(
                    pid=os.getpid(),
                    mode=scope.mode,
                    stage=stage,
                    counts=counts,
                    inbound=inbound,
                    updated=int(time.time()),
                )
            ),
            encoding="utf-8",
        )

    update("starting")
    proc = await asyncio.create_subprocess_exec(
        "docker.exe",
        "--context",
        "desktop-linux",
        "compose",
        "exec",
        "-T",
        "counter",
        "node",
        "/relay.cjs",
        "read",
        cwd=LAB,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        while line := await proc.stdout.readline():
            channel = "other"
            try:
                event = json.loads(line)
                if event == {"connected": True}:
                    update("connected")
                    continue
                channel = event.get("message_type")
                if channel not in ("private", "group"):
                    channel = "other"
                result = await trial.accept(event)
                counts[result] += 1
                inbound[channel][trial.filter_reason or result] += 1
            except Exception:
                counts["error"] += 1
                inbound[channel]["error"] += 1
            update("connected")
    finally:
        if proc.returncode is None:
            proc.terminate()
        await proc.wait()
        await trial.flow.flush_pending()
        update("disconnected")


async def listen(friend_test=None):
    while True:
        with contextlib.suppress(OSError, ValueError):
            await main(friend_test)
        await asyncio.sleep(15)


@contextlib.asynccontextmanager
async def lifespan(app):
    from erp_agent.api.v1.ark_health import monitor_ark
    from erp_agent.learning.demand import monitor_demands
    from erp_agent.learning.fault_worker import monitor as monitor_cases
    from erp_agent.learning.gap_worker import run_gap_worker
    from erp_agent.learning.product_focus import monitor
    from erp_agent.learning.thread_worker import run_reviews

    async with get_engine().begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    tasks = [
        asyncio.create_task(listen(app.state.friend_test)),
        asyncio.create_task(run_worker(get_settings())),
    ]
    tasks.append(asyncio.create_task(app.state.health.monitor()))
    if app.state.friend_test:
        from erp_agent.learning.private_audit import monitor_private

        tasks.append(
            asyncio.create_task(
                monitor_private(get_settings(), configuration(), LAB, app.state.health.wake)
            )
        )
    if get_settings().trial_group_analysis:
        tasks.append(asyncio.create_task(monitor_ark(get_settings())))
        tasks.append(asyncio.create_task(run_reviews(get_settings())))
        tasks.append(asyncio.create_task(monitor(get_settings())))
        tasks.append(asyncio.create_task(run_gap_worker(get_settings())))
        tasks.append(asyncio.create_task(monitor_cases(get_settings(), configuration(), LAB)))
        tasks.append(asyncio.create_task(monitor_demands(get_settings())))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def make_app(*, doubao=False, friend_test=False):
    from erp_agent.learning.trial_privacy import ARK_URL

    cfg = get_settings()
    if cfg.qq_reply_mode != "draft" or cfg.auto_reply_enabled:
        raise ValueError("Trial is draft-only")
    cfg.trial_doubao = doubao
    cfg.trial_group_analysis = doubao
    if doubao:
        if (
            cfg.llm_provider != "doubao"
            or not cfg.llm_api_key
            or not cfg.llm_model
            or cfg.llm_base_url.rstrip("/") != ARK_URL
        ):
            raise ValueError("Expected an official Ark model configuration")
    else:
        cfg.llm_api_key = None
    cfg.embedding_provider = "deterministic"
    cfg.embedding_api_key = None
    cfg.embedding_base_url = None
    cfg.onebot_api_url = None
    cfg.qq_official_enabled = False
    cfg.db_echo = False
    cfg.database_url = "sqlite+aiosqlite:///" + (LAB / "trial.db").as_posix()
    cfg.default_tenant_id = "nap-trial"
    cfg.learning_interval_seconds = 15
    cfg.learning_raw_retention_days = 1
    from fastapi.responses import JSONResponse

    from erp_agent.api.v1 import (
        ark_health,
        drafts,
        group_report,
        product_gaps,
        reply_preview,
        reviews,
    )
    from erp_agent.core.exceptions import ERPAgentError

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.friend_test = FriendTest(LAB) if friend_test else None
    from erp_agent.channels.nap_health import TrialHealth

    if __package__:
        from scripts.recover_group import audit_login
    else:
        from recover_group import audit_login
    app.state.health = TrialHealth(LAB, configuration, audit_login)
    app.include_router(app.state.health.router(), prefix="/api/v1")
    app.include_router(ark_health.router, prefix="/api/v1")
    app.include_router(reply_preview.router, prefix="/api/v1")

    @app.exception_handler(ERPAgentError)
    async def domain_error(request, exc):
        return JSONResponse({"error_code": exc.error_code}, status_code=exc.status_code)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:3000", "http://localhost:3000"],
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )
    for router in (drafts.router, reviews.router, group_report.router, product_gaps.router):
        app.include_router(router, prefix="/api/v1")
    return app


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--doubao", action="store_true")
    parser.add_argument("--friend-test", action="store_true")
    args = parser.parse_args()
    uvicorn.run(
        make_app(doubao=args.doubao, friend_test=args.friend_test),
        host="127.0.0.1",
        port=18080,
        log_config=None,
        access_log=False,
    )
