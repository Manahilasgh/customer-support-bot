"""Try the crawler on a real site:  python -m scripts.try_crawl https://docs.example.com --max-pages 20"""
import argparse
import asyncio

from app.chunker import chunk_text
from app.crawler import crawl


async def main(url: str, max_pages: int) -> None:
    pages = await crawl(url, max_pages=max_pages)
    total_chunks = 0
    for p in pages:
        chunks = chunk_text(p.text)
        total_chunks += len(chunks)
        print(f"- {p.url}\n  title: {p.title}\n  words: {len(p.text.split())}, chunks: {len(chunks)}")
        print(f"  preview: {p.text[:200]!r}\n")
    print(f"Pages kept: {len(pages)}, total chunks: {total_chunks}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--max-pages", type=int, default=20)
    args = ap.parse_args()
    asyncio.run(main(args.url, args.max_pages))
