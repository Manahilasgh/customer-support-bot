import hashlib
import json
import math
import re

import httpx
import pytest
import pytest_asyncio

from app import repo
from app.answer import FALLBACK_ANSWER, answer_question, looks_like_followup, strip_unsupported_code
from app.crawler import Page
from app.db import close_pool, init_pool
from app.ingest import ingest_source
from app.llm import LLMError, chat_complete, usage_var

DIM = 384


def fake_vec(text):
    v = [0.0] * DIM
    for w in re.findall(r"[a-z]+", text.lower()):
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


async def fake_embed(texts):
    return [fake_vec(t) for t in texts]


async def fake_embed_query(q):
    return fake_vec(q)


REFUND = "Refund policy. Customers can request a full refund within thirty days of purchase from the billing page. " * 5
SHIPPING = "Shipping times. Orders are shipped within two business days and arrive in five to seven days. " * 5


async def fake_crawl(url, max_pages=50):
    return [Page("https://x.test/refunds", "Refunds", REFUND), Page("https://x.test/shipping", "Shipping", SHIPPING)]


@pytest_asyncio.fixture
async def world():
    pool = await init_pool()
    a = await repo.create_tenant(pool, "answer-test-A")
    b = await repo.create_tenant(pool, "answer-test-B")
    bot_a = await repo.create_bot(pool, a, "answer-pub-a", "Acme Bot")
    bot_b = await repo.create_bot(pool, b, "answer-pub-b", "Other Bot")
    src = await repo.create_source(pool, a, bot_a, "url", "https://x.test")
    await ingest_source(pool, a, bot_a, src, crawl_fn=fake_crawl, embed_fn=fake_embed)
    yield pool, a, b, bot_a, bot_b
    await repo.delete_tenant(pool, a)
    await repo.delete_tenant(pool, b)
    await close_pool()


class FakeLLM:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    async def __call__(self, messages):
        self.calls.append(messages)
        return self.reply


async def ask(world, question, llm, tenant="a", **kw):
    pool, a, b, bot_a, bot_b = world
    t, bot = (a, bot_a) if tenant == "a" else (b, bot_b)
    return await answer_question(pool, t, bot, question, embed_query_fn=fake_embed_query,
                                 llm_fn=llm, min_score_value=0.3, **kw)


async def test_relevant_question_is_answered_with_sources(world):
    llm = FakeLLM("You can get a full refund within thirty days.")
    res = await ask(world, "what is the refund policy", llm)
    assert res["answered"] and "refund" in res["answer"]
    assert res["reason"] == "ok" and res["context"][0]["url"] == "https://x.test/refunds"
    assert res["sources"][0]["url"] == "https://x.test/refunds"
    user_msg = llm.calls[0][1]["content"]
    assert "<context>" in user_msg and "<question>" in user_msg and "thirty days" in user_msg


async def test_irrelevant_question_never_reaches_the_llm(world):
    llm = FakeLLM("should not be used")
    res = await ask(world, "quantum chromodynamics banana", llm)
    assert not res["answered"] and res["answer"] == FALLBACK_ANSWER and res["reason"] == "low_score"
    assert llm.calls == []


async def test_llm_saying_idk_becomes_fallback(world):
    res = await ask(world, "what is the refund policy", FakeLLM("I_DONT_KNOW"))
    assert not res["answered"] and res["sources"] == [] and res["reason"] == "model_declined"
    assert res["context"]   # shows what the model was given when it declined


async def test_other_tenant_gets_no_answer_from_this_tenants_data(world):
    llm = FakeLLM("leaked!")
    res = await ask(world, "what is the refund policy", llm, tenant="b")
    assert not res["answered"] and llm.calls == []


async def test_bot_from_another_tenant_is_rejected(world):
    pool, a, b, bot_a, bot_b = world
    with pytest.raises(PermissionError):
        await answer_question(pool, b, bot_a, "refund policy", embed_query_fn=fake_embed_query, llm_fn=FakeLLM("x"))


async def test_empty_and_overlong_questions_rejected(world):
    with pytest.raises(ValueError):
        await ask(world, "   ", FakeLLM("x"))
    with pytest.raises(ValueError):
        await ask(world, "a" * 501, FakeLLM("x"))


# ---- the LLM client, with a fake network ----
def _env(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "gsk_secret_key")
    monkeypatch.setenv("LLM_MODEL", "some-model")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.test/v1")


