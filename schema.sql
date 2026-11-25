-- Week 1 schema: multi-tenant AI support widget
-- Run on Postgres (Neon or Supabase). Every table carries tenant_id.

create extension if not exists vector;
create extension if not exists pgcrypto;

-- A tenant = one paying customer (a business)
create table tenants (
  id          uuid primary key default gen_random_uuid(),
  name        text not null,
  plan        text not null default 'free',            -- free | starter | pro | business
  monthly_conversation_limit int not null default 50,
  created_at  timestamptz not null default now()
);

-- People who can log into the dashboard
create table users (
  id          uuid primary key default gen_random_uuid(),
  tenant_id   uuid not null references tenants(id) on delete cascade,
  email       text not null unique,
  created_at  timestamptz not null default now()
);

-- A bot = one chat widget configuration
create table bots (
  id              uuid primary key default gen_random_uuid(),
  tenant_id       uuid not null references tenants(id) on delete cascade,
  public_id       text not null unique,                -- goes in data-bot-id on the script tag
  name            text not null default 'Support Bot',
  tone            text not null default 'friendly',
  primary_color   text not null default '#2563eb',
  fallback_email  text,                                -- where unanswered questions/leads go
  allowed_domains text[] not null default '{}',        -- widget only works on these domains
  created_at      timestamptz not null default now()
);
create index on bots (tenant_id);

-- Where knowledge comes from: a URL crawl or an uploaded file
create table sources (
  id          uuid primary key default gen_random_uuid(),
  tenant_id   uuid not null references tenants(id) on delete cascade,
  bot_id      uuid not null references bots(id) on delete cascade,
  kind        text not null check (kind in ('url', 'pdf')),
  location    text not null,                           -- the URL or the file name
  status      text not null default 'pending',         -- pending | processing | done | failed
  error       text,
  created_at  timestamptz not null default now()
);
create index on sources (tenant_id, bot_id);

-- Text pieces with embeddings. 384 dims matches bge-small;
-- if you pick another embedding model, change this number BEFORE storing data.
create table chunks (
  id          uuid primary key default gen_random_uuid(),
  tenant_id   uuid not null references tenants(id) on delete cascade,
  bot_id      uuid not null references bots(id) on delete cascade,
  source_id   uuid not null references sources(id) on delete cascade,
  content     text not null,
  page_title  text,
  page_url    text,
  embedding   vector(384) not null,
  created_at  timestamptz not null default now()
);
create index on chunks (tenant_id, bot_id);
-- No approximate vector index (HNSW/IVFFlat) on purpose: it searches across ALL customers first and
-- filters afterwards, so small customers can get empty results. Search is exact, narrowed by the
-- (tenant_id, bot_id) index above.

-- One visitor chat session
create table conversations (
  id          uuid primary key default gen_random_uuid(),
  tenant_id   uuid not null references tenants(id) on delete cascade,
  bot_id      uuid not null references bots(id) on delete cascade,
  visitor_id  text,
  created_at  timestamptz not null default now()
);
create index on conversations (tenant_id, bot_id, created_at);

create table messages (
  id               uuid primary key default gen_random_uuid(),
  tenant_id        uuid not null references tenants(id) on delete cascade,
  conversation_id  uuid not null references conversations(id) on delete cascade,
  role             text not null check (role in ('user', 'assistant')),
  content          text not null,
  answered         boolean,                            -- false when the bot said "I don't know"
  created_at       timestamptz not null default now()
);
create index on messages (tenant_id, conversation_id, created_at);

-- THE RULE: every query must filter by tenant_id (and bot_id for chunks).
-- Example of a safe retrieval query:
--   select content, page_url
--   from chunks
--   where tenant_id = $1 and bot_id = $2
--   order by embedding <=> $3
--   limit 5;
