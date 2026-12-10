"""Central settings, read from environment variables / .env."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
# Needed for upload / re-index. Empty = those actions are disabled.
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
# Who writes the answers: "gemini", "claude" or "meta". Left empty, it is Meta when
# META_API_KEY is set, otherwise Gemini. Gemini is always needed for document search.
META_API_KEY = os.getenv("META_API_KEY", "").strip()
META_BASE_URL = "https://api.meta.ai/v1"
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "").strip().lower() or ("meta" if META_API_KEY else "gemini")
if LLM_PROVIDER not in {"gemini", "claude", "meta"}:
    raise RuntimeError(f"LLM_PROVIDER must be gemini, claude or meta, not {LLM_PROVIDER!r}")
CHAT_MODEL = {
    "gemini": os.getenv("CHAT_MODEL", "gemini-3.5-flash"),
    "claude": os.getenv("CLAUDE_MODEL", "claude-haiku-5-5"),
    "meta": os.getenv("META_MODEL", "muse-ember-1.0"),
}[LLM_PROVIDER]
EMBED_MODEL = os.getenv("EMBED_MODEL", "gemini-embedding-001")
EMBED_DIM = int(os.getenv("EMBED_DIM", "768"))

DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
DB_DIR = Path(os.getenv("DB_DIR", ROOT / "storage" / "chroma"))
COLLECTION = os.getenv("COLLECTION", "documents")

CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "1000"))  # characters
CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "150"))
TOP_K = int(os.getenv("TOP_K", "5"))
# Cosine distance above this is treated as "not relevant" (0 = identical, 2 = opposite).
MAX_DISTANCE = float(os.getenv("MAX_DISTANCE", "0.6"))

# Questions one visitor (IP address) may ask. 0 turns a limit off.
QUESTIONS_PER_10_MIN = int(os.getenv("QUESTIONS_PER_10_MIN", "10"))
QUESTIONS_PER_DAY = int(os.getenv("QUESTIONS_PER_DAY", "40"))
# Number of reverse proxies in front of the app (0 = none). Most hosts need 1.
TRUST_PROXY = int(os.getenv("TRUST_PROXY", "0") or 0)
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "10"))

SUPPORTED_EXTS = {".docx", ".txt", ".md", ".markdown"}


def require_api_key() -> str:
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set. Copy .env.example to .env and add your key.")
    return GEMINI_API_KEY
