"""
Guards against the multi-tenant search problem found with approximate vector indexes.
The first test is the real protection: it fails if an HNSW/IVFFlat index is ever added to chunks.
The second is a sanity check of results; whether Postgres picks a bad plan depends on its statistics,
so it can pass even with such an index present.
"""
import random

import pytest_asyncio

from app import repo
from app.db import close_pool, init_pool

DIM = 384


@pytest_asyncio.fixture
async def pool():
    p = await init_pool()
    yield p
    await close_pool()


async def test_no_approximate_vector_index_on_chunks(pool):
    rows = await pool.fetch("select indexdef from pg_indexes where tablename = 'chunks'")
    bad = [r["indexdef"] for r in rows if "hnsw" in r["indexdef"].lower() or "ivfflat" in r["indexdef"].lower()]
    assert bad == [], f"approximate index would starve small tenants: {bad}"


async def test_small_tenant_gets_full_results_next_to_a_big_one(pool):
    rng = random.Random(7)
    big = await repo.create_tenant(pool, "scale-test-big")
    small = await repo.create_tenant(pool, "scale-test-small")
    try:
        bot_big = await repo.create_bot(pool, big, "scale-pub-big", "Big")
        bot_small = await repo.create_bot(pool, small, "scale-pub-small", "Small")
        src_big = await repo.create_source(pool, big, bot_big, "url", "https://big.test")
        src_small = await repo.create_source(pool, small, bot_small, "url", "https://small.test")

        query = [1.0 if i == 1 else 0.0 for i in range(DIM)]
        near = lambda: [1.0 if i == 1 else rng.random() * 0.3 for i in range(DIM)]   # same topic as the query
        far = lambda: [rng.random() - 0.5 for _ in range(DIM)]                      # unrelated topics
        await repo.replace_source_chunks(pool, big, bot_big, src_big,
                                         [(f"big {i}", "t", "https://big.test/", near()) for i in range(1500)])
        await repo.replace_source_chunks(pool, small, bot_small, src_small,
                                         [(f"small {i}", "t", "https://small.test/", far()) for i in range(20)])
        await pool.execute("analyze chunks")

        results = await repo.search_chunks(pool, small, bot_small, query, limit=5)
        assert len(results) == 5
        assert all(r["content"].startswith("small") for r in results)    # and never the big tenant's data
    finally:
        await repo.delete_tenant(pool, big)
        await repo.delete_tenant(pool, small)
