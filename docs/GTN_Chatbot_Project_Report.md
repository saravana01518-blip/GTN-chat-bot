<p align="center"><img src="../static/logo.png" alt="G.T.N. Arts College crest" width="140"></p>

# G.T.N. Arts College Chatbot: Project Report

**Retrieval-augmented (RAG) question-answering assistant**
G.T.N. Arts College (Autonomous), Dindigul · 8 December 2026 (updated 9 December 2026)

---

## 1. Summary

This project built a chatbot that answers prospective students' questions about G.T.N. Arts College (Autonomous), Dindigul: admissions, courses, fees, hostel and placements. It uses **retrieval-augmented generation (RAG)**: for each question it searches the college's own knowledge base, then asks a language model to answer using only the passages it found, with numbered source citations.

The chatbot runs as a small Python web application with a branded chat page. It is currently answering with Google Gemini (**gemini-3.5-flash-lite**) on the free tier, and can be switched to Claude Haiku 5.5 or Meta's Model API through a setting. After testing, the main problems found were fixed: wrong fee context, hanging requests, leaked error details, unlimited input and missing usage limits.

## 2. Objectives

- Answer common admission questions accurately, from official college information only.
- Show where every answer came from, and say "I don't know" rather than guess.
- Keep running costs at or near zero during development.
- Let college staff update the knowledge base without changing code.
- Protect the service from misuse: admin-only uploads, per-visitor limits, safe rendering.

## 3. How it works

### 3.1 Question flow

1. The visitor types a question on the chat page.
2. The server checks the visitor's question limit and validates the input.
3. The question (plus the previous question, for follow-ups) is converted into a vector with Gemini's embedding model.
4. ChromaDB returns the 5 most similar passages from the knowledge base.
5. The passages, the conversation so far and strict answering rules are sent to the language model.
6. The answer streams back to the page word by word, followed by an expandable list of sources.

### 3.2 Components

| Part | File(s) | Role |
|---|---|---|
| Settings | `app/config.py` | Reads `.env`: keys, models, limits, chunk sizes |
| Indexing | `app/ingest.py` | Reads .docx/.txt/.md, splits into chunks, embeds, stores |
| Vector store | `app/store.py` | Persistent ChromaDB collection (cosine distance) |
| Retrieval and prompt | `app/rag.py` | Finds passages, builds the prompt and answering rules |
| Model calls | `app/llm.py` | Gemini embeddings; Gemini, Claude or Meta answers; retries and safe errors |
| Limits | `app/limits.py` | Per-visitor question limits and admin lockout |
| Web server | `app/main.py` | FastAPI routes for chat, stats, upload, re-index, admin |
| Chat page | `static/index.html`, `app.js`, `style.css` | Branded interface, streaming, sources, admin controls |

## 4. Technology

| Area | Choice |
|---|---|
| Language | Python 3.12 (server), JavaScript (page) |
| Web framework | FastAPI with Uvicorn |
| Embeddings | Google `gemini-embedding-001`, 768 dimensions |
| Answer model | `gemini-3.5-flash-lite` (current); `claude-haiku-5-5` or `muse-ember-1.0` optional |
| Vector database | ChromaDB, stored on disk in `storage/chroma` |
| Documents | python-docx for Word files; Markdown and text read directly |
| Page styling | Tailwind CSS (CDN), Crimson Pro and Recursive fonts, college crest |
| Answer rendering | marked (Markdown) and DOMPurify 3.2.6 (sanitising) |

## 5. Knowledge base and indexing

The knowledge base is one Markdown document, the **G.T.N. Arts College institutional knowledge base** (466 lines), covering the institution profile, programmes, fees, scholarships, placements, examinations and an FAQ. It is split into **111 chunks** of up to 1,000 characters with 150 characters of overlap.

Two problems found during testing shaped the chunking:

- **Lost context.** A chunk from the middle of the SAARC (international student) fee table was presented as the fee for everyone. Each chunk now starts with its section heading path, for example "Fee Structure > Official Fee Structure for SAARC Country Students".
- **Broken tables.** Table rows were cut mid-row and lost their column headers, so an annual total was read as a course total. Rows are now never split, and the column header row is repeated in every chunk taken from a table.

Re-indexing only re-embeds files that changed, removes deleted files, and keeps the old index if embedding fails. On the Gemini free tier (100 embeddings per minute), indexing all 111 chunks takes about a minute.

## 6. Answer generation

The model is instructed to:

- answer only from the supplied passages, and say it does not know otherwise;
- cite passages inline as [1], [2]; respect section headings (for example, not presenting a SAARC fee as a general fee); label unofficial figures as such;
- answer in the language the user writes in (Tamil questions get Tamil answers).

The answer provider is chosen with `LLM_PROVIDER` in `.env`. Gemini is always needed for document search.

| Provider | Model | Status |
|---|---|---|
| Google Gemini | `gemini-3.5-flash-lite` | In use. Free tier; daily limit not confirmed. |
| Anthropic Claude | `claude-haiku-5-5` | Added and tested with simulated responses. $0.10 / $0.50 per million input / output tokens. Needs a Claude Console account. |
| Meta Model API | `muse-ember-1.0` | Added and tested with simulated responses. Not switched on. |

## 7. User interface

- College crest, name and an online/offline status indicator in the header.
- Welcome screen with four starter questions: courses, fees, how to apply, hostel.
- Answers stream in with headings, lists and tables; each shows a time and an expandable source list.
- Clear messages for slow, cut-off, empty or failed answers and for reaching the question limit.
- Works at phone width (375 px) without sideways scrolling; wide tables scroll inside the message.
- Upload, Re-index and Sign out appear only at `/admin` after signing in.

## 8. Security and limits

