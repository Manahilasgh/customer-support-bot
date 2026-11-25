-- Run once in the Neon SQL editor.
alter table users add column if not exists clerk_user_id text unique;
-- Clerk's session token has no email by default, so allow it to be empty for now.
alter table users alter column email drop not null;
