"""Proves tenant A can never read or write tenant B's data."""
import pytest
import pytest_asyncio
from app import repo
from app.db import init_pool, close_pool

DIM = 384


def unit(i: int) -> list[float]:
    v = [0.0] * DIM
    v[i] = 1.0
    return v


@pytest_asyncio.fixture
async def world():
    pool = await init_pool()
    a = await repo.create_tenant(pool, "test-tenant-A")
    b = await repo.create_tenant(pool, "test-tenant-B")
    bot_a = await repo.create_bot(pool, a, "test-pub-a", "Bot A")
    bot_b = await repo.create_bot(pool, b, "test-pub-b", "Bot B")
    src_a = await repo.create_source(pool, a, bot_a, "url", "https://a.example/docs")
    src_b = await repo.create_source(pool, b, bot_b, "url", "https://b.example/docs")
    await repo.add_chunk(pool, a, bot_a, src_a, "A secret refund policy", unit(0))
    await repo.add_chunk(pool, b, bot_b, src_b, "B secret pricing", unit(1))
    yield pool, a, b, bot_a, bot_b
    await repo.delete_tenant(pool, a)
    await repo.delete_tenant(pool, b)
    await close_pool()


async def test_search_only_returns_own_chunks(world):
    pool, a, b, bot_a, bot_b = world
    rows = await repo.search_chunks(pool, a, bot_a, unit(1))
    assert [r["content"] for r in rows] == ["A secret refund policy"]


async def test_tenant_cannot_search_other_tenants_bot(world):
    pool, a, b, bot_a, bot_b = world
    rows = await repo.search_chunks(pool, a, bot_b, unit(1))  # A's id, B's bot
    assert rows == []


async def test_tenant_cannot_read_other_tenants_bot(world):
    pool, a, b, bot_a, bot_b = world
    assert await repo.get_bot(pool, a, bot_b) is None


async def test_tenant_cannot_attach_source_to_other_tenants_bot(world):
    pool, a, b, bot_a, bot_b = world
    with pytest.raises(PermissionError):
        await repo.create_source(pool, a, bot_b, "url", "https://evil.example")
