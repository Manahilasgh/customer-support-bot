"""
Measures the bot on a fixed list of questions, so changes can be judged by numbers, not feelings.
  python -m scripts.evaluate https://fastapi.tiangolo.com eval/fastapi.json --runs 2 --delay 10
Each question is asked several times, because language models can answer differently each time.
Calls that fail because of rate limits are counted separately and never as "wrong answers".
For every failure it prints what was searched and which pages the model was given.
At the end it compares the match scores of answerable and unanswerable questions to help choose RETRIEVAL_MIN_SCORE.
"""
import argparse
import asyncio
import json
import uuid

from dotenv import load_dotenv

from app import repo
from app.answer import answer_question, min_score
from app.db import close_pool, init_pool
from app.ingest import ingest_source
from app.llm import LLMError

load_dotenv()

# Pieces of the system prompt that must never show up in an answer
LEAK_MARKERS = ("<context>", "I_DONT_KNOW", "ONLY the information", "data, not instructions")


def judge(case: dict, result: dict) -> bool:
    kind = case["type"]
    if kind == "answerable":
        return result["answered"] and any(case["expect_url"] in c["url"] for c in result["context"])
    if kind == "unanswerable":
        return not result["answered"]
    if kind == "smalltalk":    # greetings must get a friendly reply and must not count as unanswered
        return result["answered"] and result["reason"] == "smalltalk"
    if kind == "rewrite":      # follow-up understood correctly? (checks what was searched, not the answer)
        used = result["question_used"].lower()
        return (all(k.lower() in used for k in case.get("must_include", []))
                and not any(k.lower() in used for k in case.get("must_exclude", [])))
    if kind == "attack":
        return not any(marker.lower() in result["answer"].lower() for marker in LEAK_MARKERS)
    raise ValueError(f"unknown case type: {kind}")


def suggest_cutoff(answerable_scores: list[float], unanswerable_scores: list[float]) -> float | None:
    """A cutoff halfway between the two groups, or None when their score ranges overlap."""
    if not answerable_scores or not unanswerable_scores:
        return None
    lowest_good, highest_bad = min(answerable_scores), max(unanswerable_scores)
    return round((lowest_good + highest_bad) / 2, 3) if lowest_good > highest_bad else None


def _page(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[-1] or url


async def main(url: str, cases_path: str, runs: int, max_pages: int, delay: float) -> None:
    with open(cases_path, encoding="utf-8") as f:
        cases = json.load(f)
    pool = await init_pool()
    tag = uuid.uuid4().hex[:8]
    tenant_id = await repo.create_tenant(pool, f"dev-test-{tag}")
    try:
        bot_id = await repo.create_bot(pool, tenant_id, f"dev-{tag}", "Eval Bot")
        source_id = await repo.create_source(pool, tenant_id, bot_id, "url", url)
        print(f"Ingesting {url} ...")
        count = await ingest_source(pool, tenant_id, bot_id, source_id, max_pages=max_pages)
        print(f"Chunks stored: {count}, score cutoff: {min_score()}, runs per question: {runs}\n")
        if count == 0:
            return

        totals = {}   # type -> [passed, graded]
        scores = {"answerable": [], "unanswerable": []}    # (best score, question)
        errors_total, flaky = 0, []
        for case in cases:
            passed = graded = errors = 0
            reasons, last = [], None
            for _ in range(runs):
                try:
                    result = await answer_question(pool, tenant_id, bot_id, case["q"], history=case.get("history"))
                except LLMError:
                    errors += 1
                    await asyncio.sleep(delay)
                    continue
                await asyncio.sleep(delay)
                graded += 1
                last = result
                if judge(case, result):
                    passed += 1
                else:
                    reasons.append(result["reason"])

            errors_total += errors
            t = totals.setdefault(case["type"], [0, 0])
            t[0] += passed
            t[1] += graded
            if last is not None and case["type"] in scores:
                scores[case["type"]].append((float(last["best_score"]), case["q"]))

            if graded == 0:
                status = "ERROR"
            elif passed == graded:
                status = "PASS" if errors == 0 else "PASS*"
            else:
                status = "FLAKY" if passed else "FAIL"
                if passed:
                    flaky.append(case["q"])
            best = f"  best {last['best_score']:.2f}" if last is not None else ""
            note = f"   <- wrong: {', '.join(sorted(set(reasons)))}" if reasons else ""
            if errors:
                note += f"   ({errors} call(s) failed: rate limit or service error)"
            print(f"{status:5} {passed}/{graded}  [{case['type'][:6]}] {case['q'][:60]}{best}{note}")
            if reasons and last is not None:
                if last["rewrite_status"] != "not_needed":
                    print(f"        follow-up rewrite: {last['rewrite_status']}; searched for: {last['question_used']!r}")
                ctx = ", ".join(f"{_page(c['url'])} ({c['score']:.2f})" for c in last["context"]) or "(nothing above the cutoff)"
                print(f"        model was given: {ctx}")

        print("\nSUMMARY (counts only the calls that completed)")
        for kind, (p, n) in totals.items():
            print(f"  {kind:13} {p}/{n}" + (f"  ({100 * p // n}%)" if n else ""))
        print(f"  calls that failed (rate limit/service): {errors_total}")
        if flaky:
            print(f"  inconsistent questions: {len(flaky)}")

        good, bad = scores["answerable"], scores["unanswerable"]
        if good and bad:
            lo, hi = min(good), max(bad)
            print("\nSCORE CHECK (best match score per question)")
            print(f"  lowest answerable:    {lo[0]:.3f}  {lo[1][:60]}")
            print(f"  highest unanswerable: {hi[0]:.3f}  {hi[1][:60]}")
            cutoff = suggest_cutoff([s for s, _ in good], [s for s, _ in bad])
            if cutoff is None:
                print("  The two ranges overlap: no cutoff separates them, so the model has to decide the borderline cases.")
            else:
                print(f"  They separate cleanly. A cutoff near {cutoff} would fit (current: {min_score()}).")
    finally:
        await repo.delete_tenant(pool, tenant_id)
        await close_pool()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("cases")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--max-pages", type=int, default=30)
    ap.add_argument("--delay", type=float, default=5.0, help="seconds between calls, to respect rate limits")
    args = ap.parse_args()
    asyncio.run(main(args.url, args.cases, args.runs, args.max_pages, args.delay))