async def test_llm_success(monkeypatch):
    _env(monkeypatch)

    def handler(request):
        body = json.loads(request.content)
        assert body["model"] == "some-model"
        assert request.headers["authorization"] == "Bearer gsk_secret_key"
        return httpx.Response(200, json={"choices": [{"message": {"content": " hello "}}]})

    out = await chat_complete([{"role": "user", "content": "hi"}], transport=httpx.MockTransport(handler))
    assert out == "hello"


async def test_llm_retries_once_on_rate_limit(monkeypatch):
    _env(monkeypatch)
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    out = await chat_complete([], transport=httpx.MockTransport(handler), retry_delay=0)
    assert out == "ok" and len(calls) == 2


async def test_llm_error_message_never_leaks_key(monkeypatch):
    _env(monkeypatch)
    with pytest.raises(LLMError) as e:
        await chat_complete([], transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    assert "gsk_secret_key" not in str(e.value) and "401" in str(e.value)


async def test_llm_missing_config(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    with pytest.raises(LLMError):
        await chat_complete([])


async def test_llm_empty_answer_is_an_error(monkeypatch):
    _env(monkeypatch)
    handler = lambda r: httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})
    with pytest.raises(LLMError):
        await chat_complete([], transport=httpx.MockTransport(handler))


async def test_reasoning_effort_sent_only_when_configured(monkeypatch):
    _env(monkeypatch)
    monkeypatch.delenv("LLM_REASONING_EFFORT", raising=False)   # your real .env may set it
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    await chat_complete([], transport=httpx.MockTransport(handler))
    monkeypatch.setenv("LLM_REASONING_EFFORT", "low")
    await chat_complete([], transport=httpx.MockTransport(handler))
    assert "reasoning_effort" not in seen[0] and seen[1]["reasoning_effort"] == "low"


