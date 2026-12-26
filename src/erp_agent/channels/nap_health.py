"""Passive trial health. Never use OneBot's hard-coded online flag."""

import asyncio
import json
import os
import re
import subprocess
import time

from fastapi import APIRouter, Depends, HTTPException, Response

from erp_agent.api.deps import get_tenant_id, require_internal_auth
from erp_agent.learning.group_triage import TENANT

RELAY = """const fs=require('node:fs');
const rows=fs.readFileSync('/proc/net/unix','utf8').split('\\n');
console.log(rows.some(s=>s.endsWith('/tmp/trial.sock') && s.trim().split(/ +/)[5]==='03'))"""


def classify(data, misses, now):
    if data.get("qr"):
        return "scan"
    if data.get("nap") is False:
        return "stopped"
    if "external" not in data:
        return "unknown"
    if data["logout"] > data["login"]:
        return "offline"
    if not data["login"]:
        return "login_pending"
    if not data["external"]:
        return "offline" if misses >= 2 else "suspect"
    if now - data["last"] <= 300:
        return "receiving"
    return "connected_idle"


class TrialHealth:
    def __init__(self, lab, scope, audit=None):
        self.lab = lab
        self.scope = scope
        self.value = {}
        self.misses = 0
        self.lock = asyncio.Lock()
        self.audit = audit
        self.audited = None
        self.report = None
        self.wake = asyncio.Event()
        self.started = time.time()

    def docker(self, *args, source=None):
        return (
            subprocess.run(
                ["docker.exe", "--context", "desktop-linux", "compose", *args],
                input=source,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=self.lab,
                timeout=45 if args[0] == "restart" else 12,
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            .stdout.decode()
            .strip()
        )

    def qr(self):
        account = self.scope().account
        if not re.fullmatch(r"\d{5,12}", account):
            return None
        path = self.lab / "state" / account / "cache" / "qr" / "qrcode.png"
        try:
            info = path.stat()
            if not 0 <= time.time() - info.st_mtime < 90 or not 100 < info.st_size < 500000:
                return None
            body = path.read_bytes()
            return body if body.startswith(b"\x89PNG\r\n\x1a\n") else None
        except OSError:
            return None

    def sample(self):
        data = {}
        try:
            running = self.docker("ps", "--status", "running", "--services").splitlines()
            data.update(nap="nap" in running, counter="counter" in running)
            if data["counter"]:
                status = json.loads((self.lab / "trial-status.json").read_text(encoding="utf8"))
                data["listener"] = bool(
                    status["pid"] == os.getpid()
                    and status["stage"] == "connected"
                    and self.docker("exec", "-T", "counter", "node", "-e", RELAY) == "true"
                )
                data["forwarded"] = status["updated"] if status["counts"] else None
                data["inbound"] = status.get("inbound", {})
                audit = self.lab / "private-audit.json"
                if audit.is_file():
                    try:
                        info = json.loads(audit.read_text(encoding="utf8"))
                        data["private_audit"] = {
                            k: v
                            for k, v in info.items()
                            if k
                            in (
                                "checked",
                                "received",
                                "recovered",
                                "total",
                                "pending",
                                "unavailable",
                                "seen",
                                "boot",
                                "history",
                            )
                            and type(v) is int
                        }
                    except (OSError, ValueError, AttributeError):
                        pass
            if data["nap"]:
                data["qr"] = bool(self.qr())
                probe = (self.lab.parents[1] / "scripts" / "nap_probe.cjs").read_bytes()
                info = json.loads(
                    self.docker(
                        "exec",
                        "-T",
                        "--user",
                        "node",
                        "nap",
                        "node",
                        "-",
                        self.scope().account,
                        source=probe,
                    )
                )
                data.update({k: info[k] for k in ("external", "login", "logout", "last", "sync")})
                data.update({k: info.get(k, 0) for k in ("lastPrivate", "lastGroup")})
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            data["error"] = True
        return data

    async def refresh(self):
        async with self.lock:
            data = await asyncio.to_thread(self.sample)
            now = time.time()
            if data.get("external") == 0 and data.get("login"):
                if now - self.value.get("checked", 0) >= 45:
                    self.misses += 1
            else:
                self.misses = 0
            data["state"] = classify(data, self.misses, now)
            if (
                data.get("listener")
                and data.get("last", 0)
                > max(self.started, data.get("login", 0) + 5, data.get("forwarded") or 0) + 60
            ):
                data["lag"] = True
            data["checked"] = now
            self.value = data
            return data

    async def monitor(self):
        await asyncio.sleep(3)
        while True:
            try:
                data = await self.refresh()
                login = data.get("login")
                if self.audit and login and data["checked"] - login >= 15:
                    if self.audited != login:
                        self.report = await self.audit(self, login)
                        self.audited = login
                    data["audit"] = self.report
            except Exception:
                if not self.value:
                    self.value = {"state": "unknown", "checked": time.time()}
                self.value["error"] = True
            delay = 8 if self.value.get("state") in ("scan", "login_pending") else 60
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=delay)
                self.wake.clear()
            except TimeoutError:
                pass

    def router(self):
        def authorize(tenant: str = Depends(get_tenant_id)):
            if tenant != TENANT:
                raise HTTPException(404)

        router = APIRouter(
            prefix="/trial-health",
            dependencies=[Depends(require_internal_auth), Depends(authorize)],
        )

        @router.get("")
        async def read():
            if not self.value:
                return {"state": "checking"}
            if time.time() - self.value["checked"] > 110:
                return {"state": "unknown"}
            return self.value

        @router.get("/qr")
        async def qr():
            body = self.qr()
            if not body:
                raise HTTPException(404)
            return Response(
                body,
                media_type="image/png",
                headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
            )

        @router.post("/relogin")
        async def restart():
            async with self.lock:
                if (
                    self.value.get("state") not in ("offline", "stopped")
                    or time.time() - self.value["checked"] > 110
                ):
                    raise HTTPException(409)
                fresh = await asyncio.to_thread(self.sample)
                if not fresh.get("counter") or classify(fresh, self.misses, time.time()) not in (
                    "offline",
                    "stopped",
                ):
                    raise HTTPException(409)
                self.value = {"checked": time.time(), "state": "login_pending"}
                self.wake.set()
                self.misses = 0
                try:
                    await asyncio.to_thread(
                        self.docker, "restart" if fresh["nap"] else "start", "nap"
                    )
                except (OSError, subprocess.SubprocessError) as exc:
                    raise HTTPException(503) from exc
                return {"state": "login_pending"}

        return router