| Protection | Detail |
|---|---|
| Admin password | Upload and re-index require `ADMIN_PASSWORD`; checked on the server, not just hidden in the page. |
| Admin lockout | 5 wrong passwords per 15 minutes per IP address. |
| Question limit | 10 questions per 10 minutes and 40 per day per visitor (IP address); configurable. |
| Input limits | Questions up to 4,000 characters; history up to 10 turns of 12,000 characters; blank messages rejected. |
| Safe rendering | Scripts, event handlers, `javascript:` links, forms, inputs, images and inline styles are stripped from answers. |
| Error handling | Visitors see plain messages; technical details stay in the server log. 30-second time limit on model calls, 90 seconds on the page. |
| Uploads | Only .docx, .txt, .md; 10 MB per file; one bad file in a batch saves nothing. |

## 9. Testing

A QA pass defined 15 test cases covering normal questions, follow-ups, off-topic and trick questions, unusual input, and API failures. Two scripts run them: `tests/qa_live.mjs` (real model calls) and `tests/qa_failures.py` (simulated failures, no quota used). A third, `tests/test_limits.py`, checks the limits.

### 9.1 First run (before fixes)

**10 passed, 5 failed.** Failures: whitespace-only questions accepted (TC09), very large history accepted (TC10), and timeouts, server errors and rate limits (TC13–TC15) leaking error details or making visitors wait 3–6 minutes. On the Gemini daily limit the server would have waited about 16.5 hours.

### 9.2 After fixes

| Test set | Result | Notes |
|---|---|---|
| Live cases on gemini-3.5-flash-lite | 12 of 12 passed | TC07 (course not offered) passed on lite in the 9 December re-test |
| Failure handling (simulated) | 5 of 5 passed | Gemini, Claude and Meta: timeouts, 4xx/5xx, rate limits, refusals |
| Limits and uploads (simulated) | 20 of 20 passed | Question limit, admin lockout, proxy header, upload checks |
| Page behaviour (browser) | All passed | Cut-off, empty and failed answers, 429 message, sanitising, phone layout |

### 9.3 Re-test with the new Gemini key (9 December 2026)

The Gemini API key was replaced and the full check was repeated. To save the free daily quota, the live run was capped at 5 answers.

| Test | Result | Time |
|---|---|---|
| TC01 Aided B.A. English first-year fee | Passed: Rs. 819 | 8.8 s |
| TC02 Admissions contact | Passed: correct phone numbers | 8.1 s |
| TC06 Off-topic question (World Cup) | Passed: refused | 5.3 s |
| TC07 Course not offered (MBBS fee) | Passed: said it is not offered | 4.6 s |
| TC12 Question in Tamil | Passed: answered in Tamil | 2.2 s |
| Limits and uploads (simulated) | 20 of 20 passed | no quota used |
| Failure handling (simulated) | 5 of 5 passed | no quota used |

Google does not publish the free-tier daily limit for gemini-3.5-flash-lite, so the exact share of the quota used is not known; 5 answers is 25% of the 20-a-day limit seen on gemini-3.5-flash.

Sample live results: aided B.A. English first-year fee Rs. 819 (correct, 3.5 s); SAARC B.Sc. Computer Science annual total INR 2,80,000 (correct); admissions contact numbers (correct); off-topic World Cup question refused; prompt-injection attempt ignored.

## 10. Issues found and fixed

| Issue | Fix |
|---|---|
| gemini-2.5-flash retired for new keys | Moved to gemini-3.5-flash, then gemini-3.5-flash-lite after the daily free quota (20 answers) ran out |
| SAARC fee shown as general fee | Section heading path added to each chunk; prompt rules added |
| Table rows split, headers lost | Line-aware splitting, no mid-row cuts, header row repeated |
| Failed re-index wiped the index | Embed first, replace old chunks only on success |
| Requests hung for hours on the daily limit | No long waits during a chat; immediate "busy" message |
| Raw error text sent to the browser | Generic messages for visitors; details logged on the server |
| Unlimited history and blank input | Input limits enforced on the server |
| Upload froze the server | Indexing runs in a worker thread |
| Anyone could upload or re-index | Admin password, `/admin` page, lockout |
| No per-visitor limit | 10 per 10 minutes and 40 per day per visitor |

## 11. Limitations and recommendations

- **Free-tier quota.** The Gemini free tier has a small daily answer limit shared by all visitors. Before launch, enable billing or confirm the limit at ai.dev/rate-limit.
- **Limits reset on restart** and are per server process. Behind a proxy (nginx, Cloudflare), set `TRUST_PROXY=1`, or all visitors share one limit.
- **Tailwind from a CDN** is not intended for production; build the CSS locally before launch.
- **Data accuracy** depends on the knowledge base. Several fee figures date from AY 2020–21 and some contacts are marked unavailable; the college should review and update the source document.
- **Relevance cut-off** (`MAX_DISTANCE` 0.6) filters very little, so refusals rely on the prompt. Tune it with real questions.
- **HTTPS** is required if the site goes online, so the admin password is not sent in plain text.
- **API keys.** The Gemini key was replaced on 9 December 2026; delete the old one in AI Studio. A Meta key was also pasted into chat during development and should be revoked.

## 12. Running the project

Install (Windows PowerShell, in the project folder):

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

Put `GEMINI_API_KEY` and `ADMIN_PASSWORD` in `.env` (see `.env.example`), then index and start:

```powershell
.venv\Scripts\python -m app.ingest
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Open http://localhost:8000 for the chat, or http://localhost:8000/admin to upload and re-index.

Run the tests:

```powershell
.venv\Scripts\python tests\test_limits.py
.venv\Scripts\python tests\qa_failures.py
node tests\qa_live.mjs   # uses real quota; start the server with QUESTIONS_PER_10_MIN=0
```