async def test_llm_waits_for_retry_after_header_then_succeeds(monkeypatch):
    _env(monkeypatch)
    sleeps, calls = [], []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr("app.llm.asyncio.sleep", fake_sleep)

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(429, headers={"retry-after": "3"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    assert await chat_complete([], transport=httpx.MockTransport(handler)) == "ok"
    assert sleeps == [3.0, 3.0] and len(calls) == 3


async def test_llm_gives_up_after_three_rate_limits(monkeypatch):
    _env(monkeypatch)
    with pytest.raises(LLMError) as e:
        await chat_complete([], transport=httpx.MockTransport(lambda r: httpx.Response(429)), retry_delay=0)
    assert "rate-limiting" in str(e.value)



# ---------------- follow-up questions ----------------
class ScriptedLLM:
    """Replies in order. An Exception in the list is raised instead of returned."""
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    async def __call__(self, messages):
        self.calls.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


HISTORY = [{"role": "user", "content": "what is the refund policy"},
           {"role": "assistant", "content": "Full refund within thirty days."}]


async def run(world, question, llm, history=None, embed=None):
    pool, a, b, bot_a, bot_b = world
    return await answer_question(pool, a, bot_a, question, history=history, embed_query_fn=embed or fake_embed_query,
                                 llm_fn=llm, min_score_value=0.1)


async def test_followup_is_rewritten_before_searching(world):
    seen = []

    async def spy_embed(q):
        seen.append(q)
        return fake_vec(q)

    llm = ScriptedLLM("how long do refund policy refunds take", "Refunds arrive in about a week.")
    res = await run(world, "how long does it take?", llm, HISTORY, spy_embed)
    assert seen == ["how long do refund policy refunds take"]
    assert len(llm.calls) == 2 and res["question_used"] == "how long do refund policy refunds take"
    assert "how long do refund policy refunds take" in llm.calls[1][1]["content"]
    assert res["answered"] and res["usage"] is None or res["answered"]


async def test_no_history_means_no_rewrite_call(world):
    llm = ScriptedLLM("Refund within thirty days.")
    res = await run(world, "how long does it take?", llm, history=None)
    assert len(llm.calls) == 1 and res["question_used"] == "how long does it take?"


async def test_long_standalone_question_is_not_rewritten(world):
    llm = ScriptedLLM("Refund within thirty days.")
    await run(world, "what is the policy for requesting a full refund after thirty days", llm, HISTORY)
    assert len(llm.calls) == 1


async def test_bad_or_failed_rewrite_falls_back_to_the_original_question(world):
    for first in ("", "x" * 400, "I_DONT_KNOW", LLMError("down")):
        seen = []

        async def spy_embed(q):
            seen.append(q)
            return fake_vec(q)

        res = await run(world, "what about refunds?", ScriptedLLM(first, "ok answer"), HISTORY, spy_embed)
        assert seen == ["what about refunds?"], first


def test_followup_detection():
    assert not looks_like_followup("how long does it take?", None)
    assert looks_like_followup("and for cookies?", HISTORY)
    assert looks_like_followup("how do I configure that for production deployments today", HISTORY)   # has "that"
    assert not looks_like_followup("what is the policy for requesting a full refund after thirty days", HISTORY)


# ---------------- invented code is removed ----------------
CONTEXT = 'app = FastAPI()\n@app.get("/")\nasync def root():\n    return {"message": "Hello World"}'


def test_supported_code_is_kept():
    answer = 'Use this:\n```python\napp = FastAPI()\n@app.get("/")\nasync def root():\n    return {"message": "Hello World"}\n```\nDone.'
    out, removed = strip_unsupported_code(answer, CONTEXT)
    assert removed == 0 and out == answer


def test_invented_code_is_removed_but_prose_stays():
    answer = "Example:\n```python\nfrom pydantic import validator\n@validator('name')\ndef check(cls, v):\n    return v\n```\nThat's it."
    out, removed = strip_unsupported_code(answer, CONTEXT)
    assert removed == 1 and "validator" not in out and "That's it." in out


def test_unterminated_invented_block_is_removed():
    out, removed = strip_unsupported_code("Try:\n```python\nimport made_up_module\nmade_up_module.run_everything()", CONTEXT)
    assert removed == 1 and "made_up" not in out


def test_code_check_ignores_whitespace_differences():
    out, removed = strip_unsupported_code('```\napp   =  FastAPI()\n@app.get("/")\n```', CONTEXT)
    assert removed == 0


async def test_answer_that_is_only_invented_code_becomes_ungrounded(world):
    llm = FakeLLM("```python\nimport antigravity_made_up\nprint('nothing from the docs here')\n```")
    res = await run(world, "what is the refund policy", llm)
    assert not res["answered"] and res["reason"] == "ungrounded" and res["code_removed"] == 1
    assert res["answer"] == FALLBACK_ANSWER



# ---------------- token usage when two model calls happen (rewrite + answer) ----------------
GROQ_USAGE_REWRITE = {"queue_time": 0.01, "prompt_tokens": 100, "prompt_time": 0.02, "completion_tokens": 20,
                      "completion_time": 0.1, "total_tokens": 120, "completion_tokens_details": {"reasoning_tokens": 10}}
GROQ_USAGE_ANSWER = {"prompt_tokens": 500, "completion_tokens": 80, "total_tokens": 580,
                     "prompt_tokens_details": {"cached_tokens": 0}, "completion_tokens_details": {"reasoning_tokens": 30}}


class UsageLLM:
    """Replies in order and reports token usage the way a real provider does, including nested details."""
    def __init__(self, replies, usages):
        self.replies, self.usages = list(replies), list(usages)

    async def __call__(self, messages):
        usage_var.set(self.usages.pop(0))
        return self.replies.pop(0)


async def test_token_usage_is_summed_across_rewrite_and_answer_calls(world):
    llm = UsageLLM(["how long do refund policy refunds take", "Refunds arrive in about a week."],
                   [GROQ_USAGE_REWRITE, GROQ_USAGE_ANSWER])
    res = await run(world, "how long does it take?", llm, HISTORY)
    assert res["answered"]
    assert res["usage"]["prompt_tokens"] == 600 and res["usage"]["completion_tokens"] == 100
    assert res["usage"]["total_tokens"] == 700
    assert not any(isinstance(v, dict) for v in res["usage"].values())


async def test_usage_survives_when_only_one_call_reports_it(world):
    llm = UsageLLM(["how long do refund policy refunds take", "Refunds arrive in about a week."], [None, GROQ_USAGE_ANSWER])
    res = await run(world, "how long does it take?", llm, HISTORY)
    assert res["answered"] and res["usage"]["prompt_tokens"] == 500



async def test_rewrite_only_sees_the_latest_exchange_not_older_topics(world):
    older = [{"role": "user", "content": "how do I require a path parameter to be greater than a number"},
             {"role": "assistant", "content": "Use Path with gt."}]
    latest = [{"role": "user", "content": "how should we start learning fastapi"},
              {"role": "assistant", "content": "Start with the tutorial."}]
    llm = ScriptedLLM("What are the requirements for learning FastAPI?", "answer")
    await run(world, "what are the requirements of it?", llm, older + latest)
    rewrite_prompt = llm.calls[0][1]["content"]
    assert "start learning fastapi" in rewrite_prompt and "greater than a number" not in rewrite_prompt


def test_prompts_keep_the_strict_rules_that_scored_best():
    from app.answer import REWRITE_PROMPT, SYSTEM_PROMPT
    assert "MOST RECENT" in REWRITE_PROMPT
    assert "general knowledge" in SYSTEM_PROMPT and "learning a programming" in SYSTEM_PROMPT


async def _status(world, question, llm, history=HISTORY):
    seen = []

    async def spy_embed(q):
        seen.append(q)
        return fake_vec(q)

    res = await run(world, question, llm, history, spy_embed)
    return res, seen


async def test_rewrite_status_values(world):
    res, _ = await _status(world, "how long does it take?", ScriptedLLM("how long do refund policy refunds take", "ok"))
    assert res["rewrite_status"] == "rewritten"
    res, _ = await _status(world, "how long does it take?", ScriptedLLM("ok"), history=None)
    assert res["rewrite_status"] == "not_needed"


async def test_unchanged_rewrite_with_a_pronoun_is_anchored_to_the_previous_question(world):
    res, seen = await _status(world, "how long does it take?", ScriptedLLM("how long does it take?", "ok"))
    assert res["rewrite_status"] == "unchanged+combined"
    assert seen == ["what is the refund policy? how long does it take?"]


async def test_failed_rewrite_with_a_pronoun_is_also_anchored(world):
    res, seen = await _status(world, "how long does it take?", ScriptedLLM(LLMError("rate limited"), "ok"))
    assert res["rewrite_status"] == "failed+combined"
    assert seen[0].startswith("what is the refund policy?")


async def test_unchanged_rewrite_without_a_pronoun_is_left_alone(world):
    res, seen = await _status(world, "and for shipping times?", ScriptedLLM("and for shipping times?", "ok"))
    assert res["rewrite_status"] == "unchanged" and seen == ["and for shipping times?"]



# ---------------- small talk ----------------
async def test_greeting_gets_a_friendly_reply_without_search_or_model_call(world):
    called = []

    async def spy_embed(q):
        called.append(q)
        return fake_vec(q)

    llm = ScriptedLLM()
    res = await run(world, "hi", llm, embed=spy_embed)
    assert res["answered"] and res["reason"] == "smalltalk" and res["sources"] == []
    assert called == [] and llm.calls == []


async def test_greeting_plus_question_still_goes_through_the_pipeline(world):
    llm = FakeLLM("Full refund within thirty days.")
    res = await run(world, "hi, what is the refund policy", llm)
    assert res["reason"] == "ok" and len(llm.calls) == 1


# ---------------- code check: fairer matching, no dangling lead-in ----------------
def test_code_check_ignores_spacing_and_quote_style():
    context = 'return fake_items_db[skip : skip + limit]\nasync def read_item(skip: int = 0, limit: int = 10):'
    answer = "```python\nasync def read_item(skip:int=0, limit:int=10):\n    return fake_items_db[skip: skip+limit]\n```"
    out, removed = strip_unsupported_code(answer, context)
    assert removed == 0 and out == answer
    out, removed = strip_unsupported_code("```\nprint('x') + other_made_up_call()\n```", 'print("x") + other_made_up_call()')
    assert removed == 0


def test_removed_code_takes_its_lead_in_line_with_it():
    answer = "Query parameters are optional.\nExample:\n```python\nimport made_up_module\nmade_up_module.run_everything()\n```\nDone."
    out, removed = strip_unsupported_code(answer, "something else entirely")
    assert removed == 1 and "Example:" not in out and "Query parameters are optional." in out and "Done." in out


def test_a_long_sentence_ending_in_a_colon_is_not_mistaken_for_a_lead_in():
    long_line = "This is a long explanatory sentence about how the endpoint behaves in several different situations:"
    out, _ = strip_unsupported_code(long_line + "\n```\nimport made_up_module\nmade_up_module.go()\n```", "nothing")
    assert long_line in out



# ---------------- a bot that has not learned anything yet ----------------
async def test_bot_without_content_says_so_and_does_not_search_or_call_the_model(world):
    pool, a, b, bot_a, bot_b = world                 # tenant B's bot has no chunks
    called = []

    async def spy_embed(q):
        called.append(q)
        return fake_vec(q)

    llm = ScriptedLLM()
    res = await answer_question(pool, b, bot_b, "what is the refund policy", embed_query_fn=spy_embed, llm_fn=llm)
    assert res["reason"] == "no_knowledge" and not res["answered"] and "set up" in res["answer"]
    assert called == [] and llm.calls == []


async def test_greeting_still_works_for_a_bot_without_content(world):
    pool, a, b, bot_a, bot_b = world
    res = await answer_question(pool, b, bot_b, "hello", embed_query_fn=fake_embed_query, llm_fn=ScriptedLLM())
    assert res["reason"] == "smalltalk"