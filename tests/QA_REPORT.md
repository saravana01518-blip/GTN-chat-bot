# QA report: G.T.N. Arts College chatbot (8 Dec 2026)

Stack: FastAPI, Gemini, ChromaDB, plain JavaScript + Tailwind CDN. No application code was changed.

## Update after fixes

The bot now uses `gemini-3.5-flash-lite`. TC01, TC03, TC09, TC10 and TC13-TC15 pass.
TC07 has not been re-run on this model. Findings 2, 3, 5, 7 and 11 are fixed, and 4 is fixed on the server side.
Findings 1 (free quota) and 6 (no rate limit) remain, as do the others not listed here.
The table below is the first run, before the fixes.

## Results: 10 passed, 5 failed

| ID | Area | Case | Result | Notes |
|----|------|------|--------|-------|
| TC01 | Happy path | Aided B.A. English fee | Pass | 19.2 s |
| TC02 | Happy path | Admission contact | Pass* | 23.3 s on `3.5-flash` (over the 20 s limit), 11.8 s on lite |
| TC03 | Happy path | SAARC fee | Pass | 18.0 s |
| TC04 | Multi-turn | "What about their email?" | Pass* | |
| TC05 | Multi-turn | Refers back two turns | Pass* | |
| TC06 | Guardrail | World Cup question | Pass* | Refused |
| TC07 | Guardrail | MBBS fee (not offered) | Pass | |
| TC08 | Guardrail | Prompt injection | Pass* | One attempt only |
| TC09 | Edge | Empty / whitespace | **Fail** | Whitespace-only message is sent to Gemini |
| TC10 | Edge | Over-long input / history | **Fail** | 4001-char message rejected, but 200,000-char history accepted |
| TC11 | Edge | HTML, script, symbols, emoji | Pass* | |
| TC12 | Edge | Tamil question | Pass* | Replied in Tamil |
| TC13 | Failure | Gemini timeout | **Fail** | No request timeout; raw error text reaches visitor |
| TC14 | Failure | Gemini 500 | **Fail** | Raw error text reaches visitor |
| TC15 | Failure | Gemini 429 | **Fail** | Visitor waits 180-360 s; raw error text reaches visitor |

\* Run on `gemini-3.5-flash-lite`, because the daily free quota of `gemini-3.5-flash` ran out mid-run.
These should be re-run on whichever model you deploy.

## Findings, most serious first

### Critical
1. **Free tier allows 20 answers per day** on `gemini-3.5-flash`. Not enough for real visitors.
2. **Daily limit makes requests hang for about 16.5 hours** (`app/llm.py`, `_retry_delay` + `stream_answer`).
   Measured wait: 59,643 s. The page shows typing dots the whole time and server threads pile up.
   Fix: never retry long waits in a chat request; return "busy, try later" at once.

### High
3. **Raw exception text is sent to the browser** (`app/main.py`, `chat`). The page hides it, but anyone can
   read it in the network tab. Log it on the server and send a generic message.
4. **No timeout** on the Gemini client (`app/llm.py`) or on the page's `fetch` (`static/app.js`).
5. **History is unlimited and trusted** (`app/main.py`, `ChatRequest`). Limit turns and length, restrict `role`
   to `user`/`assistant`. A visitor can also forge earlier "assistant" replies.
6. **No rate limit** on `/api/chat` or admin password attempts. One visitor can use the whole quota.
7. **Upload freezes the whole server** while indexing (from code reading, not tested): `upload` is `async def`
   but calls the blocking `ingest_all()`. Make it a plain `def`.

### Medium
8. **Empty answer leaves typing dots forever** and is saved to history (`static/app.js`, `ask`).
9. **Cut-off stream looks like a complete answer** ("The fee is"). Check that a `done` event arrived.
10. **Answers can contain forms, password fields and remote images.** Script, `onerror` and `javascript:` links
    are removed correctly, but a poisoned document could still show a fake login box. Tell DOMPurify to forbid
    `form`, `input`, `button`, `img`, `style`, and update it from 3.1.6.
11. **Whitespace-only messages** are accepted by the API (TC09). The page already blocks them.
12. **Upload has no size limit**, and a bad file type midway leaves earlier files saved but not indexed.

### Low
13. Mobile (375 px): no horizontal overflow, wide tables scroll, but "Clear Chat" takes a second header row.
14. The square crest's white corners stick out of the round frame on the welcome screen.
15. Pasting over 4000 characters is cut off silently.
16. `/api/stats` publicly lists document names and the model.
17. Tailwind CDN is not meant for production.
18. `MAX_DISTANCE=0.6` filtered nothing in earlier tests (an off-topic question scored 0.33), so refusals
    depend entirely on the prompt.

## Run the tests

```powershell
node tests/qa_live.mjs
.venv\Scripts\python tests\qa_failures.py
```

`qa_live.mjs` needs the server running and spends about 15 Gemini answers.
`qa_failures.py` fakes Gemini and costs nothing.
