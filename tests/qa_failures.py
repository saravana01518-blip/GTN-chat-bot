"""Failure-state tests (TC13-TC15). Gemini is faked, so no quota is used.

    .venv\\Scripts\\python tests\\qa_failures.py
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
from fastapi.testclient import TestClient
from google.genai import errors

from app import limits, llm
from app.main import app

SECRET = "INTERNAL-DETAIL-123"
MAX_WAIT = 30  # longest a visitor should be kept waiting, in seconds
client = TestClient(app, raise_server_exceptions=False)
limits.questions.limits = []  # these tests are about errors, not the visitor limit


def fake_gemini(error: Exception):
    def boom(**_):
        raise error

    return SimpleNamespace(models=SimpleNamespace(generate_content_stream=boom, embed_content=boom))


def api_error(code: int, message: str) -> errors.APIError:
    cls = errors.ClientError if code < 500 else errors.ServerError
    return cls(code, {"error": {"code": code, "message": f"{message} {SECRET}", "status": "X"}})


def ask(error: Exception, stage: str):
    """stage = where Gemini fails: 'retrieval' (embedding) or 'answer' (generation)."""
    waits: list[float] = []
    patches = [patch.object(llm, "client", lambda: fake_gemini(error)), patch.object(llm.time, "sleep", waits.append)]
    if stage == "answer":
        patches.append(patch.object(llm, "embed_query", lambda _: [0.0] * 768))
        patches.append(patch.object(llm.config, "LLM_PROVIDER", "gemini"))
    for p in patches:
        p.start()
    try:
        res = client.post("/api/chat", json={"message": "hello"})
    finally:
        patch.stopall()
    return res, sum(waits)


def check(res, waited) -> list[str]:
    fails = []
    if res.status_code == 200:
        events = [json.loads(line) for line in res.text.splitlines() if line]
        if not any(e["type"] == "error" for e in events):
            fails.append("no error event sent to the page")
        if events[-1]["type"] != "done":
            fails.append("stream not terminated")
    if SECRET in res.text:
        fails.append("internal error text sent to the visitor")
    if waited > MAX_WAIT:
        fails.append(f"visitor kept waiting {waited:.0f}s before the error")
    return fails


def timeout_case() -> list[str]:
    fails = []
    for stage in ("retrieval", "answer"):
        res, waited = ask(httpx.ReadTimeout(f"timed out {SECRET}"), stage)
        fails += [f"{stage}: {f}" for f in check(res, waited)]
    llm.client.cache_clear()
    with patch.object(llm.config, "require_api_key", lambda: "dummy"):
        if not llm.client()._api_client._http_options.timeout:
            fails.append("no request timeout set on the Gemini client (a hung call never ends)")
    llm.client.cache_clear()
    return fails


def error_case(code: int, message: str) -> list[str]:
    fails = []
    for stage in ("retrieval", "answer"):
        res, waited = ask(api_error(code, message), stage)
        fails += [f"{stage}: {f}" for f in check(res, waited)]
    return fails


def meta_case(handler) -> tuple[str, list[str]]:
    """Run one chat with Meta as provider, answered by a fake HTTP transport."""
    waits: list[float] = []
    fake = httpx.Client(base_url="https://fake.invalid/v1", transport=httpx.MockTransport(handler))
    with patch.object(llm.config, "LLM_PROVIDER", "meta"), patch.object(llm, "_meta_client", lambda: fake), \
            patch.object(llm, "embed_query", lambda _: [0.0] * 768), patch.object(llm.time, "sleep", waits.append):
        res = client.post("/api/chat", json={"message": "hello"})
    events = [json.loads(line) for line in res.text.splitlines() if line]
    text = "".join(e.get("text", "") for e in events)
    return text, check(res, sum(waits)) if not text else []


def meta_provider_case() -> list[str]:
    def ok(_):
        chunks = [{"choices": [{"delta": {"content": c}}]} for c in ("Hello ", "வணக்கம்")]
        body = "".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, content=body.encode())

    text, fails = meta_case(ok)
    if text != "Hello வணக்கம்":
        fails.append(f"streamed text wrong: {text!r}")
    for code in (401, 429, 500):
        _, f = meta_case(lambda _, code=code: httpx.Response(code, json={"error": SECRET}))
        fails += [f"{code}: {x}" for x in f]
    _, f = meta_case(lambda _: httpx.Response(200, content=b"data: [DONE]\n\n"))
    return fails + [f"empty: {x}" for x in f]


def claude_case(texts, stop_reason="end_turn", error=None) -> tuple[str, list[str], dict]:
    """Run one chat with Claude as provider, answered by a fake SDK client."""
    sent: dict = {}

    class Stream:
        text_stream = iter(texts)
        __enter__ = lambda self: self
        __exit__ = lambda *_: False
        get_final_message = lambda self: SimpleNamespace(stop_reason=stop_reason)

    def stream(**kwargs):
        sent.update(kwargs)
        if error:
            raise error
        return Stream()

    fake = SimpleNamespace(messages=SimpleNamespace(stream=stream))
    with patch.object(llm.config, "LLM_PROVIDER", "claude"), patch.object(llm, "_claude_client", lambda: fake),             patch.object(llm, "embed_query", lambda _: [0.0] * 768), patch.object(llm.time, "sleep", lambda _: None):
        history = [{"role": "assistant", "content": "hi"}]
        res = client.post("/api/chat", json={"message": "hello", "history": history})
    events = [json.loads(line) for line in res.text.splitlines() if line]
    text = "".join(e.get("text", "") for e in events)
    errs = [e["error"] for e in events if e["type"] == "error"]
    fails = ["internal error text sent to the visitor"] if SECRET in res.text else []
    return text, fails + errs, sent


def claude_provider_case() -> list[str]:
    import anthropic
    import httpx2

    text, fails, sent = claude_case(["Hello ", "there"])
    if text != "Hello there":
        fails.append(f"streamed text wrong: {text!r}")
    if sent.get("messages", [{}])[0].get("role") != "user":
        fails.append("first message sent to Claude is not from the user")
    request = httpx2.Request("POST", "https://fake.invalid")
    for code, want in ((401, llm.UNAVAILABLE), (429, llm.BUSY), (529, llm.BUSY)):
        err = anthropic.APIStatusError(SECRET, response=httpx2.Response(code, request=request), body=None)
        _, got, _ = claude_case([], error=err)
        if got != [want]:
            fails.append(f"{code}: got {got}")
    _, got, _ = claude_case([], stop_reason="refusal")
    if got != [llm.UNAVAILABLE]:
        fails.append(f"refusal: got {got}")
    return fails


CASES = [
    ("CLAUDE", "Claude provider: streaming, errors, refusal", claude_provider_case),
    ("META", "Meta provider: streaming and errors", meta_provider_case),
    ("TC13", "Gemini timeout", timeout_case),
    ("TC14", "Gemini 500 error", lambda: error_case(500, "Internal error.")),
    ("TC15", "Gemini 429 rate limit", lambda: error_case(429, "Quota exceeded. Please retry in 59s.")),
]

failed = 0
for case_id, name, run in CASES:
    fails = run()
    failed += bool(fails)
    print(f"{'FAIL' if fails else 'PASS'}  {case_id}  {name}")
    for f in fails:
        print(f"        - {f}")
print(f"\n{len(CASES) - failed}/{len(CASES)} passed")
sys.exit(1 if failed else 0)
