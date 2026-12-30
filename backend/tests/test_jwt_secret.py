"""
The key that signs login tokens must never be a value published in the repo.

Run:  pytest backend/tests/test_jwt_secret.py -v
"""
import asyncio
import re
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core import security
from app.core.config import Settings, settings
from app.core.database import Base
from app.core.jwt_secret import PUBLISHED_VALUES, resolve_jwt_secret

OWN_KEY = "k" * 64


@pytest.fixture()
def resolve(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db")
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def run(value):
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        return await resolve_jwt_secret(value, maker)

    yield lambda value: asyncio.run(run(value))
    asyncio.run(engine.dispose())


def test_own_key_is_used(resolve):
    assert resolve(OWN_KEY) == OWN_KEY


@pytest.mark.parametrize("value", ["", "  ", *sorted(PUBLISHED_VALUES)])
def test_published_or_empty_key_is_replaced(resolve, value):
    key = resolve(value)
    assert key not in PUBLISHED_VALUES
    assert len(key) >= 64
    assert resolve(value) == key  # survives a restart


def test_two_installations_get_different_keys(tmp_path):
    keys = set()
    for name in ("a", "b"):
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/{name}.db")

        async def run():
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            key = await resolve_jwt_secret("", async_sessionmaker(engine))
            await engine.dispose()
            return key

        keys.add(asyncio.run(run()))
    assert len(keys) == 2


def test_empty_key_never_signs_or_verifies(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", OWN_KEY)
    token = security.create_access_token({"sub": "1"})
    assert security.verify_token(token)["sub"] == "1"

    monkeypatch.setattr(settings, "jwt_secret", "")
    assert security.verify_token(token) is None
    with pytest.raises(RuntimeError):
        security.create_access_token({"sub": "1"})


def test_repository_ships_no_usable_key(monkeypatch):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    assert Settings(_env_file=None).jwt_secret == ""

    root = Path(__file__).resolve().parents[2]
    files = [*root.glob("docker-compose*.yml"), root / ".env.example"]
    if not files[0].exists():
        pytest.skip("compose files are not part of this checkout")
    for file in files:
        for value in re.findall(r"^[\s-]*JWT_SECRET=(.*)$", file.read_text(), re.M):
            assert value in ("", "${JWT_SECRET:-}"), file.name
