"""
Local embeddings (free, no API calls). Uses fastembed + bge-small, which outputs 384 numbers
per text, matching vector(384) in the schema. English-focused model.
The first call downloads the model (~130 MB) and caches it.
"""
import asyncio
import logging
import sys
import types
from functools import lru_cache

log = logging.getLogger(__name__)

MODEL_NAME = "BAAI/bge-small-en-v1.5"
DIM = 384


def _load_text_embedding():
    """Import fastembed's TextEmbedding.

    fastembed imports a helper (py_rust_stemmers) that is only used by its keyword-search (BM25) features,
    which this app never uses. Some company laptops block that one compiled file (Application Control:
    "DLL load failed"). If that is the only problem, substitute an inert stand-in so the dense embeddings
    we actually use still work. Nothing blocked is executed.
    """
    try:
        from fastembed import TextEmbedding
    except ImportError as exc:
        if "py_rust_stemmers" not in str(exc):
            raise
        stub = types.ModuleType("py_rust_stemmers")

        class SnowballStemmer:                      # only needed by fastembed's BM25 search, which we do not use
            def __init__(self, *args, **kwargs):
                raise RuntimeError("py_rust_stemmers is unavailable on this machine (BM25 search is not supported)")

        stub.SnowballStemmer = SnowballStemmer
        sys.modules["py_rust_stemmers"] = stub
        log.warning("py_rust_stemmers is blocked on this machine; continuing without it (not needed for embeddings)")
        from fastembed import TextEmbedding
    return TextEmbedding


@lru_cache(maxsize=1)
def _model():
    return _load_text_embedding()(model_name=MODEL_NAME)


def _embed_documents(texts: list[str]) -> list[list[float]]:
    return [vector.tolist() for vector in _model().embed(texts)]


def _embed_query(text: str) -> list[float]:
    return next(iter(_model().query_embed(text))).tolist()


async def embed_texts(texts: list[str]) -> list[list[float]]:
    """Embed page chunks. Runs in a worker thread so the server stays responsive."""
    return await asyncio.to_thread(_embed_documents, texts)


async def embed_query(text: str) -> list[float]:
    """Embed a visitor's question (bge uses a special prefix for questions)."""
    return await asyncio.to_thread(_embed_query, text)
