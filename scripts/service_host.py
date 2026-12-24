"""Visible to the current Windows user only. No interactive desktop actions."""

import contextlib
import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from erp_agent.core.config import get_settings

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CONFIG = DATA / "host.json"
DISABLED = DATA / "host.pause"


def listening(port):
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def commands(cfg, paths):
    if cfg.auto_reply_enabled or cfg.qq_reply_mode != "draft" or cfg.qq_official_enabled:
        raise ValueError("This host requires draft-only configuration")
    return {
        "api": (
            8000,
            ROOT,
            [
                sys.executable,
                "-m",
                "uvicorn",
                "erp_agent.api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8000",
                "--no-access-log",
            ],
        ),
        "web": (
            3000,
            ROOT / "web",
            [
                paths["node"],
                "node_modules/next/dist/bin/next",
                "dev",
                "--hostname",
                "127.0.0.1",
                "--port",
                "3000",
            ],
        ),
        "watch": (
            0,
            ROOT,
            [
                paths["pwsh"],
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(ROOT / "scripts/watch_qq_private.ps1"),
                "-AccountNickname",
                cfg.qq_desktop_nickname,
            ],
        ),
    }


def manage():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, False, "Local\\ERPAgentDraftHost")
    if not handle or ctypes.get_last_error() == 183:
        return
    paths = json.loads(CONFIG.read_text())
    specs = commands(get_settings(), paths)
    os.environ["PATH"] = str(Path(paths["pwsh"]).parent) + os.pathsep + os.environ["PATH"]
    os.environ["NEXT_TELEMETRY_DISABLED"] = "1"
    processes = {}
    restart = {}
    try:
        while not DISABLED.exists():
            for name, (port, cwd, args) in specs.items():
                p = processes.get(name)
                if p and p.poll() is None:
                    continue
                if restart.get(name, 0) > time.monotonic() or (port and listening(port)):
                    continue
                restart[name] = time.monotonic() + 12
                try:
                    processes[name] = subprocess.Popen(
                        args,
                        cwd=cwd,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except OSError:
                    continue
            state = {k: p.pid for k, p in processes.items() if p.poll() is None}
            (DATA / "host-status.json").write_text(
                json.dumps(dict(host=os.getpid(), children=state, time=time.time()))
            )
            time.sleep(4)
    finally:
        for p in processes.values():
            if p.poll() is None:
                subprocess.run(
                    ["taskkill.exe", "/PID", str(p.pid), "/T", "/F"],
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    check=False,
                )


def main():
    import winreg

    os.chdir(ROOT)
    DATA.mkdir(exist_ok=True)
    if sys.argv[1:] == ["run"]:
        return manage()
    if sys.argv[1:] not in (["install"], ["remove"]):
        raise SystemExit("Expected install, run or remove")
    with winreg.CreateKey(
        winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run"
    ) as key:
        if sys.argv[1] == "remove":
            DISABLED.touch()
            with contextlib.suppress(FileNotFoundError):
                winreg.DeleteValue(key, "ERPAgentDraftHost")
            return
        paths = {k: shutil.which(k + ".exe") for k in ("node", "pwsh")}
        if not all(paths.values()):
            raise SystemExit("Missing Node or PowerShell 7")
        commands(get_settings(), paths)
        CONFIG.write_text(json.dumps(paths))
        DISABLED.unlink(missing_ok=True)
        args = [
            str(Path(sys.executable).with_name("pythonw.exe")),
            str(Path(__file__).resolve()),
            "run",
        ]
        subprocess.Popen(
            args,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        winreg.SetValueEx(key, "ERPAgentDraftHost", 0, winreg.REG_SZ, subprocess.list2cmdline(args))


if __name__ == "__main__":
    main()
