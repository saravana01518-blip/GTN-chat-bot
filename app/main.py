"""FastAPI server: chat API + document upload/indexing + static chat UI.

Run:  uvicorn app.main:app --reload
"""
import json
import logging
import re
import secrets
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import config, ingest, limits, llm, rag
from .store import collection

STATIC = config.ROOT / "static"
log = logging.getLogger("uvicorn.error")

app = FastAPI(title="GTN RAG Chatbot", docs_url=None, redoc_url=None, openapi_url=None)


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=12000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    history: list[Turn] = Field(default=[], max_length=10)

    @field_validator("message")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message is blank")
        return value


def require_admin(request: Request, x_admin_password: str = Header("")) -> None:
    if not config.ADMIN_PASSWORD:
        raise HTTPException(403, "Admin actions are disabled: set ADMIN_PASSWORD in .env")
    ip = limits.visitor_ip(request)
    wait = limits.admin_failures.retry_after(ip)
    if wait:
        raise limits.too_many(wait, "admin sign-in attempts")
    if not secrets.compare_digest(x_admin_password.encode(), config.ADMIN_PASSWORD.encode()):
        limits.admin_failures.record(ip)
        raise HTTPException(401, "Wrong admin password")


@app.on_event("startup")
def _startup() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    # A fresh server has no index yet: build it in the background so the site comes up at once.
    if collection().count() == 0:
        threading.Thread(target=_build_index, daemon=True).start()


def _build_index() -> None:
    log.info("Search index is empty; indexing %s ...", config.DATA_DIR)
    try:
        log.info("Indexing finished: %s", json.dumps(ingest.ingest_all()))
    except Exception:
        log.exception("Indexing failed")


# Always re-check the page so visitors get new script versions after an update.
def _page() -> FileResponse:
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/")
def index() -> FileResponse:
    return _page()


@app.get("/admin")
def admin_page() -> FileResponse:
    return _page()


@app.get("/api/admin/check", dependencies=[Depends(require_admin)])
def admin_check() -> dict:
    return {"ok": True}


@app.get("/api/stats")
def stats() -> dict:
    metas = collection().get(include=["metadatas"])["metadatas"] or []
    sources = sorted({m["source"] for m in metas})
    return {"chunks": len(metas), "documents": sources, "model": config.CHAT_MODEL}


@app.post("/api/chat")
def chat(req: ChatRequest, request: Request) -> StreamingResponse:
    """Streams newline-delimited JSON: one `sources` event, many `delta` events, then `done`."""
    ip = limits.visitor_ip(request)
    wait = limits.questions.retry_after(ip)
    if wait:
        raise limits.too_many(wait, "questions")
    limits.questions.record(ip)  # counted before any Gemini call, so failed answers count too
    try:
        hits, stream = rag.answer(req.message, [t.model_dump() for t in req.history])
    except Exception as e:
        log.error("Retrieval failed: %s", e)
        busy = getattr(e, "code", None) == 429
        raise HTTPException(429 if busy else 500, llm.BUSY if busy else llm.UNAVAILABLE) from e

    def events():
        yield json.dumps({"type": "sources", "sources": [asdict(h) for h in hits]}) + "\n"
        try:
            for text in stream:
                yield json.dumps({"type": "delta", "text": text}) + "\n"
        except llm.LLMError as e:
            yield json.dumps({"type": "error", "error": str(e)}) + "\n"
        except Exception:
            log.exception("Chat stream failed")
            yield json.dumps({"type": "error", "error": llm.UNAVAILABLE}) + "\n"
        yield json.dumps({"type": "done"}) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")


@app.post("/api/upload", dependencies=[Depends(require_admin)])
def upload(files: list[UploadFile] = File(...)) -> dict:
    # Check every file before saving any, so a bad one doesn't leave the others half-done.
    max_bytes = config.MAX_UPLOAD_MB * 1024 * 1024
    ready = []
    for f in files:
        name = re.sub(r"[^\w.\- ]", "_", Path(f.filename or "file").name)
        if Path(name).suffix.lower() not in config.SUPPORTED_EXTS:
            raise HTTPException(400, f"Unsupported file type: {name}. Use .docx, .txt or .md")
        data = f.file.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise HTTPException(413, f"{name} is larger than {config.MAX_UPLOAD_MB} MB")
        ready.append((name, data))
    for name, data in ready:
        (config.DATA_DIR / name).write_bytes(data)
    return {"saved": [n for n, _ in ready], "index": ingest.ingest_all()}


@app.post("/api/reindex", dependencies=[Depends(require_admin)])
def reindex(force: bool = False) -> dict:
    return ingest.ingest_all(force=force)


app.mount("/static", StaticFiles(directory=STATIC), name="static")
