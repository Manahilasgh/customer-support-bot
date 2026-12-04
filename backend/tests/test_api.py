import httpx
import pytest
import pytest_asyncio

from app import repo, routes_private, routes_public
from app.auth import current_user
from app.crawler import Page
from app.db import close_pool, init_pool
from app.ingest import ingest_source
from app.llm import LLMError, usage_var
from app.main import app
from app.answer import answer_question
from app.ratelimit import RateLimiter
from tests.test_answer import fake_embed, fake_embed_query, fake_vec, FakeLLM, REFUND, SHIPPING

GOOD = "https://shop.example.com"


async def fake_crawl(url, max_pages=50):
    return [Page("https://x.test/refunds", "Refunds", REFUND), Page("https://x.test/shipping", "Shipping", SHIPPING)]


@pytest_asyncio.fixture
async def world(monkeypatch):
    pool = await init_pool()
    app.state.pool = pool
    a = await repo.create_tenant(pool, "api-test-A")
    b = await repo.create_tenant(pool, "api-test-B")
    who = {"tenant": a}
    app.dependency_overrides[current_user] = lambda: {"user_id": "u", "tenant_id": who["tenant"]}

    # Use the real answer pipeline, but with a fake embedder/LLM (no network, no model download)
    llm = FakeLLM("You can get a full refund within thirty days.")
    seen_histories = []
    llm.seen_histories = seen_histories

    async def fake_llm(messages):
        usage_var.set({"prompt_tokens": 120, "completion_tokens": 30})
        return await llm(messages)

    async def answer(pool_, tenant_id, bot_id, question, history=None):
        seen_histories.append(history)
        return await answer_question(pool_, tenant_id, bot_id, question, history=history,
                                     embed_query_fn=fake_embed_query, llm_fn=fake_llm, min_score_value=0.3)

    monkeypatch.setattr(routes_public, "answer_question", answer)
    monkeypatch.setattr(routes_public, "ip_limiter", RateLimiter(100, 60))
    monkeypatch.setattr(routes_public, "bot_limiter", RateLimiter(100, 60))

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
        yield client, pool, a, b, who, llm
    app.dependency_overrides.clear()
    await repo.delete_tenant(pool, a)
    await repo.delete_tenant(pool, b)
    await close_pool()


async def make_bot(client, domains=(GOOD,)):
    bot = (await client.post("/bots", json={"name": "Shop Bot"})).json()
    if domains:
        await client.patch(f"/bots/{bot['id']}", json={"allowed_domains": list(domains)})
    return bot


async def fill_bot(pool, tenant_id, bot_id):
    src = await repo.create_source(pool, tenant_id, bot_id, "url", "https://x.test")
    await ingest_source(pool, tenant_id, bot_id, src, crawl_fn=fake_crawl, embed_fn=fake_embed)


