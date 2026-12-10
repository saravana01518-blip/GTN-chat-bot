# GTN RAG Chatbot

Ask questions about your own Word / text / Markdown documents. Answers come from Gemini, grounded
only in passages retrieved from your files. The sources used are listed under each answer.

**Stack:** FastAPI · Gemini (`gemini-3.5-flash` + `gemini-embedding-001`) · ChromaDB · plain HTML/JS chat page.

## Setup (Windows PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env   # then put your GEMINI_API_KEY in .env
```

Get an API key at https://aistudio.google.com/apikey.

## Answer provider

Set `META_API_KEY` in `.env` to write answers with Meta's Model API (`muse-ember-1.0`, paid per use);
leave it empty to use Gemini. Document search always uses Gemini. Restart the server after changing it.

### Claude Haiku 5.5

1. Create a Claude Console account with billing (separate from a claude.ai subscription).
2. On your own computer sign in with `ant auth login`; on a server put `ANTHROPIC_API_KEY=...` in `.env`.
3. Add `LLM_PROVIDER=claude` to `.env` and restart the server.

Remove that line to go back to Gemini. Document search still uses Gemini either way.

## Limits

Each visitor (IP address) can ask 10 questions per 10 minutes and 40 per day
(`QUESTIONS_PER_10_MIN`, `QUESTIONS_PER_DAY` in `.env`). Wrong admin passwords are limited to
5 per 15 minutes. Counts are kept in memory and reset when the server restarts. Behind a
reverse proxy, set `TRUST_PROXY` to the number of proxies (usually `1`), otherwise all visitors share one limit.
Note the per-visitor limit does not cap the Gemini free tier's daily total across all visitors.

## Run

Every time you want to start the chatbot, in PowerShell:

```powershell
cd B:\projects\gtn-chat-bot
.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

Then open http://localhost:8000. Keep that PowerShell window open while you use the chatbot;
press **Ctrl+C** in it to stop the server. If it says port 8000 is already in use, a copy is
already running: use that one, or stop it first.

The first time (or after adding files to `data/` by hand), build the search index before starting:

```powershell
.venv\Scripts\python.exe -m app.ingest   # only new or changed files are re-embedded
```

To upload files or re-index from the browser, open http://localhost:8000/admin and sign in with
`ADMIN_PASSWORD` from `.env`. The public page has no admin controls, and the server rejects
`/api/upload` and `/api/reindex` without the password (`X-Admin-Password` header). Restart the
server after changing it, and serve over HTTPS if you deploy it.

## Deploy

Start command on the host (it must listen on all addresses and the port the host gives):

```
uvicorn app.main:app --host 0.0.0.0 --port $PORT
```

Set these environment variables on the host (never commit `.env`):

| Variable | Value |
|---|---|
| `GEMINI_API_KEY` | your Gemini key |
| `CHAT_MODEL` | `gemini-3.5-flash-lite` |
| `ADMIN_PASSWORD` | a long random password (admin page is disabled if empty) |
| `TRUST_PROXY` | `1` on Render, Railway and similar hosts, so each visitor gets their own limit |

- On first start the server builds the search index from `data/` in the background (about a minute).
- Run **one** worker process: the question limits are kept in that process's memory.
- Files uploaded on the admin page live on the server's disk. On hosts whose disk is wiped on each
  deploy, attach a persistent disk and point `DATA_DIR` and `DB_DIR` at it, or add files to `data/` in git.
- The Gemini free tier's daily quota is shared by all visitors; plan for paid usage if traffic grows.

## How it works

1. **Ingest** (`app/ingest.py`): reads `.docx/.txt/.md`, splits into ~1000-char paragraph-aware chunks
   with overlap, embeds them with Gemini, stores them in ChromaDB (`storage/chroma`).
2. **Retrieve** (`app/rag.py`): embeds the question, takes the top 5 chunks under a distance cutoff.
3. **Generate**: Gemini answers from those chunks only, streamed to the UI; the chunks are listed under the answer as sources.

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/chat` | `{message, history}` → NDJSON stream (`sources`, `delta`…, `done`) |
| POST | `/api/upload` | multipart `files` → saves to `data/` and indexes |
| POST | `/api/reindex?force=false` | re-scan `data/` |
| GET | `/api/stats` | indexed documents and chunk count |

Tuning knobs (chunk size, top-k, distance cutoff, models) live in `.env` — see `.env.example`.
If you change `EMBED_MODEL` or `EMBED_DIM`, delete `storage/` and re-index.
