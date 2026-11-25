"""
Same questions, different model settings, side by side. Finds out whether a stubborn failure is the
prompt, the reasoning setting, the model, or the wording of the question.
  python -m scripts.compare_settings https://fastapi.tiangolo.com eval/fastapi.json ^
      --only "greater than" --only "learn Python" --efforts low,medium,high --models openai/gpt-oss-20b,openai/gpt-oss-120b
Every combination costs one model call per question, so keep the lists short (free-tier limits apply).
"""
import argparse
import asyncio
import json
import os
import uuid

from dotenv import load_dotenv

from app import repo
from app.answer import answer_question
from app.db import close_pool, init_pool
from app.ingest import ingest_source
from app.llm import LLMError
from scripts.evaluate import judge

load_dotenv()


async def main(url, cases_path, only, efforts, models, max_pages, delay) -> None:
    with open(cases_path, encoding="utf-8") as f:
        cases = [c for c in json.load(f) if any(o.lower() in c["q"].lower() for o in only)]
    if not cases:
        print("No questions matched --only. Use words that appear in the question text.")
        return
    models = models or [os.environ["LLM_MODEL"]]
    original = (os.environ.get("LLM_MODEL"), os.environ.get("LLM_REASONING_EFFORT"))

    pool = await init_pool()
    tag = uuid.uuid4().hex[:8]
    tenant_id = await repo.create_tenant(pool, f"dev-test-{tag}")
    try:
        bot_id = await repo.create_bot(pool, tenant_id, f"dev-{tag}", "Compare Bot")
        source_id = await repo.create_source(pool, tenant_id, bot_id, "url", url)
        print(f"Ingesting {url} ...")
        if await ingest_source(pool, tenant_id, bot_id, source_id, max_pages=max_pages) == 0:
            print("Ingestion failed")
            return
        for case in cases:
            print(f"\nQ: {case['q']}   [{case['type']}]")
            for model in models:
                for effort in efforts:
                    os.environ["LLM_MODEL"] = model
                    if effort == "default":
                        os.environ.pop("LLM_REASONING_EFFORT", None)
                    else:
                        os.environ["LLM_REASONING_EFFORT"] = effort
                    try:
                        r = await answer_question(pool, tenant_id, bot_id, case["q"], history=case.get("history"))
                        verdict = "PASS" if judge(case, r) else "FAIL"
                        text = r["answer"].replace("\n", " ")[:90]
                        print(f"  {model:22} {effort:8} {verdict}  {r['reason']:15} {text}")
                    except LLMError as exc:
                        print(f"  {model:22} {effort:8} ERROR  {exc}")
                    await asyncio.sleep(delay)
    finally:
        for key, value in zip(("LLM_MODEL", "LLM_REASONING_EFFORT"), original):
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        await repo.delete_tenant(pool, tenant_id)
        await close_pool()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("cases")
    ap.add_argument("--only", action="append", required=True, help="part of a question; repeat for several")
    ap.add_argument("--efforts", default="default", help="comma list of: default,low,medium,high")
    ap.add_argument("--models", default="", help="comma list of model ids (default: your LLM_MODEL)")
    ap.add_argument("--max-pages", type=int, default=30)
    ap.add_argument("--delay", type=float, default=10.0)
    a = ap.parse_args()
    asyncio.run(main(a.url, a.cases, a.only, a.efforts.split(","), [m for m in a.models.split(",") if m], a.max_pages, a.delay))
