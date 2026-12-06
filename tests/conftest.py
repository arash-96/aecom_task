"""Shared fixtures.

Endpoint tests run against a real Postgres, in a separate database.
"""

import asyncio
import copy
import json
import os
from pathlib import Path

import asyncpg
import pytest
from sqlalchemy import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from aecom_task.db.tables import Base

SAMPLE_FILE = Path(__file__).parent / "building_data.json"
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://app:app@localhost:5432/buildings_test"
)


def _asyncpg_dsn(url: str, database: str | None = None) -> str:
    """SQLAlchemy URL -> plain postgresql:// DSN that asyncpg understands."""
    u = make_url(url).set(drivername="postgresql")
    if database is not None:
        u = u.set(database=database)
    return u.render_as_string(hide_password=False)


async def _prepare_database() -> None:
    # Create the test database.
    name = make_url(TEST_DATABASE_URL).database
    admin = await asyncpg.connect(_asyncpg_dsn(TEST_DATABASE_URL, database="postgres"))
    try:
        exists = await admin.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name)
        if not exists:
            await admin.execute(f'CREATE DATABASE "{name}"')
    finally:
        await admin.close()

    # Rebuild the tables from the models, so they always match the code.
    engine = create_async_engine(TEST_DATABASE_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()


async def _empty_tables() -> None:
    conn = await asyncpg.connect(_asyncpg_dsn(TEST_DATABASE_URL))
    try:
        tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
        await conn.execute(f"TRUNCATE {tables} RESTART IDENTITY CASCADE")
    finally:
        await conn.close()


@pytest.fixture
def building_json() -> dict:
    """A fresh copy of the provided sample file for each test."""
    return copy.deepcopy(json.loads(SAMPLE_FILE.read_text()))


@pytest.fixture(scope="session")
def _app_client():
    try:
        asyncio.run(_prepare_database())
    except (OSError, asyncpg.PostgresError) as e:
        pytest.skip(f"Postgres not reachable at {TEST_DATABASE_URL}: {e}")

    # The engine is created when the app is imported, so point it at the
    # test database first.
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL
    from fastapi.testclient import TestClient

    from aecom_task.main import app

    # One client for the whole run: the app's connection pool is tied to the
    # client's event loop. raise_server_exceptions=False turns unhandled
    # errors into 500 responses, as a real server would.
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def client(_app_client):
    asyncio.run(_empty_tables())
    return _app_client


@pytest.fixture
def building_id(client, building_json) -> int:
    """A building created from the sample file."""
    response = client.post("/buildings", json=building_json)
    assert response.status_code == 201, response.text
    return response.json()["id"]
