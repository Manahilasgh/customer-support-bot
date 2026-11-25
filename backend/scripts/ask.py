"""
Try the whole product on a real site, no login needed:
  python -m scripts.ask https://docs.example.com --max-pages 30
It crawls, embeds and stores the site under a temporary test tenant, then lets you ask
questions and shows the bot's answer, its sources and the top match score.
Add --debug to also print the raw top-5 chunks. Test data is deleted when you quit.
"""
import argparse
import asyncio
import uuid

from dotenv import load_dotenv

from app import repo
from app.answer import answer_question, min_score
from app.db import close_pool, init_pool
from app.embeddings import embed_query
from app.ingest import ingest_source
from app.llm import LLMError

load_dotenv()


async def main(url: str, max_pages: int, debug: bool, show_context: bool = False) -> None:
    pool = await init_pool()
    tag = uuid.uuid4().hex[:8]
    tenant_id = await repo.create_tenant(pool, f"dev-test-{tag}")
    try:
        bot_id = await repo.create_bot(pool, tenant_id, f"dev-{tag}", "Dev Bot")
        source_id = await repo.create_source(pool, tenant_id, bot_id, "url", url)
        print(f"Crawling and embedding {url} ...")
        count = await ingest_source(pool, tenant_id, bot_id, source_id, max_pages=max_pages)
        source = await repo.get_source(pool, tenant_id, source_id)
        print(f"Status: {source['status']}, chunks stored: {count}, score cutoff: {min_score()}")
        if source["error"]:
            print("Error:", source["error"])
        if count == 0:
            return

        history = []     # remembered across questions, like a real chat, so follow-ups like "and for it?" work
        while True:
            question = input("\nAsk a question (empty to quit): ").strip()
            if not question:
                break
            try:
                result = await answer_question(pool, tenant_id, bot_id, question, history=history[-4:])
            except (LLMError, ValueError) as exc:
                print("Error:", exc)
                continue
            history += [{"role": "user", "content": question}, {"role": "assistant", "content": result["answer"]}]
            if result["rewrite_status"] != "not_needed":
                print(f"  (follow-up rewrite: {result['rewrite_status']}; searched for: {result['question_used']!r})")
            print(f"\nBOT ({'answered' if result['answered'] else 'DID NOT KNOW'}, "
                  f"reason: {result['reason']}, best score {result['best_score']:.3f}):")
            if debug:
                rows = await repo.search_chunks(pool, tenant_id, bot_id, await embed_query(result["question_used"]), limit=5)
                print(f"  top matches for what it searched ({result['question_used']!r}):")
                for i, r in enumerate(rows, 1):
                    print(f"    #{i} score {r['score']:.3f} {r['page_url']}")
                print("  chunks given to the model (score above the cutoff):")
                for c in result["context"]:
                    print(f"    {c['score']:.3f} {c['url']}")
            if show_context:
                print("  ---- exact text the model was given ----")
                print(result["context_text"] or "  (nothing: no chunk scored above the cutoff)")
                print("  ---- end ----")
            print(result["answer"])
            for s in result["sources"]:
                print("  source:", s["url"])
    finally:
        await repo.delete_tenant(pool, tenant_id)
        await close_pool()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--max-pages", type=int, default=30)
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--show-context", action="store_true", help="print the exact text given to the model")
    args = ap.parse_args()
    asyncio.run(main(args.url, args.max_pages, args.debug, args.show_context))
