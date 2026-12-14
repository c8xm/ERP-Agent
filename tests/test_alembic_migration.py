"""Alembic upgrade/downgrade verification including v_public_skus view check."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config


def test_alembic_upgrade_and_downgrade_with_public_sku_view(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "alembic_verify.db"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)

    repo_root = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(repo_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(repo_root / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    # Upgrade to head
    command.upgrade(alembic_cfg, "head")

    # Verify v_public_skus view exists and structurally omits `cost_price`
    conn = sqlite3.connect(db_file)
    try:
        cols = [row[1] for row in conn.execute("PRAGMA table_info(v_public_skus)").fetchall()]
        assert "sku_code" in cols
        assert "list_price" in cols
        assert "cost_price" not in cols

        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        expected_tables = {
            "tenants",
            "warehouses",
            "product_skus",
            "customers",
            "customer_identities",
            "customer_price_agreements",
            "inventory_balances",
            "inventory_ledger",
            "orders",
            "order_items",
            "order_shipments",
            "order_shipment_items",
            "conversation_turns",
            "knowledge_documents",
            "ops_approval_requests",
        }
        assert expected_tables.issubset(tables)
    finally:
        conn.close()

    # Downgrade cleanly back to base
    command.downgrade(alembic_cfg, "base")

    conn = sqlite3.connect(db_file)
    try:
        remaining = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type IN ('table', 'view') AND name != 'alembic_version'"
            ).fetchall()
        }
        assert remaining == set()
    finally:
        conn.close()

    # Keep env tidy
    os.environ.pop("DATABASE_URL", None)
