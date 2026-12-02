"""Keep integration tests independent of any existing developer database."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

_database_dir = TemporaryDirectory(prefix="agentchain-pytest-")
os.environ["ENVIRONMENT"] = "testing"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{Path(_database_dir.name) / 'suite.db'}"


@pytest.fixture(scope="session", autouse=True)
def initialize_integration_database():
    from backend.db.session import engine, init_db

    async def initialize():
        await init_db()
        await engine.dispose()

    asyncio.run(initialize())
    yield
    _database_dir.cleanup()
