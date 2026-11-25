import hashlib
import math
import re

import pytest
import pytest_asyncio

from app import repo
from app.crawler import Page, UnsafeURL
from app.db import close_pool, init_pool
from app.ingest import ingest_source

DIM = 384


def fake_vec(text: str) -> list[float]:
    """Deterministic stand-in for the real model: a normalized bag of words."""
    v = [0.0] * DIM
    for w in re.findall(r"[a-z]+", text.lower()):
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


async def fake_embed(texts):
    return [fake_vec(t) for t in texts]


REFUND = "Refund policy. Customers can request a full refund within thirty days of purchase from the billing page. " * 5
SHIPPING = "Shipping times. Orders are shipped within two business days and arrive in five to seven days. " * 5


async def fake_crawl(url, max_pages=50):
    return [Page("https://x.test/refunds", "Refunds", REFUND), Page("https://x.test/shipping", "Shipping", SHIPPING)]


@pytest_asyncio.fixture
async def world():
    pool = await init_pool()
    a = await repo.create_tenant(pool, "ingest-test-A")
    b = await repo.create_tenant(pool, "ingest-test-B")
    bot = await repo.create_bot(pool, a, "ingest-pub-a", "Bot A")
    src = await repo.create_source(pool, a, bot, "url", "https://x.test")
    yield pool, a, b, bot, src
    await repo.delete_tenant(pool, a)
    await repo.delete_tenant(pool, b)
    await close_pool()


async def test_ingest_stores_chunks_and_marks_done(world):
    pool, a, b, bot, src = world
    count = await ingest_source(pool, a, bot, src, crawl_fn=fake_crawl, embed_fn=fake_embed)
    assert count == 2
    assert (await repo.get_source(pool, a, src))["status"] == "done"


async def test_reingest_replaces_instead_of_duplicating(world):
    pool, a, b, bot, src = world
    await ingest_source(pool, a, bot, src, crawl_fn=fake_crawl, embed_fn=fake_embed)
    await ingest_source(pool, a, bot, src, crawl_fn=fake_crawl, embed_fn=fake_embed)
    total = await pool.fetchval("select count(*) from chunks where source_id = $1", src)
    assert total == 2


async def test_search_finds_the_relevant_chunk_first(world):
    pool, a, b, bot, src = world
    await ingest_source(pool, a, bot, src, crawl_fn=fake_crawl, embed_fn=fake_embed)
    rows = await repo.search_chunks(pool, a, bot, fake_vec("what is the refund policy"))
    assert rows[0]["page_url"] == "https://x.test/refunds"
    assert rows[0]["score"] > rows[1]["score"]


async def test_failed_crawl_marks_source_failed_with_message(world):
    pool, a, b, bot, src = world

    async def blocked(url, max_pages=50):
        raise UnsafeURL("blocked non-public address for internal.test")

    assert await ingest_source(pool, a, bot, src, crawl_fn=blocked, embed_fn=fake_embed) == 0
    row = await repo.get_source(pool, a, src)
    assert row["status"] == "failed" and "blocked" in row["error"]


async def test_empty_site_fails_cleanly(world):
    pool, a, b, bot, src = world

    async def empty(url, max_pages=50):
        return []

    assert await ingest_source(pool, a, bot, src, crawl_fn=empty, embed_fn=fake_embed) == 0
    assert (await repo.get_source(pool, a, src))["status"] == "failed"


async def test_other_tenant_cannot_ingest_into_this_source(world):
    pool, a, b, bot, src = world
    with pytest.raises(PermissionError):
        await ingest_source(pool, b, bot, src, crawl_fn=fake_crawl, embed_fn=fake_embed)
    assert await pool.fetchval("select count(*) from chunks where source_id = $1", src) == 0
