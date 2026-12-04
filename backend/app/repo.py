"""
Tenant-scoped data access. THE RULE: every function here takes tenant_id
and puts it in the WHERE clause. Never query tables directly from routes.
"""
import asyncpg
from .db import vec


async def create_tenant(pool: asyncpg.Pool, name: str) -> str:
    row = await pool.fetchrow("insert into tenants (name) values ($1) returning id", name)
    return str(row["id"])


async def create_bot(pool: asyncpg.Pool, tenant_id: str, public_id: str, name: str) -> str:
    row = await pool.fetchrow(
        "insert into bots (tenant_id, public_id, name) values ($1, $2, $3) returning id",
        tenant_id, public_id, name,
    )
    return str(row["id"])


async def get_bot(pool: asyncpg.Pool, tenant_id: str, bot_id: str):
    return await pool.fetchrow(
        "select * from bots where id = $1 and tenant_id = $2", bot_id, tenant_id
    )


async def create_source(pool: asyncpg.Pool, tenant_id: str, bot_id: str, kind: str, location: str) -> str:
    # The bot must belong to this tenant, otherwise nothing is inserted.
    row = await pool.fetchrow(
        """
        insert into sources (tenant_id, bot_id, kind, location)
        select $1, b.id, $3, $4 from bots b where b.id = $2 and b.tenant_id = $1
        returning id
        """,
        tenant_id, bot_id, kind, location,
    )
    if row is None:
        raise PermissionError("bot does not belong to tenant")
    return str(row["id"])


async def add_chunk(pool, tenant_id, bot_id, source_id, content, embedding, page_title=None, page_url=None):
    await pool.execute(
        """
        insert into chunks (tenant_id, bot_id, source_id, content, page_title, page_url, embedding)
        select $1, s.bot_id, s.id, $4, $5, $6, $7::vector
        from sources s
        where s.id = $3 and s.bot_id = $2 and s.tenant_id = $1
        """,
        tenant_id, bot_id, source_id, content, page_title, page_url, vec(embedding),
    )


async def search_chunks(pool, tenant_id: str, bot_id: str, query_embedding: list[float], limit: int = 5):
    return await pool.fetch(
        """
        select content, page_title, page_url, 1 - (embedding <=> $3::vector) as score
        from chunks
        where tenant_id = $1 and bot_id = $2
        order by embedding <=> $3::vector
        limit $4
        """,
        tenant_id, bot_id, vec(query_embedding), limit,
    )


async def delete_tenant(pool, tenant_id: str) -> None:
    await pool.execute("delete from tenants where id = $1", tenant_id)


async def get_or_create_user(pool, clerk_user_id: str) -> dict:
    """First login creates a tenant + user. Later logins return the same ones."""
    row = await pool.fetchrow(
        "select id, tenant_id from users where clerk_user_id = $1", clerk_user_id
    )
    if row is None:
        async with pool.acquire() as conn:
            async with conn.transaction():
                tenant_id = await conn.fetchval(
                    "insert into tenants (name) values ('My workspace') returning id"
                )
                row = await conn.fetchrow(
                    """
                    insert into users (tenant_id, clerk_user_id) values ($1, $2)
                    on conflict (clerk_user_id) do nothing
                    returning id, tenant_id
                    """,
                    tenant_id, clerk_user_id,
                )
                if row is None:  # two requests raced; keep the winner's tenant
                    await conn.execute("delete from tenants where id = $1", tenant_id)
                    row = await conn.fetchrow(
                        "select id, tenant_id from users where clerk_user_id = $1", clerk_user_id
                    )
    return {"user_id": str(row["id"]), "tenant_id": str(row["tenant_id"])}


async def get_source(pool, tenant_id: str, source_id: str):
    return await pool.fetchrow(
        "select * from sources where id = $1 and tenant_id = $2", source_id, tenant_id
    )


async def set_source_status(pool, tenant_id: str, source_id: str, status: str, error: str | None = None) -> None:
    await pool.execute(
        "update sources set status = $3, error = $4 where id = $2 and tenant_id = $1",
        tenant_id, source_id, status, error,
    )


