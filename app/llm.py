"""LLM calls: Gemini for embeddings (document search); Gemini, Claude or Meta for answers."""
import json
import logging
import re
import time
from functools import lru_cache
from typing import Iterator

import anthropic
import httpx
from google import genai
from google.genai import errors, types

from . import config

log = logging.getLogger("uvicorn.error")

EMBED_BATCH = 100  # Gemini's max texts per embed request
TIMEOUT_S = 30  # longest silence tolerated from either API
MAX_INDEX_WAIT = 90  # indexing waits out per-minute limits, never daily ones
RETRY_ONCE = {500, 502, 503, 529}

BUSY = "The assistant is busy right now. Please try again in a little while."
UNAVAILABLE = "Sorry, I couldn't get an answer just now. Please try again."


class LLMError(Exception):
    """`str(e)` is safe to show to visitors; details go to the server log only."""


@lru_cache(maxsize=1)
def client() -> genai.Client:
    return genai.Client(api_key=config.require_api_key(), http_options=types.HttpOptions(timeout=TIMEOUT_S * 1000))


@lru_cache(maxsize=1)
def _meta_client() -> httpx.Client:
    return httpx.Client(
        base_url=config.META_BASE_URL,
        headers={"Authorization": f"Bearer {config.META_API_KEY}"},
        timeout=TIMEOUT_S,
    )


@lru_cache(maxsize=1)
def _claude_client() -> anthropic.Anthropic:
    # Credentials come from ANTHROPIC_API_KEY or an `ant auth login` profile.
    # stream_answer does the retrying, so the SDK's own retries are off.
    return anthropic.Anthropic(timeout=TIMEOUT_S, max_retries=0)


# ---------- embeddings ----------

def _retry_delay(err: errors.APIError) -> float:
    """Seconds Gemini asks us to wait after a 429. Understands '59s' and '16h34m15.02s'."""
    m = re.search(r"retry in (?:(\d+)h)?(?:(\d+)m(?!s))?([\d.]+)s", str(err))
    if not m:
        return 60.0
    hours, minutes, seconds = m.groups()
    return int(hours or 0) * 3600 + int(minutes or 0) * 60 + float(seconds) + 1


def _embed(texts: list[str], task_type: str, max_retries: int) -> list[list[float]]:
    out: list[list[float]] = []
    for i in range(0, len(texts), EMBED_BATCH):
        batch = texts[i : i + EMBED_BATCH]
        for attempt in range(max_retries + 1):
            try:
                resp = client().models.embed_content(
                    model=config.EMBED_MODEL,
                    contents=batch,
                    config=types.EmbedContentConfig(
                        task_type=task_type,
                        output_dimensionality=config.EMBED_DIM,
                    ),
                )
                break
            except errors.APIError as e:
                if e.code != 429 or attempt == max_retries or _retry_delay(e) > MAX_INDEX_WAIT:
                    raise
                wait = _retry_delay(e)
                print(f"Rate limited by Gemini; waiting {wait:.0f}s before retrying…", flush=True)
                time.sleep(wait)
        out.extend(e.values for e in resp.embeddings)
    return out


def embed_documents(texts: list[str]) -> list[list[float]]:
    return _embed(texts, "RETRIEVAL_DOCUMENT", max_retries=6)


def embed_query(text: str) -> list[float]:
    # A visitor is waiting: fail at once instead of sleeping.
    return _embed([text], "RETRIEVAL_QUERY", max_retries=0)[0]


# ---------- answers ----------

def _meta_stream(system: str, turns: list[dict]) -> Iterator[str]:
    payload = {
        "model": config.CHAT_MODEL,
        "messages": [{"role": "system", "content": system}, *turns],
        "stream": True,
        "reasoning_effort": "low",
        "max_completion_tokens": 4000,
    }
    with _meta_client().stream("POST", "/chat/completions", json=payload) as res:
        if res.status_code != 200:
            res.read()
            raise httpx.HTTPStatusError(
                f"Meta API {res.status_code}: {res.text[:500]}", request=res.request, response=res
            )
        for line in res.iter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                return
            event = json.loads(data)
            if "error" in event:
                raise RuntimeError(f"Meta API stream error: {event['error']}")
            for choice in event.get("choices") or []:
                text = (choice.get("delta") or {}).get("content")
                if text:
                    yield text


def _gemini_stream(system: str, turns: list[dict]) -> Iterator[str]:
    contents = [
        types.Content(role="model" if t["role"] == "assistant" else "user", parts=[types.Part(text=t["content"])])
        for t in turns
    ]
    stream = client().models.generate_content_stream(
        model=config.CHAT_MODEL,
        contents=contents,
        config=types.GenerateContentConfig(system_instruction=system, temperature=0.2),
    )
    for chunk in stream:
        if chunk.text:
            yield chunk.text


def _claude_stream(system: str, turns: list[dict]) -> Iterator[str]:
    while turns and turns[0]["role"] == "assistant":  # the first message must be from the user
        turns = turns[1:]
    with _claude_client().messages.stream(
        model=config.CHAT_MODEL,
        max_tokens=4000,
        system=system,
        messages=turns,
        output_config={"effort": "low"},  # quick, cheap answers for FAQ lookups
    ) as stream:
        yield from stream.text_stream
        if stream.get_final_message().stop_reason == "refusal":
            raise RuntimeError("Claude declined the request")


PROVIDERS = {"gemini": _gemini_stream, "claude": _claude_stream, "meta": _meta_stream}


def _status(e: Exception) -> int | None:
    if isinstance(e, errors.APIError):
        return e.code
    if isinstance(e, anthropic.APIStatusError):
        return e.status_code
    if isinstance(e, httpx.HTTPStatusError):
        return e.response.status_code
    return None


def stream_answer(system: str, turns: list[dict]) -> Iterator[str]:
    """Streams the answer to `turns` ([{role, content}]). Raises LLMError on any failure.
    A server error before the first token is retried once; rate limits are not retried."""
    provider = PROVIDERS[config.LLM_PROVIDER]
    for attempt in (1, 2):
        started = False
        try:
            for text in provider(system, turns):
                started = True
                yield text
            if not started:
                raise RuntimeError("empty answer")
            return
        except Exception as e:
            code = _status(e)
            if attempt == 1 and not started and code in RETRY_ONCE:
                time.sleep(2)
                continue
            log.error("Answer failed (%s): %s", config.LLM_PROVIDER, e)
            raise LLMError(BUSY if code in (429, 529) else UNAVAILABLE) from e
