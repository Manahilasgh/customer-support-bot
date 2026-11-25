-- Run once in the Neon SQL editor. Records token usage per message for plan limits and billing.
alter table messages add column if not exists prompt_tokens int;
alter table messages add column if not exists completion_tokens int;
create index if not exists messages_unanswered_idx on messages (tenant_id, created_at) where answered = false;
