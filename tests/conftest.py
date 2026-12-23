"""Shared async pytest fixtures supporting PostgreSQL 16 (TEST_DATABASE_URL) or SQLite WAL."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from erp_agent.adapters.erp.builtin.connector import BuiltInERPConnector
from erp_agent.api.main import create_app
from erp_agent.core.config import get_settings
from erp_agent.db.base import Base
from erp_agent.db.session import build_async_engine, get_db_session


@pytest.fixture(autouse=True)
def isolate_channels(monkeypatch):
    # Never contact configured customer endpoints or spend the operator's budget in tests.
    from erp_agent.core.config import Settings

    cfg = get_settings()
    for key, field in Settings.model_fields.items():
        if (
            key.startswith(
                (
                    "llm_",
                    "embedding_",
                    "qq_",
                    "onebot_",
                    "learning_",
                    "langbot_",
                    "wecom_",
                    "auto_reply_",
                    "rag_",
                )
            )
            or key == "default_tenant_id"
        ):
            monkeypatch.setattr(cfg, key, field.default)


@pytest_asyncio.fixture
async def async_engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    test_db_url = os.environ.get("TEST_DATABASE_URL")
    if test_db_url:
        engine = build_async_engine(test_db_url)
    else:
        db_file = tmp_path / "erp_agent_test.db"
        engine = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture
def session_factory(async_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=async_engine, class_=AsyncSession, expire_on_commit=False)


@pytest_asyncio.fixture
async def db_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


@pytest.fixture
def erp(db_session: AsyncSession) -> BuiltInERPConnector:
    return BuiltInERPConnector(session=db_session)


@pytest_asyncio.fixture
async def api_client(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncClient]:
    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
    app.dependency_overrides.clear()


@pytest.fixture
def internal_headers() -> dict[str, str]:
    settings = get_settings()
    return {
        "X-Tenant-ID": "tenant_alpha",
        "X-Internal-API-Key": settings.internal_api_key,
    }
