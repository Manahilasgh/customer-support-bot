"""Endpoints for logged-in customers (the dashboard). The tenant always comes from the verified token."""
import re
import secrets
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from . import repo
from .auth import current_user
from .crawler import UnsafeURL, check_url_safe
from .ingest import ingest_source

router = APIRouter()

MAX_BOTS_PER_TENANT = 10
MAX_SOURCES_PER_BOT = 20
_DOMAIN_RE = re.compile(r"^(localhost|([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,})$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def normalize_domain(value: str) -> str:
    v = re.sub(r"^https?://", "", value.strip().lower())
    v = v.split("/")[0].split(":")[0]
    if v.startswith("www."):
        v = v[4:]
    if not _DOMAIN_RE.match(v):
        raise ValueError(f"not a valid domain: {value!r}")
    return v


class BotCreate(BaseModel):
    name: str = Field("Support Bot", min_length=1, max_length=60)


class BotUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=60)
    tone: str | None = Field(None, min_length=1, max_length=40)
    primary_color: str | None = None
    fallback_email: str | None = Field(None, max_length=200)
    allowed_domains: list[str] | None = Field(None, max_length=20)

    @field_validator("primary_color")
    @classmethod
    def _color(cls, v):
        if v is not None and not _COLOR_RE.match(v):
            raise ValueError("primary_color must look like #2563eb")
        return v

    @field_validator("fallback_email")
    @classmethod
    def _email(cls, v):
        if v and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", v):
            raise ValueError("fallback_email is not a valid email address")
        return v

    @field_validator("allowed_domains")
    @classmethod
    def _domains(cls, v):
        return None if v is None else sorted({normalize_domain(d) for d in v})


class SourceCreate(BaseModel):
    url: str = Field(min_length=8, max_length=2000)


def bot_out(row) -> dict:
    keys = ("id", "public_id", "name", "tone", "primary_color", "fallback_email", "allowed_domains", "created_at")
    return {k: row[k] for k in keys}


async def _own_bot(request: Request, user: dict, bot_id: uuid.UUID):
    bot = await repo.get_bot(request.app.state.pool, user["tenant_id"], str(bot_id))
    if bot is None:
        raise HTTPException(404, "Bot not found")
    return bot


@router.post("/bots", status_code=201)
async def create_bot(body: BotCreate, request: Request, user: dict = Depends(current_user)):
    pool = request.app.state.pool
    if await repo.count_bots(pool, user["tenant_id"]) >= MAX_BOTS_PER_TENANT:
        raise HTTPException(409, "Bot limit reached")
    bot_id = await repo.create_bot(pool, user["tenant_id"], secrets.token_hex(6), body.name)
    return bot_out(await repo.get_bot(pool, user["tenant_id"], bot_id))


@router.get("/bots")
async def list_bots(request: Request, user: dict = Depends(current_user)):
    return [bot_out(b) for b in await repo.list_bots(request.app.state.pool, user["tenant_id"])]


@router.get("/bots/{bot_id}")
async def get_bot(bot_id: uuid.UUID, request: Request, user: dict = Depends(current_user)):
    return bot_out(await _own_bot(request, user, bot_id))


@router.patch("/bots/{bot_id}")
async def update_bot(bot_id: uuid.UUID, body: BotUpdate, request: Request, user: dict = Depends(current_user)):
    await _own_bot(request, user, bot_id)
    row = await repo.update_bot(request.app.state.pool, user["tenant_id"], str(bot_id),
                                body.model_dump(exclude_none=True))
    return bot_out(row)


@router.post("/bots/{bot_id}/sources", status_code=202)
async def add_source(bot_id: uuid.UUID, body: SourceCreate, background: BackgroundTasks,
                     request: Request, user: dict = Depends(current_user)):
    await _own_bot(request, user, bot_id)
    pool, tenant_id = request.app.state.pool, user["tenant_id"]
    if await repo.count_sources(pool, tenant_id, str(bot_id)) >= MAX_SOURCES_PER_BOT:
        raise HTTPException(409, "Source limit reached for this bot")
    try:
        await check_url_safe(body.url.strip())
    except UnsafeURL as exc:
        raise HTTPException(422, str(exc))
    source_id = await repo.create_source(pool, tenant_id, str(bot_id), "url", body.url.strip())
    background.add_task(ingest_source, pool, tenant_id, str(bot_id), source_id)
    return {"id": source_id, "status": "pending"}


@router.get("/bots/{bot_id}/sources")
async def list_sources(bot_id: uuid.UUID, request: Request, user: dict = Depends(current_user)):
    await _own_bot(request, user, bot_id)
    return [dict(r) for r in await repo.list_sources(request.app.state.pool, user["tenant_id"], str(bot_id))]


@router.delete("/bots/{bot_id}/sources/{source_id}", status_code=204)
async def delete_source(bot_id: uuid.UUID, source_id: uuid.UUID, request: Request, user: dict = Depends(current_user)):
    await _own_bot(request, user, bot_id)
    if not await repo.delete_source(request.app.state.pool, user["tenant_id"], str(bot_id), str(source_id)):
        raise HTTPException(404, "Source not found")


@router.post("/bots/{bot_id}/sources/{source_id}/recrawl", status_code=202)
async def recrawl_source(bot_id: uuid.UUID, source_id: uuid.UUID, background: BackgroundTasks,
                         request: Request, user: dict = Depends(current_user)):
    """Re-reads the site (for example after the customer updated their docs). Old chunks stay until the new ones are ready."""
    await _own_bot(request, user, bot_id)
    pool, tenant_id = request.app.state.pool, user["tenant_id"]
    source = await repo.get_source(pool, tenant_id, str(source_id))
    if source is None or str(source["bot_id"]) != str(bot_id):
        raise HTTPException(404, "Source not found")
    if source["status"] == "processing":
        raise HTTPException(409, "This source is already being processed")
    await repo.set_source_status(pool, tenant_id, str(source_id), "pending")
    background.add_task(ingest_source, pool, tenant_id, str(bot_id), str(source_id))
    return {"id": str(source_id), "status": "pending"}


@router.get("/bots/{bot_id}/unanswered")
async def unanswered(bot_id: uuid.UUID, request: Request, user: dict = Depends(current_user)):
    await _own_bot(request, user, bot_id)
    rows = await repo.list_unanswered(request.app.state.pool, user["tenant_id"], str(bot_id))
    return [dict(r) for r in rows]
