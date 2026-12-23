"""Verify the repository boundary using synthetic paths, without touching customer files."""

import subprocess
from pathlib import Path


def test_private_artifacts_are_ignored(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    (tmp_path / ".gitignore").write_bytes((root / ".gitignore").read_bytes())
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    paths = [
        ".env",
        ".env.staging",
        "web/.env.production",
        "data/inbox.json",
        "test.db",
        "cache.sqlite-wal",
        "service.log",
        "logs/output.txt",
        "raw_messages/chat.json",
        "exports/review.xlsx",
        "chat_history.csv",
        "customer_data/example.csv",
        "chat_exports/sample.txt",
        ".venv/bin/python",
        "service/__pycache__/sample.pyc",
    ]
    result = subprocess.run(
        ["git", "check-ignore", "-z", "--stdin"],
        input="\0".join([*paths, ".env.example"]) + "\0",
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=True,
    )
    assert result.stdout.rstrip("\0").split("\0") == paths
