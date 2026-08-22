"""
NVIDIA NeMo Retriever embedding client.

Model: nvidia/llama-nemotron-embed-1b-v2
  - Embedding dim : 2048 (Matryoshka -- full resolution, highest quality)
  - Max context   : 8192 tokens
  - input_type    : 'passage' for indexed documents, 'query' for search queries
                    CRITICAL: mixing these degrades retrieval quality.
"""

from __future__ import annotations

import logging
from typing import Literal

logger = logging.getLogger(__name__)

NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
EMBED_MODEL = "nvidia/llama-nemotron-embed-1b-v2"
EMBED_DIM = 2048  # full Matryoshka dimension
EMBED_BATCH_SIZE = 96  # safe batch size for 8192-token documents


def get_embed_client(api_key: str):
    """
    Create an OpenAI-compatible client pointed at NVIDIA NIM.

    Returns None if openai package is not installed.
    """
    try:
        from openai import OpenAI
        return OpenAI(api_key=api_key, base_url=NVIDIA_BASE_URL)
    except ImportError:
        logger.warning(
            "openai package not installed. "
            "Install with: pip install 'cake-kg[embeddings]'"
        )
        return None


def embed_passages(
    texts: list[str],
    client,
    input_type: Literal["passage", "query"] = "passage",
) -> list[list[float]]:
    """
    Embed a list of texts. Returns list of float lists, shape (len(texts), 2048).

    input_type='passage'  -> use when indexing code symbols (documents)
    input_type='query'    -> use when embedding a user search query
    """
    try:
        import numpy as np
    except ImportError:
        logger.warning("numpy not installed, returning empty embeddings")
        return []

    all_embeddings: list[list[float]] = []

    for i in range(0, len(texts), EMBED_BATCH_SIZE):
        batch = texts[i: i + EMBED_BATCH_SIZE]
        response = client.embeddings.create(
            input=batch,
            model=EMBED_MODEL,
            encoding_format="float",
            extra_body={
                "input_type": input_type,
                "truncate": "END",  # truncate from tail at 8192 tokens
            },
        )
        batch_vecs = [
            item.embedding
            for item in sorted(response.data, key=lambda x: x.index)
        ]
        all_embeddings.extend(batch_vecs)

    return all_embeddings


def embed_query(query: str, client) -> list[float]:
    """Single query embedding for use at search time."""
    response = client.embeddings.create(
        input=[query],
        model=EMBED_MODEL,
        encoding_format="float",
        extra_body={"input_type": "query", "truncate": "END"},
    )
    return response.data[0].embedding
