"""Retrieval + answer generation."""
from dataclasses import dataclass
from typing import Iterator

from . import config, llm
from .store import collection

SYSTEM_PROMPT = """You are a helpful assistant that answers questions using ONLY the provided context excerpts.

Rules:
- Base every answer on the context. If the context does not contain the answer, say you don't know based on the available documents — do not guess.
- Each excerpt may start with "Section: ..." — that heading tells you who or what the excerpt applies to. Respect it: e.g. a fee from a section for international/SAARC students must not be presented as the fee for everyone, and figures from sections marked unofficial or unverified must be labelled as such.
- When information differs between sections, state which applies to whom instead of merging them.
- Do not put source numbers or citation markers such as [1] or [2][3] in your answer; the page lists the sources separately.
- Be concise and use Markdown (lists, bold, short paragraphs) when it helps readability.
- Answer in the same language the user writes in."""


@dataclass
class Hit:
    n: int
    source: str
    chunk: int
    text: str
    distance: float


def retrieve(query: str, k: int = config.TOP_K) -> list[Hit]:
    col = collection()
    if col.count() == 0:
        return []
    res = col.query(
        query_embeddings=[llm.embed_query(query)],
        n_results=min(k, col.count()),
        include=["documents", "metadatas", "distances"],
    )
    hits = []
    for doc, meta, dist in zip(res["documents"][0], res["metadatas"][0], res["distances"][0]):
        if dist <= config.MAX_DISTANCE:
            hits.append(Hit(len(hits) + 1, meta["source"], meta["chunk"], doc, round(dist, 4)))
    return hits


def _search_query(message: str, history: list[dict]) -> str:
    # Follow-ups like "what about the second one?" need the previous question for context.
    prev = [h["content"] for h in history if h.get("role") == "user"][-1:]
    return "\n".join(prev + [message])


def answer(message: str, history: list[dict]) -> tuple[list[Hit], Iterator[str]]:
    hits = retrieve(_search_query(message, history))
    context = "\n\n".join(f"[{h.n}] (source: {h.source})\n{h.text}" for h in hits) or "(no relevant context found)"

    turns = [{"role": t["role"], "content": t["content"]} for t in history[-10:] if t["content"]]
    turns.append({"role": "user", "content": f"Context:\n{context}\n\nQuestion: {message}"})
    return hits, llm.stream_answer(SYSTEM_PROMPT, turns)
