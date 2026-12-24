"""Offline M22 checks only. Never launch QQ, load native modules or read conversations."""

import json
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

from erp_agent.core.config import get_settings

MIN_NODE = (24, 11, 0)


def supported(version: str) -> bool:
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version.strip())
    return bool(match and tuple(map(int, match.groups())) >= MIN_NODE)


def version_of(executable: str) -> str:
    try:
        return subprocess.check_output(
            [executable, "--version"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return "unavailable"


def assess(node_version, machine, cfg):
    return {
        "node_version": node_version,
        "node_supported": supported(node_version),
        "windows_x64": machine.lower() in {"amd64", "x86_64"} and sys.platform == "win32",
        "draft_only": cfg.qq_reply_mode == "draft" and not cfg.auto_reply_enabled,
        "onebot_inbound_secret_configured": bool(cfg.onebot_webhook_secret),
        "onebot_outbound_configured": bool(cfg.onebot_api_url),
        "platform_authorization": "requires_manual_verification",
        "same_account_coexistence": "not_tested",
    }


if __name__ == "__main__":
    if not Path(".env").is_file():
        raise SystemExit("Run from the configured project root.")
    node = shutil.which("node.exe")
    print(
        json.dumps(
            assess(version_of(node) if node else "missing", platform.machine(), get_settings()),
            indent=2,
        )
    )
