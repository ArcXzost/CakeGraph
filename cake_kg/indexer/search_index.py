"""
Search Index — BM25, NVIDIA NIM vector search, and RRF fusion.

Provides three search modes:
  - keyword: BM25 full-text search
  - semantic: vector similarity via NVIDIA NIM embeddings
  - hybrid: RRF fusion of BM25 + vector results
"""

from __future__ import annotations

import logging
import pickle
from pathlib import Path
from typing import Any

import kuzu

from cake_kg.indexer.embeddings import (
    embed_passages,
    embed_query,
    get_embed_client,
    EMBED_DIM,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# BM25 Index
# ---------------------------------------------------------------------------
class BM25Index:
    """
    BM25 keyword search index.

    Indexes symbol names + docblocks. Serialized to disk with pickle.
    """

    def __init__(self):
        self._corpus: list[str] = []
        self._node_ids: list[str] = []
        self._bm25 = None

    def build(self, conn: kuzu.Connection) -> None:
        """Build the BM25 index from KuzuDB data."""
        from rank_bm25 import BM25Okapi

        self._corpus = []
        self._node_ids = []

        # Index searchable node types
        for node_type, name_col, extra_col in [
            ("Method", "name", "docblock"),
            ("Action", "name", "route_path"),
            ("OrmTable", "name", "db_table_name"),
            ("Controller", "name", "fqn"),
            ("Behavior", "name", "fqn"),
            ("Component", "name", "fqn"),
        ]:
            try:
                result = conn.execute(
                    f"MATCH (n:{node_type}) "
                    f"RETURN n.node_id AS id, n.{name_col} AS name, "
                    f"n.{extra_col} AS extra"
                )
                df = result.get_as_df()
                for _, row in df.iterrows():
                    text = f"{row['name']} {row.get('extra', '') or ''}".strip()
                    self._corpus.append(text)
                    self._node_ids.append(row["id"])
            except Exception as e:
                logger.debug("Skipping BM25 for %s: %s", node_type, e)

        if self._corpus:
            tokenized = [doc.lower().split() for doc in self._corpus]
            self._bm25 = BM25Okapi(tokenized)
            logger.info("Built BM25 index with %d documents", len(self._corpus))
        else:
            logger.warning("No documents to index for BM25")

    def search(self, query: str, limit: int = 20) -> list[str]:
        """Search the BM25 index. Returns ranked node_ids."""
        if self._bm25 is None:
            return []

        tokenized_query = query.lower().split()
        scores = self._bm25.get_scores(tokenized_query)

        # Get top results
        ranked = sorted(
            range(len(scores)),
            key=lambda i: scores[i],
            reverse=True,
        )[:limit]

        return [self._node_ids[i] for i in ranked if scores[i] > 0]

    def save(self, path: str | Path) -> None:
        """Serialize the index to disk."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump(
                {
                    "corpus": self._corpus,
                    "node_ids": self._node_ids,
                    "bm25": self._bm25,
                },
                f,
            )
        logger.info("Saved BM25 index to %s", path)

    def load(self, path: str | Path) -> bool:
        """Load the index from disk. Returns True if successful."""
        path = Path(path)
        if not path.exists():
            return False

        try:
            with open(path, "rb") as f:
                data = pickle.load(f)
            self._corpus = data["corpus"]
            self._node_ids = data["node_ids"]
            self._bm25 = data["bm25"]
            logger.info("Loaded BM25 index with %d documents", len(self._corpus))
            return True
        except Exception as e:
            logger.warning("Failed to load BM25 index: %s", e)
            return False


# ---------------------------------------------------------------------------
# Vector Index
# ---------------------------------------------------------------------------
def build_vector_index(conn: kuzu.Connection, api_key: str) -> None:
    """
    Build NVIDIA NIM vector embeddings for all searchable symbols.

    Only called when --embeddings flag is passed to `cake-kg index`.
    Requires NVIDIA_API_KEY env var or explicit api_key argument.
    """
    client = get_embed_client(api_key)
    if client is None:
        logger.error("Cannot build vector index: embedding client unavailable")
        return

    # Add embedding columns (idempotent — skip if exists)
    for node_type in ["Method", "Action", "OrmTable", "Controller",
                      "Behavior", "Component"]:
        try:
            conn.execute(
                f"ALTER TABLE {node_type} "
                f"ADD embedding FLOAT[{EMBED_DIM}]"
            )
        except Exception:
            pass  # column already exists on re-index

    for node_type, name_col, extra_col in [
        ("Method", "name", "docblock"),
        ("Action", "name", "route_path"),
        ("OrmTable", "name", "db_table_name"),
        ("Controller", "name", "fqn"),
        ("Behavior", "name", "fqn"),
        ("Component", "name", "fqn"),
    ]:
        result = conn.execute(
            f"MATCH (n:{node_type}) "
            f"RETURN n.node_id AS id, n.{name_col} AS name, "
            f"n.{extra_col} AS extra"
        )
        df = result.get_as_df()
        if df.empty:
            continue

        texts = [
            f"{row['name']} {row.get('extra', '') or ''}".strip()
            for _, row in df.iterrows()
        ]

        # ALWAYS use input_type='passage' when indexing
        logger.info("Embedding %d %s nodes...", len(texts), node_type)
        embeddings = embed_passages(texts, client, input_type="passage")

        for i, (_, row) in enumerate(df.iterrows()):
            if i < len(embeddings):
                conn.execute(
                    f"MATCH (n:{node_type} {{node_id: $id}}) "
                    "SET n.embedding = $emb",
                    {"id": row["id"], "emb": embeddings[i]},
                )

    # Create cosine vector indexes
    for node_type in ["Method", "Action", "OrmTable", "Controller"]:
        try:
            conn.execute(
                f"CALL CREATE_VECTOR_INDEX('{node_type}', "
                f"'{node_type.lower()}_vec_idx', 'embedding', "
                f"metric := 'cosine')"
            )
        except Exception:
            pass  # index already exists

    logger.info("Vector index build complete")


def search_vector(
    query: str,
    node_type: str,
    conn: kuzu.Connection,
    client: Any,
    limit: int = 20,
) -> list[str]:
    """Return node_ids ranked by cosine similarity to query embedding."""
    # ALWAYS use input_type='query' at search time
    vec = embed_query(query, client)
    result = conn.execute(
        f"CALL QUERY_VECTOR_INDEX('{node_type}', '{node_type.lower()}_vec_idx',"
        f" $vec, {limit}) "
        "YIELD node, distance "
        "RETURN node.node_id AS node_id "
        "ORDER BY distance ASC",
        {"vec": vec},
    )
    df = result.get_as_df()
    return df["node_id"].tolist() if not df.empty else []


# ---------------------------------------------------------------------------
# RRF Fusion
# ---------------------------------------------------------------------------
def rrf_fusion(
    bm25_results: list[str],
    vector_results: list[str],
    k: int = 60,
) -> list[str]:
    """
    Reciprocal Rank Fusion of BM25 and vector result lists.

    Formula: score(d) = sum(1 / (k + rank_i(d)))
    """
    scores: dict[str, float] = {}
    for rank, node_id in enumerate(bm25_results):
        scores[node_id] = scores.get(node_id, 0) + 1 / (k + rank + 1)
    for rank, node_id in enumerate(vector_results):
        scores[node_id] = scores.get(node_id, 0) + 1 / (k + rank + 1)
    return sorted(scores.keys(), key=lambda n: scores[n], reverse=True)