# ---------------- dashboard endpoints ----------------
async def test_create_and_list_bots_only_shows_own(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    assert len(bot["public_id"]) == 12
    who["tenant"] = b
    assert (await client.get("/bots")).json() == []
    assert (await client.get(f"/bots/{bot['id']}")).status_code == 404


async def test_other_tenant_cannot_modify_bot_or_sources(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    who["tenant"] = b
    assert (await client.patch(f"/bots/{bot['id']}", json={"name": "hacked"})).status_code == 404
    assert (await client.post(f"/bots/{bot['id']}/sources", json={"url": "https://example.com"})).status_code == 404
    assert (await client.get(f"/bots/{bot['id']}/sources")).status_code == 404
    assert (await client.get(f"/bots/{bot['id']}/unanswered")).status_code == 404


async def test_bot_update_validation_and_domain_cleanup(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client, domains=())
    r = await client.patch(f"/bots/{bot['id']}", json={
        "primary_color": "#112233", "allowed_domains": ["https://www.Example.com/pricing", "shop.example.com:8080"]})
    assert r.status_code == 200
    assert r.json()["allowed_domains"] == ["example.com", "shop.example.com"]
    assert (await client.patch(f"/bots/{bot['id']}", json={"primary_color": "red"})).status_code == 422
    assert (await client.patch(f"/bots/{bot['id']}", json={"allowed_domains": ["not a domain"]})).status_code == 422
    assert (await client.patch(f"/bots/{bot['id']}", json={"fallback_email": "nope"})).status_code == 422


async def test_add_source_schedules_ingestion_and_rejects_unsafe_urls(world, monkeypatch):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    scheduled = []

    async def fake_ingest(*args, **kwargs):
        scheduled.append(args)

    monkeypatch.setattr(routes_private, "ingest_source", fake_ingest)
    assert (await client.post(f"/bots/{bot['id']}/sources", json={"url": "http://127.0.0.1:8000/admin"})).status_code == 422
    assert (await client.post(f"/bots/{bot['id']}/sources", json={"url": "ftp://example.com/files"})).status_code == 422

    async def ok(url, allow_private=False):
        return None

    monkeypatch.setattr(routes_private, "check_url_safe", ok)
    r = await client.post(f"/bots/{bot['id']}/sources", json={"url": "https://docs.example.com"})
    assert r.status_code == 202 and r.json()["status"] == "pending"
    assert len(scheduled) == 1
    listing = (await client.get(f"/bots/{bot['id']}/sources")).json()
    assert listing[0]["location"] == "https://docs.example.com" and listing[0]["chunk_count"] == 0


async def test_delete_source_removes_its_chunks(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    await fill_bot(pool, a, bot["id"])
    src = (await client.get(f"/bots/{bot['id']}/sources")).json()[0]
    assert src["chunk_count"] == 2
    assert (await client.delete(f"/bots/{bot['id']}/sources/{src['id']}")).status_code == 204
    assert await pool.fetchval("select count(*) from chunks where bot_id = $1", bot["id"]) == 0
    assert (await client.delete(f"/bots/{bot['id']}/sources/{src['id']}")).status_code == 404


# ---------------- public chat endpoint ----------------
def chat_body(bot, question="what is the refund policy", **extra):
    return {"bot_id": bot["public_id"], "question": question, **extra}


async def test_chat_answers_logs_messages_and_usage(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    await fill_bot(pool, a, bot["id"])
    r = await client.post("/public/chat", json=chat_body(bot), headers={"origin": GOOD})
    assert r.status_code == 200
    data = r.json()
    assert data["answered"] and "refund" in data["answer"]
    assert data["sources"][0]["url"] == "https://x.test/refunds"
    assert "score" not in str(data) and "reason" not in data      # nothing internal leaks out
    rows = await pool.fetch("select role, answered, prompt_tokens, completion_tokens from messages "
                            "where conversation_id = $1 order by created_at", data["conversation_id"])
    assert [r_["role"] for r_ in rows] == ["user", "assistant"]
    assert rows[1]["prompt_tokens"] == 120 and rows[1]["completion_tokens"] == 30


async def test_follow_up_reuses_conversation(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    await fill_bot(pool, a, bot["id"])
    first = (await client.post("/public/chat", json=chat_body(bot), headers={"origin": GOOD})).json()
    second = (await client.post("/public/chat", json=chat_body(bot, conversation_id=first["conversation_id"]),
                                headers={"origin": GOOD})).json()
    assert second["conversation_id"] == first["conversation_id"]
    assert await pool.fetchval("select count(*) from conversations where bot_id = $1", bot["id"]) == 1


async def test_wrong_origin_missing_origin_and_unknown_bot_are_all_403(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    await fill_bot(pool, a, bot["id"])
    for headers in ({"origin": "https://evil.com"}, {"origin": "https://evilshop.example.com.evil.com"},
                    {"origin": "https://notshop.example.com.au"}, {}):
        assert (await client.post("/public/chat", json=chat_body(bot), headers=headers)).status_code == 403
    nobody = {"public_id": "doesnotexist"}
    assert (await client.post("/public/chat", json=chat_body(nobody), headers={"origin": GOOD})).status_code == 403


async def test_subdomains_allowed_but_lookalikes_are_not(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client, domains=("example.com",))
    await fill_bot(pool, a, bot["id"])
    ok = await client.post("/public/chat", json=chat_body(bot), headers={"origin": "https://www.example.com"})
    assert ok.status_code == 200
    bad = await client.post("/public/chat", json=chat_body(bot), headers={"origin": "https://evilexample.com"})
    assert bad.status_code == 403


async def test_bot_without_domains_only_works_from_localhost(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client, domains=())
    await fill_bot(pool, a, bot["id"])
    assert (await client.post("/public/chat", json=chat_body(bot), headers={"origin": "http://localhost:3000"})).status_code == 200
    assert (await client.post("/public/chat", json=chat_body(bot), headers={"origin": GOOD})).status_code == 403


async def test_unanswered_questions_are_listed_for_the_owner(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    await fill_bot(pool, a, bot["id"])
    r = await client.post("/public/chat", json=chat_body(bot, "quantum chromodynamics banana"), headers={"origin": GOOD})
    assert r.json()["answered"] is False
    listing = (await client.get(f"/bots/{bot['id']}/unanswered")).json()
    assert [x["question"] for x in listing] == ["quantum chromodynamics banana"]
    who["tenant"] = b
    assert (await client.get(f"/bots/{bot['id']}/unanswered")).status_code == 404


async def test_monthly_conversation_limit_blocks_new_conversations_only(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    await fill_bot(pool, a, bot["id"])
    await pool.execute("update tenants set monthly_conversation_limit = 1 where id = $1", a)
    first = await client.post("/public/chat", json=chat_body(bot), headers={"origin": GOOD})
    assert first.status_code == 200
    blocked = await client.post("/public/chat", json=chat_body(bot), headers={"origin": GOOD})
    assert blocked.status_code == 429 and "limit_reached" in blocked.text
    cont = await client.post("/public/chat", json=chat_body(bot, conversation_id=first.json()["conversation_id"]),
                             headers={"origin": GOOD})
    assert cont.status_code == 200


async def test_per_visitor_rate_limit(world, monkeypatch):
    client, pool, a, b, who, llm = world
    monkeypatch.setattr(routes_public, "ip_limiter", RateLimiter(2, 60))
    bot = await make_bot(client)
    await fill_bot(pool, a, bot["id"])
    codes = [(await client.post("/public/chat", json=chat_body(bot), headers={"origin": GOOD})).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


async def test_conversation_id_of_another_bot_is_not_reused(world):
    client, pool, a, b, who, llm = world
    bot_a = await make_bot(client)
    await fill_bot(pool, a, bot_a["id"])
    first = (await client.post("/public/chat", json=chat_body(bot_a), headers={"origin": GOOD})).json()
    who["tenant"] = b
    bot_b = await make_bot(client, domains=("other.example.org",))
    r = await client.post("/public/chat", json=chat_body(bot_b, conversation_id=first["conversation_id"]),
                          headers={"origin": "https://other.example.org"})
    assert r.status_code == 200 and r.json()["conversation_id"] != first["conversation_id"]


async def test_llm_outage_gives_503_and_logs_nothing(world, monkeypatch):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    await fill_bot(pool, a, bot["id"])

    async def broken(*args, **kwargs):
        raise LLMError("down")

    monkeypatch.setattr(routes_public, "answer_question", broken)
    r = await client.post("/public/chat", json=chat_body(bot), headers={"origin": GOOD})
    assert r.status_code == 503 and "down" not in r.text
    assert await pool.fetchval("select count(*) from conversations where bot_id = $1", bot["id"]) == 0


async def test_overlong_question_rejected(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    r = await client.post("/public/chat", json=chat_body(bot, "x" * 501), headers={"origin": GOOD})
    assert r.status_code == 422


async def test_cors_public_open_private_restricted(world, monkeypatch):
    client, pool, a, b, who, llm = world
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:3000")
    pre = await client.options("/public/chat", headers={"origin": "https://anything.com", "access-control-request-method": "POST"})
    assert pre.headers["access-control-allow-origin"] == "*"
    dash = await client.options("/bots", headers={"origin": "http://localhost:3000", "access-control-request-method": "GET"})
    assert dash.headers["access-control-allow-origin"] == "http://localhost:3000"
    evil = await client.options("/bots", headers={"origin": "https://evil.com", "access-control-request-method": "GET"})
    assert "access-control-allow-origin" not in evil.headers


async def test_config_for_widget_theme_badge_and_contact(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    await client.patch(f"/bots/{bot['id']}", json={"fallback_email": "help@shop.example.com", "primary_color": "#aa3355"})
    r = await client.get("/public/config", params={"bot_id": bot["public_id"]}, headers={"origin": GOOD})
    assert r.status_code == 200
    assert r.json() == {"name": "Shop Bot", "primary_color": "#aa3355", "show_badge": True,
                        "contact_email": "help@shop.example.com"}
    await pool.execute("update tenants set plan = 'starter' where id = $1", a)
    r = await client.get("/public/config", params={"bot_id": bot["public_id"]}, headers={"origin": GOOD})
    assert r.json()["show_badge"] is False
    assert (await client.get("/public/config", params={"bot_id": bot["public_id"]},
                             headers={"origin": "https://evil.com"})).status_code == 403


async def test_widget_script_is_served_and_demo_is_localhost_only(world):
    client, pool, a, b, who, llm = world
    js = await client.get("/widget.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"]
    assert "data-bot-id" in js.text and "innerHTML" in js.text   # innerHTML only for the static icon
    assert (await client.get("/demo")).status_code == 404        # base url is api.test, not localhost
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as local:
        assert (await local.get("/demo")).status_code == 200


async def test_same_site_get_without_origin_header_uses_referer(world):
    """The /demo page is served by the API itself, so browsers send no Origin on its config GET."""
    client, pool, a, b, who, llm = world
    bot = await make_bot(client, domains=())          # empty list = localhost only
    url = {"bot_id": bot["public_id"]}
    ok = await client.get("/public/config", params=url, headers={"referer": "http://localhost:8000/demo?bot=x"})
    assert ok.status_code == 200
    # Origin wins when present, so a bad Origin cannot be rescued by a good Referer
    bad = await client.get("/public/config", params=url,
                           headers={"origin": "https://evil.com", "referer": "http://localhost:8000/demo"})
    assert bad.status_code == 403
    # a Referer from a site that is not allowed is refused, and so is having neither header
    assert (await client.get("/public/config", params=url, headers={"referer": "https://evil.com/page"})).status_code == 403
    assert (await client.get("/public/config", params=url)).status_code == 403
    # Origin "null" (sandboxed pages) is ignored, then Referer decides
    null = await client.get("/public/config", params=url, headers={"origin": "null", "referer": "https://evil.com/"})
    assert null.status_code == 403


async def test_referer_for_allowed_customer_site_works_for_chat_too(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    await fill_bot(pool, a, bot["id"])
    r = await client.post("/public/chat", json=chat_body(bot), headers={"referer": f"{GOOD}/pricing?x=1"})
    assert r.status_code == 200


async def test_follow_up_receives_the_conversation_so_far(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    await fill_bot(pool, a, bot["id"])
    first = (await client.post("/public/chat", json=chat_body(bot, "what is the refund policy"), headers={"origin": GOOD})).json()
    await client.post("/public/chat", json=chat_body(bot, "how long does it take?", conversation_id=first["conversation_id"]),
                      headers={"origin": GOOD})
    assert llm.seen_histories[0] == []
    assert [m["role"] for m in llm.seen_histories[1]] == ["user", "assistant"]
    assert llm.seen_histories[1][0]["content"] == "what is the refund policy"


async def test_reason_and_score_are_logged_and_listed(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    await fill_bot(pool, a, bot["id"])
    await client.post("/public/chat", json=chat_body(bot, "quantum chromodynamics banana"), headers={"origin": GOOD})
    listing = (await client.get(f"/bots/{bot['id']}/unanswered")).json()
    assert listing[0]["reason"] == "low_score" and listing[0]["best_score"] is not None


async def test_recrawl_reschedules_ingestion_for_the_owner_only(world, monkeypatch):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    await fill_bot(pool, a, bot["id"])
    src = (await client.get(f"/bots/{bot['id']}/sources")).json()[0]
    scheduled = []

    async def fake_ingest(*args, **kwargs):
        scheduled.append(args)

    monkeypatch.setattr(routes_private, "ingest_source", fake_ingest)
    ok = await client.post(f"/bots/{bot['id']}/sources/{src['id']}/recrawl")
    assert ok.status_code == 202 and len(scheduled) == 1
    await pool.execute("update sources set status = 'processing' where id = $1", src["id"])
    assert (await client.post(f"/bots/{bot['id']}/sources/{src['id']}/recrawl")).status_code == 409
    who["tenant"] = b
    assert (await client.post(f"/bots/{bot['id']}/sources/{src['id']}/recrawl")).status_code == 404


async def test_greeting_is_answered_and_never_listed_as_unanswered(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)
    await fill_bot(pool, a, bot["id"])
    r = await client.post("/public/chat", json=chat_body(bot, "hi"), headers={"origin": GOOD})
    assert r.status_code == 200 and r.json()["answered"] is True and "help" in r.json()["answer"].lower()
    assert llm.calls == []                                            # no model call was spent on it
    assert (await client.get(f"/bots/{bot['id']}/unanswered")).json() == []
    row = await pool.fetchrow("select reason, answered from messages where role = 'user' and conversation_id = $1",
                              r.json()["conversation_id"])
    assert row["reason"] == "smalltalk" and row["answered"] is True


async def test_questions_to_a_bot_with_no_content_are_not_listed_as_unanswered(world):
    client, pool, a, b, who, llm = world
    bot = await make_bot(client)                      # nothing added yet, like a crawl that is still running
    r = await client.post("/public/chat", json=chat_body(bot, "what is fastapi"), headers={"origin": GOOD})
    assert r.status_code == 200 and r.json()["answered"] is False and "set up" in r.json()["answer"]
    assert llm.calls == []
    assert (await client.get(f"/bots/{bot['id']}/unanswered")).json() == []
    row = await pool.fetchrow("select reason from messages where role = 'user' and conversation_id = $1",
                              r.json()["conversation_id"])
    assert row["reason"] == "no_knowledge"