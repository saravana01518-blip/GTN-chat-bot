"""ChromaDB persistent vector store (embeddings are supplied by Gemini, not Chroma)."""
from functools import lru_cache

import chromadb
from chromadb.config import Settings

from . import config


@lru_cache(maxsize=1)
def _client() -> chromadb.ClientAPI:
    config.DB_DIR.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(config.DB_DIR), settings=Settings(anonymized_telemetry=False))


def collection():
    return _client().get_or_create_collection(
        name=config.COLLECTION,
        metadata={"hnsw:space": "cosine"},
        embedding_function=None,
    )