async def replace_source_chunks(pool, tenant_id: str, bot_id: str, source_id: str, rows) -> None:
    """rows: list of (content, page_title, page_url, embedding). Swaps in all new chunks atomically."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            owned = await conn.fetchval(
                "select 1 from sources where id = $1 and bot_id = $2 and tenant_id = $3",
                source_id, bot_id, tenant_id,
            )
            if owned is None:
                raise PermissionError("source does not belong to this tenant and bot")
            await conn.execute(
                "delete from chunks where source_id = $1 and tenant_id = $2", source_id, tenant_id
            )
            await conn.executemany(
                """
                insert into chunks (tenant_id, bot_id, source_id, content, page_title, page_url, embedding)
                values ($1, $2, $3, $4, $5, $6, $7::vector)
                """,
                [(tenant_id, bot_id, source_id, c, t, u, vec(e)) for c, t, u, e in rows],
            )


# ---------- bots, sources, conversations (all tenant-scoped unless noted) ----------
BOT_FIELDS = {"name", "tone", "primary_color", "fallback_email", "allowed_domains"}


async def get_tenant(pool, tenant_id: str):
    return await pool.fetchrow("select * from tenants where id = $1", tenant_id)


async def list_bots(pool, tenant_id: str):
    return await pool.fetch("select * from bots where tenant_id = $1 order by created_at", tenant_id)


async def count_bots(pool, tenant_id: str) -> int:
    return await pool.fetchval("select count(*) from bots where tenant_id = $1", tenant_id)


async def update_bot(pool, tenant_id: str, bot_id: str, fields: dict):
    fields = {k: v for k, v in fields.items() if k in BOT_FIELDS}   # whitelist: keys go into the SQL text
    if not fields:
        return await get_bot(pool, tenant_id, bot_id)
    sets = ", ".join(f"{k} = ${i + 3}" for i, k in enumerate(fields))
    return await pool.fetchrow(
        f"update bots set {sets} where id = $1 and tenant_id = $2 returning *",
        bot_id, tenant_id, *fields.values(),
    )


async def get_bot_by_public_id(pool, public_id: str):
    """The ONE lookup that is not tenant-scoped: the widget only knows the public id.
    Everything after it must use the tenant_id from the returned row."""
    return await pool.fetchrow("select * from bots where public_id = $1", public_id)


async def list_sources(pool, tenant_id: str, bot_id: str):
    return await pool.fetch(
        """
        select s.id, s.kind, s.location, s.status, s.error, s.created_at, count(c.id) as chunk_count
        from sources s left join chunks c on c.source_id = s.id
        where s.tenant_id = $1 and s.bot_id = $2
        group by s.id order by s.created_at desc
        """,
        tenant_id, bot_id,
    )


async def count_sources(pool, tenant_id: str, bot_id: str) -> int:
    return await pool.fetchval(
        "select count(*) from sources where tenant_id = $1 and bot_id = $2", tenant_id, bot_id
    )


async def delete_source(pool, tenant_id: str, bot_id: str, source_id: str) -> bool:
    row = await pool.fetchrow(
        "delete from sources where id = $1 and bot_id = $2 and tenant_id = $3 returning id",
        source_id, bot_id, tenant_id,
    )
    return row is not None


async def get_conversation(pool, tenant_id: str, bot_id: str, conversation_id: str):
    return await pool.fetchrow(
        "select * from conversations where id = $1 and bot_id = $2 and tenant_id = $3",
        conversation_id, bot_id, tenant_id,
    )


async def create_conversation(pool, tenant_id: str, bot_id: str, visitor_id: str | None) -> str:
    row = await pool.fetchrow(
        "insert into conversations (tenant_id, bot_id, visitor_id) values ($1, $2, $3) returning id",
        tenant_id, bot_id, visitor_id,
    )
    return str(row["id"])


async def add_message(pool, tenant_id: str, conversation_id: str, role: str, content: str,
                      answered: bool | None = None, prompt_tokens: int | None = None,
                      completion_tokens: int | None = None, reason: str | None = None,
                      best_score: float | None = None) -> None:
    await pool.execute(
        """
        insert into messages (tenant_id, conversation_id, role, content, answered,
                              prompt_tokens, completion_tokens, reason, best_score)
        values ($1, $2, $3, $4, $5, $6, $7, $8, $9)
        """,
        tenant_id, conversation_id, role, content, answered, prompt_tokens, completion_tokens, reason, best_score,
    )


async def recent_messages(pool, tenant_id: str, conversation_id: str, limit: int = 4) -> list[dict]:
    """The last few messages of a conversation, oldest first (used to understand follow-up questions)."""
    rows = await pool.fetch(
        """
        select role, content from messages
        where tenant_id = $1 and conversation_id = $2
        order by created_at desc limit $3
        """,
        tenant_id, conversation_id, limit,
    )
    return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]


async def count_conversations_this_month(pool, tenant_id: str) -> int:
    return await pool.fetchval(
        "select count(*) from conversations where tenant_id = $1 and created_at >= date_trunc('month', now())",
        tenant_id,
    )


async def list_unanswered(pool, tenant_id: str, bot_id: str, limit: int = 50):
    return await pool.fetch(
        """
        select m.content as question, m.reason, m.best_score, m.created_at, m.conversation_id
        from messages m join conversations c on c.id = m.conversation_id
        where m.tenant_id = $1 and c.bot_id = $2 and m.role = 'user' and m.answered = false and m.reason is distinct from 'no_knowledge'
        order by m.created_at desc limit $3
        """,
        tenant_id, bot_id, limit,
    )


async def has_chunks(pool, tenant_id: str, bot_id: str) -> bool:
    """Has this bot learned anything yet? (Content is stored only when a crawl finishes.)"""
    return bool(await pool.fetchval(
        "select exists(select 1 from chunks where tenant_id = $1 and bot_id = $2)", tenant_id, bot_id))