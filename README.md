# AI customer-support chat widget

An embeddable chat widget that answers visitors using only a business's own website content.
Customers add one `<script>` tag; the backend crawls their site, stores embeddings per customer
(multi-tenant), and answers with an LLM, saying "I don't know" when the content doesn't cover it.

```
backend/            FastAPI API, crawler, embeddings, answer pipeline, tests, scripts
  app/              the application code
  static/widget.js  the embeddable widget (served at /widget.js), demo.html (served at /demo on localhost)
  migrations/       SQL changes, already applied to the Neon database (001-004)
  eval/             the evaluation question set
dashboard-overlay/  files to copy INTO a fresh Next.js app (see "Dashboard" below)
schema.sql          original database schema (already applied)
```

Hosted services (nothing here is lost): **Neon** (Postgres + pgvector, holds all data), **Clerk** (login),
**Groq** (LLM). Only local files and secret keys need restoring.

## 1. Push to GitHub first (do this before anything else)

```bash
cd customer-support-bot
git init -b main
git add .

git status            # CHECK: .env and .env.local must NOT appear in this list
git commit -m "Restore project"
# on github.com create an EMPTY PRIVATE repository (no README), then:
git remote add origin https://github.com/YOUR-USER/customer-support-bot.git
git push -u origin main
```
Commit and push after every working session.

## 2. Backend on Ubuntu

```bash
bash backend/setup_ubuntu.sh
nano backend/.env          # fill in the values below
cd backend && source .venv/bin/activate
python -m pytest -q        # talks to your Neon database, so it is slow (minutes); it cleans up after itself
python -m uvicorn app.main:app --reload
```

`backend/.env` values (never commit this file):

| Key | Where to get it |
|---|---|
| `DATABASE_URL` | Neon console > your project > Connect (keep `?sslmode=require`) |
| `CLERK_ISSUER` | `https://saved-crane-6681.clerk.accounts.dev` (your Clerk Frontend API URL, not secret) |
| `ALLOWED_ORIGINS` | `http://localhost:3000` |
| `LLM_BASE_URL` | `https://api.groq.com/openai/v1` |
| `LLM_API_KEY` | Groq console > API Keys > create a NEW key (see "Security" below) |
| `LLM_MODEL` | `openai/gpt-oss-20b` |
| `LLM_REASONING_EFFORT` | `low` (optional; delete the line if the provider answers HTTP 400) |
| `RETRIEVAL_MIN_SCORE` | `0.63` |

The first run downloads the embedding model (about 130 MB).

## 3. Dashboard (Next.js)

```bash
cd customer-support-bot
npm create next-app@latest dashboard -- --yes
cd dashboard && npm install @clerk/nextjs
cp -r ../dashboard-overlay/app/. app/        # overwrites layout.tsx and page.tsx
cp ../dashboard-overlay/proxy.ts .           # name it middleware.ts instead if `next` is version 15 or lower
cp ../dashboard-overlay/.env.local.example .env.local   # then fill in the Clerk keys
npm run dev
```
Open http://localhost:3000, sign in, use **Get token** to call the API from http://localhost:8000/docs.

## 4. Check the Neon database is as expected (SQL Editor)

```sql
-- expect 4 rows: reason, best_score, prompt_tokens, completion_tokens
select column_name from information_schema.columns
 where table_name = 'messages' and column_name in ('reason','best_score','prompt_tokens','completion_tokens');
-- expect NO row named chunks_embedding_idx
select indexname from pg_indexes where tablename = 'chunks';
```
If something is missing, run the matching file from `backend/migrations/` (001 to 004, in order).

## 5. Useful commands (from `backend/`, venv active)

```bash
python -m scripts.ask https://docs.example.com --max-pages 30 --debug --show-context   # try the bot on a site
python -m scripts.evaluate https://fastapi.tiangolo.com eval/fastapi.json --runs 2 --delay 10
python -m scripts.find_text https://docs.example.com "some word"    # is the answer in the crawled text?
python -m scripts.compare_settings ...                              # compare models/reasoning settings
python -m scripts.list_models                                       # models your Groq key can use
```
Try the widget: open `http://localhost:8000/demo?bot=YOUR_PUBLIC_ID` (the bot's 12-character `public_id`).
Before launch, set `BRAND_NAME` and `BRAND_URL` at the top of `backend/static/widget.js`.

## Security

Your old laptop held your Groq key and Clerk secret key. Create a new Groq key (and delete the old one),
and in the Clerk dashboard roll the secret key, then update the `.env` files. It takes two minutes.

## Status and next steps

Working: login, bots, crawling, embeddings, grounded answers, widget, rate limits, plan limits, usage logging.
Open items: "greater than a number" question declines despite correct text (try `compare_settings`);
dashboard screens for setup; email/lead capture for unanswered questions; payments (Stripe does not support
Pakistan; look at Paddle / Lemon Squeezy / Payoneer); paid LLM tier before launch (free tier is ~8K tokens/min);
move to a personal machine.
