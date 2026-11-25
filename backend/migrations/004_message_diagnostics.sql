-- Run once in the Neon SQL editor.
-- Records WHY a question was not answered (low_score / model_declined / ungrounded) and the best match score,
-- so unanswered questions can be diagnosed instead of guessed at.
alter table messages add column if not exists reason text;
alter table messages add column if not exists best_score real;
