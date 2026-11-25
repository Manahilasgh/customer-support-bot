"""Turns a source (a URL) into searchable chunks: crawl -> chunk -> embed -> store."""
import logging

from . import repo
from .chunker import chunk_text
from .crawler import UnsafeURL, crawl
from .embeddings import embed_texts

log = logging.getLogger(__name__)


async def ingest_source(
    pool,
    tenant_id: str,
    bot_id: str,
    source_id: str,
    *,
    crawl_fn=crawl,
    embed_fn=embed_texts,
    max_pages: int = 50,
    batch_size: int = 32,
) -> int:
    """Returns the number of chunks stored. On failure, marks the source as failed and returns 0."""
    source = await repo.get_source(pool, tenant_id, source_id)
    if source is None or str(source["bot_id"]) != str(bot_id):
        raise PermissionError("source does not belong to this tenant and bot")

    await repo.set_source_status(pool, tenant_id, source_id, "processing")
    try:
        pages = await crawl_fn(source["location"], max_pages=max_pages)

        items = []  # (content, page_title, page_url)
        for page in pages:
            for piece in chunk_text(page.text):
                items.append((piece, page.title, page.url))
        if not items:
            raise ValueError("No readable content found at this URL")

        embeddings: list[list[float]] = []
        for i in range(0, len(items), batch_size):
            batch = items[i:i + batch_size]
            # the page title is embedded with the text so searches can match on it
            embeddings += await embed_fn([f"{title}\n{content}" for content, title, _ in batch])

        rows = [(c, t, u, e) for (c, t, u), e in zip(items, embeddings)]
        await repo.replace_source_chunks(pool, tenant_id, bot_id, source_id, rows)
        await repo.set_source_status(pool, tenant_id, source_id, "done")
        return len(rows)

    except (UnsafeURL, ValueError) as exc:
        await repo.set_source_status(pool, tenant_id, source_id, "failed", str(exc)[:300])
        return 0
    except Exception:
        log.exception("ingestion failed for source %s", source_id)
        await repo.set_source_status(
            pool, tenant_id, source_id, "failed", "Something went wrong while processing this source"
        )
        return 0
