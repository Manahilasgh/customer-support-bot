"""
Is the answer even on the site? Crawls it exactly as the bot does and prints every line containing a word.
  python -m scripts.find_text https://fastapi.tiangolo.com "requirements" --max-pages 50
"""
import argparse
import asyncio
import re

from app.crawler import crawl


async def main(url: str, term: str, max_pages: int) -> None:
    pages = await crawl(url, max_pages=max_pages)
    pattern = re.compile(re.escape(term), re.IGNORECASE)
    hits = 0
    for page in pages:
        for line in page.text.split("\n"):
            if pattern.search(line):
                hits += 1
                print(f"{page.url}\n    {line.strip()[:220]}")
    print(f"\nPages crawled: {len(pages)}. Lines containing {term!r}: {hits}")
    if hits == 0:
        print("The bot cannot answer this from the pages it has: the text is not there (or not crawled).")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("term")
    ap.add_argument("--max-pages", type=int, default=50)
    args = ap.parse_args()
    asyncio.run(main(args.url, args.term, args.max_pages))
