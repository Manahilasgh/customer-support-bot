"""
Endpoints called by the widget on a customer's website. No login: protection comes from
(1) the bot's allowed-domain list (browsers send an Origin header), (2) rate limits,
(3) the plan's monthly conversation limit. The Origin check stops other WEBSITES from embedding a bot;
it is not a secret, since non-browser clients can fake headers, which is why the rate limits exist.
"""
import os
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import repo
from .answer import answer_question
from .db import get_pool
from .llm import LLMError
from .ratelimit import RateLimiter

router = APIRouter(prefix="/public")

ip_limiter = RateLimiter(int(os.environ.get("CHAT_PER_IP_PER_MIN", "10")), 60)
bot_limiter = RateLimiter(int(os.environ.get("CHAT_PER_BOT_PER_MIN", "120")), 60)


class ChatIn(BaseModel):
    bot_id: str = Field(min_length=4, max_length=40)           # the bot's public id
    question: str = Field(min_length=1, max_length=500)
    conversation_id: str | None = Field(None, max_length=64)
    visitor_id: str | None = Field(None, max_length=64)


def origin_allowed(bot, origin: str | None) -> bool:
    if not origin:
        return False
    host = (urlparse(origin).hostname or "").lower()
    if not host:
        return False
    allowed = [d.lower() for d in bot["allowed_domains"]]
    if not allowed:                       # nothing configured yet: only local testing works
        return host in ("localhost", "127.0.0.1")
    return any(host == d or host.endswith("." + d) for d in allowed)


def request_origin(request: Request) -> str | None:
    """Where the request comes from. Browsers send an Origin header on cross-site requests and on
    same-site POSTs, but NOT on same-site GETs (e.g. the /demo page loading its own bot config),
    so fall back to the Referer header. Origin always wins when it is present."""
    origin = request.headers.get("origin")
    if origin and origin.lower() != "null":
        return origin
    referer = request.headers.get("referer")
    if referer:
        parsed = urlparse(referer)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return None


def client_ip(request: Request) -> str:
    if os.environ.get("TRUST_PROXY") == "1":          # set only when running behind your host's proxy
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


async def _checked_bot(request: Request, public_id: str):
    bot = await repo.get_bot_by_public_id(get_pool(), public_id)
    # same answer for "no such bot" and "wrong website", so ids can't be probed
    if bot is None or not origin_allowed(bot, request_origin(request)):
        raise HTTPException(403, "Not allowed")
    return bot


@router.get("/config")
async def config(bot_id: str, request: Request):
    bot = await _checked_bot(request, bot_id)
    tenant = await repo.get_tenant(get_pool(), str(bot["tenant_id"]))
    return {
        "name": bot["name"],
        "primary_color": bot["primary_color"],
        "show_badge": tenant["plan"] == "free",
        "contact_email": bot["fallback_email"],
    }


@router.post("/chat")
async def chat(body: ChatIn, request: Request):
    pool = get_pool()
    bot = await _checked_bot(request, body.bot_id)
    tenant_id, bot_id = str(bot["tenant_id"]), str(bot["id"])

    if not ip_limiter.allow(f"{bot_id}:{client_ip(request)}") or not bot_limiter.allow(bot_id):
        raise HTTPException(429, "rate_limited")

    conversation, history = None, []
    if body.conversation_id:
        try:
            conversation = await repo.get_conversation(pool, tenant_id, bot_id, body.conversation_id)
        except Exception:                      # malformed id: treat as a new conversation
            conversation = None

    if conversation is not None:
        history = await repo.recent_messages(pool, tenant_id, str(conversation["id"]))
    else:
        tenant = await repo.get_tenant(pool, tenant_id)
        if await repo.count_conversations_this_month(pool, tenant_id) >= tenant["monthly_conversation_limit"]:
            raise HTTPException(429, "limit_reached")

    try:
        result = await answer_question(pool, tenant_id, bot_id, body.question, history=history)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except LLMError:
        raise HTTPException(503, "busy")

    conversation_id = str(conversation["id"]) if conversation else await repo.create_conversation(
        pool, tenant_id, bot_id, body.visitor_id)
    usage = result.get("usage") or {}
    why = dict(reason=result["reason"], best_score=float(result["best_score"]))
    await repo.add_message(pool, tenant_id, conversation_id, "user", body.question,
                           answered=result["answered"], **why)
    await repo.add_message(pool, tenant_id, conversation_id, "assistant", result["answer"],
                           answered=result["answered"], prompt_tokens=usage.get("prompt_tokens"),
                           completion_tokens=usage.get("completion_tokens"), **why)

    return {"answer": result["answer"], "answered": result["answered"],
            "sources": result["sources"], "conversation_id": conversation_id}
