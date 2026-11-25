-- Run once in the Neon SQL editor.
-- The approximate (HNSW) vector index returns only the ~40 nearest chunks across ALL customers and
-- THEN filters to one customer, so a small customer sitting next to a big one could get zero results.
-- Exact search over one bot's own chunks (found through the tenant_id/bot_id index) is correct and fast.
drop index if exists chunks_embedding_idx;
