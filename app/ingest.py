"""Load .docx/.txt/.md files, split into chunks, embed with Gemini, store in ChromaDB.

Run directly to (re)index the data folder:  python -m app.ingest
Only new or changed files are re-embedded; deleted files are removed from the index.
"""
import hashlib
import re
import threading
from pathlib import Path

from docx import Document

from . import config, llm
from .store import collection


# ---------- loading ----------

def read_file(path: Path) -> str:
    if path.suffix.lower() == ".docx":
        doc = Document(str(path))
        parts = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" | ".join(cell.text.strip() for cell in row.cells))
        return "\n".join(parts)
    return path.read_text(encoding="utf-8", errors="ignore")


# ---------- chunking ----------

def split_text(text: str, size: int = config.CHUNK_SIZE, overlap: int = config.CHUNK_OVERLAP) -> list[str]:
    """Paragraph-aware splitter: packs paragraphs up to `size` chars, falls back to
    sentence/word splits for long paragraphs, and carries `overlap` chars between chunks."""
    text = re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n")).strip()
    if not text:
        return []

    pieces: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if len(para) <= size:
            pieces.append(para)
            continue
        # long paragraph (or table/list): split on lines first, so table rows stay whole;
        # only a single over-long line is split on sentences, then hard-wrapped.
        block = ""
        for line in para.split("\n"):
            if len(line) > size and not line.lstrip().startswith("|"):  # never cut a table row
                if block:
                    pieces.append(block)
                    block = ""
                for sent in re.split(r"(?<=[.!?])\s+", line):
                    while len(sent) > size:
                        cut = sent.rfind(" ", 0, size)
                        cut = cut if cut > size // 2 else size
                        pieces.append(sent[:cut].strip())
                        sent = sent[cut:].strip()
                    if sent:
                        pieces.append(sent)
            elif len(block) + len(line) + 1 > size:
                pieces.append(block)
                block = line
            else:
                block = f"{block}\n{line}" if block else line
        if block:
            pieces.append(block)

    chunks: list[str] = []
    current = ""
    for piece in pieces:
        candidate = f"{current}\n\n{piece}" if current else piece
        if len(candidate) <= size:
            current = candidate
            continue
        chunks.append(current)
        tail = current[-overlap:] if overlap else ""
        # Start the overlap on a line boundary (keeps table rows whole), else a word boundary.
        if "\n" in tail:
            tail = tail[tail.find("\n") + 1 :].strip()
        elif current.rsplit("\n", 1)[-1].lstrip().startswith("|"):
            tail = ""  # a partial table row would only confuse; the header is re-added anyway
        elif " " in tail:
            tail = tail[tail.find(" ") + 1 :]
        current = f"{tail}\n\n{piece}" if tail and len(tail) + len(piece) + 2 <= size else piece
    if current:
        chunks.append(current)
    return chunks


HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def split_sections(text: str) -> list[tuple[str, str]]:
    """Split Markdown into (heading path, body) pairs, e.g. ("Fees > SAARC Students", "...").
    Text without headings comes back as a single section with an empty path."""
    sections: list[tuple[str, str]] = []
    path: list[tuple[int, str]] = []
    body: list[str] = []
    in_code = False

    def flush():
        if "\n".join(body).strip():
            # Drop the document title when there are deeper headings: it says nothing new.
            names = [t for _, t in path][1:] if len(path) > 1 else [t for _, t in path]
            sections.append((" > ".join(names), "\n".join(body)))
        body.clear()

    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        m = None if in_code else HEADING.match(line)
        if m:
            flush()
            level = len(m.group(1))
            path = [(lvl, t) for lvl, t in path if lvl < level] + [(level, m.group(2).strip("*_ "))]
        else:
            body.append(line)
    flush()
    return sections


def chunk_document(path: Path) -> list[str]:
    """Chunks that each carry their section heading path, so a chunk taken from the middle
    of a table or list still says what it is about (e.g. which student group a fee applies to)."""
    text = read_file(path)
    sections = split_sections(text) if path.suffix.lower() in {".md", ".markdown"} else [("", text)]
    chunks = []
    for heading, body in sections:
        prefix = f"Section: {heading}\n\n" if heading else ""
        header = _table_header(body)
        for c in split_text(body, config.CHUNK_SIZE - len(prefix) - len(header)):
            # A chunk cut from the middle of a table gets the column headers back.
            if header and TABLE_ROW.search(c) and not TABLE_SEP.search(c):
                c = f"{header}\n{c}"
            chunks.append(prefix + c)
    return chunks


TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$", re.M)
TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$", re.M)


def _table_header(body: str) -> str:
    """Header + separator lines of the first Markdown table in a section ('' if none)."""
    lines = body.splitlines()
    for i in range(1, len(lines)):
        if TABLE_SEP.match(lines[i]) and TABLE_ROW.match(lines[i - 1]):
            return f"{lines[i - 1]}\n{lines[i]}"
    return ""


# ---------- indexing ----------

def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _indexed_sources() -> dict[str, str]:
    """source -> file hash, for everything currently in the index."""
    got = collection().get(include=["metadatas"])
    return {m["source"]: m["hash"] for m in got["metadatas"] or []}


def index_file(path: Path, source: str | None = None) -> int:
    source = source or path.relative_to(config.DATA_DIR).as_posix()
    file_hash = _file_hash(path)
    col = collection()
    chunks = chunk_document(path)
    # Embed first: if Gemini fails, the previously indexed version stays searchable.
    # The file name prefix tells the embedding which document a chunk came from.
    vectors = llm.embed_documents([f"Document: {path.stem}\n\n{c}" for c in chunks]) if chunks else []
    col.delete(where={"source": source})
    if not chunks:
        return 0
    col.add(
        ids=[f"{source}::{i}" for i in range(len(chunks))],
        documents=chunks,
        embeddings=vectors,
        metadatas=[{"source": source, "hash": file_hash, "chunk": i} for i in range(len(chunks))],
    )
    return len(chunks)


_lock = threading.Lock()  # one indexing run at a time (startup, upload, re-index)


def ingest_all(force: bool = False) -> dict:
    with _lock:
        return _ingest_all(force)


def _ingest_all(force: bool) -> dict:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    files = {
        p.relative_to(config.DATA_DIR).as_posix(): p
        for p in config.DATA_DIR.rglob("*")
        if p.is_file() and p.suffix.lower() in config.SUPPORTED_EXTS and not p.name.startswith("~$")
    }
    indexed = _indexed_sources()
    report = {"added": [], "updated": [], "unchanged": [], "removed": [], "errors": {}}

    for source in set(indexed) - set(files):
        collection().delete(where={"source": source})
        report["removed"].append(source)

    for source, path in sorted(files.items()):
        try:
            if not force and indexed.get(source) == _file_hash(path):
                report["unchanged"].append(source)
                continue
            n = index_file(path, source)
            key = "updated" if source in indexed else "added"
            report[key].append(f"{source} ({n} chunks)")
        except Exception as e:  # keep going if one file is broken
            report["errors"][source] = str(e)
    return report


if __name__ == "__main__":
    import argparse
    import json

    ap = argparse.ArgumentParser(description="Index documents in the data folder.")
    ap.add_argument("--force", action="store_true", help="re-embed every file")
    print(json.dumps(ingest_all(force=ap.parse_args().force), indent=2))
