"""
Search tools — keyword, semantic, and hybrid search.

Tools: search_symbols, find_pattern, search_by_type
"""

from __future__ import annotations

import logging

from cake_kg.mcp_server.server import mcp, get_server_conn, get_nvidia_client
from cake_kg.mcp_server.formatters import format_response, format_node, format_error

logger = logging.getLogger(__name__)


@mcp.tool()
def search_symbols(
    query: str,
    mode: str = "keyword",
    node_type: str = "Method",
    limit: int = 20,
) -> dict:
    """
    Search for code symbols using keyword, semantic, or hybrid search.

    Modes:
      - keyword: BM25 full-text search (always available)
      - semantic: NVIDIA NIM vector similarity (requires NVIDIA_API_KEY)
      - hybrid: RRF fusion of keyword + semantic results

    Args:
        query: Search query string.
        mode: Search mode — 'keyword', 'semantic', or 'hybrid'.
        node_type: Type of nodes to search.
        limit: Maximum results.
    """
    conn = get_server_conn()
    warnings = []

    # Check for semantic availability
    embed_client = get_nvidia_client()
    if mode in ("semantic", "hybrid") and embed_client is None:
        warnings.append(
            "Semantic search unavailable: NVIDIA_API_KEY not set. "
            "Falling back to keyword search."
        )
        mode = "keyword"

    results = []

    if mode == "keyword":
        # Use Kuzu FTS
        try:
            fts_name = f"fts_{node_type.lower()}"
            result = conn.execute(
                f"CALL query_fts_index('{node_type}', '{fts_name}', $query) "
                f"YIELD node, score "
                f"RETURN node.node_id AS id, node.name AS name, score "
                f"ORDER BY score DESC LIMIT {limit}",
                {"query": query},
            )
            df = result.get_as_df()
            results = [row.to_dict() for _, row in df.iterrows()]
        except Exception as e:
            logger.debug("FTS search failed: %s", e)
            results = []

        # Fallback to fuzzy mapping if FTS fails or returns 0 results
        if not results:
            try:
                where_clauses = ["n.name CONTAINS $query", "n.name CONTAINS $camel_query"]
                params = {
                    "query": query, 
                    "camel_query": query.title().replace(' ', '')
                }

                # Multi-word handling (OR logic for words >= 3 chars)
                words = query.split()
                if len(words) > 1:
                    for i, w in enumerate(words):
                        if len(w) >= 3:
                            where_clauses.append(f"n.name CONTAINS $w_{i}")
                            where_clauses.append(f"n.name CONTAINS $wc_{i}")
                            params[f"w_{i}"] = w
                            params[f"wc_{i}"] = w.title()

                # Abbreviation expansion (if query is short, use regex to find characters)
                if len(query) <= 4 and len(words) == 1:
                    # qps -> (?i).*q.*p.*s.*
                    regex = "(?i).*" + ".*".join(list(query)) + ".*"
                    where_clauses.append("n.name =~ $regex_abbr")
                    params["regex_abbr"] = regex

                where_stmt = " OR ".join(where_clauses)

                result = conn.execute(
                    f"MATCH (n:{node_type}) "
                    f"WHERE {where_stmt} "
                    f"RETURN n.node_id AS id, n.name AS name "
                    f"LIMIT {limit}",
                    params,
                )
                df = result.get_as_df()
                results = [row.to_dict() for _, row in df.iterrows()]
            except Exception as e:
                logger.debug("Fuzzy fallback search failed: %s", e)

        if not results:
            warnings.append(
                f"No results found for '{query}' in {node_type}. "
                "The target might not be indexed under this Node Type. "
                "Suggestions: \n"
                "- Did you mean to search a 'Method', 'Action', or 'Controller'?\n"
                "- Try splitting acronyms or using shorter substrings.\n"
                "- Re-run indexing with `--force` flag."
            )

    elif mode == "semantic":
        from cake_kg.indexer.search_index import search_vector
        ids = search_vector(query, node_type, conn, embed_client, limit)
        for nid in ids:
            result = conn.execute(
                f"MATCH (n:{node_type} {{node_id: $id}}) "
                f"RETURN n.name AS name, n.node_id AS id",
                {"id": nid},
            )
            df = result.get_as_df()
            if not df.empty:
                results.append(df.iloc[0].to_dict())

    elif mode == "hybrid":
        from cake_kg.indexer.search_index import search_vector, rrf_fusion

        # BM25 results
        bm25_ids = []
        try:
            fts_name = f"fts_{node_type.lower()}"
            result = conn.execute(
                f"CALL query_fts_index('{node_type}', '{fts_name}', $query) "
                f"YIELD node, score "
                f"RETURN node.node_id AS id "
                f"ORDER BY score DESC LIMIT {limit * 2}",
                {"query": query},
            )
            df = result.get_as_df()
            bm25_ids = df["id"].tolist()
        except Exception:
            pass

        # Vector results
        vector_ids = search_vector(
            query, node_type, conn, embed_client, limit=limit * 2
        )

        # RRF fusion
        fused_ids = rrf_fusion(bm25_ids, vector_ids)[:limit]

        for nid in fused_ids:
            result = conn.execute(
                f"MATCH (n:{node_type} {{node_id: $id}}) "
                f"RETURN n.name AS name, n.node_id AS id",
                {"id": nid},
            )
            df = result.get_as_df()
            if not df.empty:
                results.append(df.iloc[0].to_dict())

    response = {
        "results": results,
        "count": len(results),
        "mode": mode,
        "query": query,
    }
    if warnings:
        response["warnings"] = warnings

    return format_response(response)


@mcp.tool()
def find_pattern(pattern: str, node_type: str = "Method", limit: int = 30) -> dict:
    """
    Find symbols matching a pattern (substring match).

    Args:
        pattern: Substring to match against symbol names.
        node_type: Type of nodes to search.
        limit: Maximum results.
    """
    conn = get_server_conn()
    result = conn.execute(
        f"MATCH (n:{node_type}) "
        f"WHERE n.name CONTAINS $pattern "
        f"RETURN n.node_id AS id, n.name AS name, n.file_path AS file_path "
        f"LIMIT {limit}",
        {"pattern": pattern},
    )
    df = result.get_as_df()
    matches = [row.to_dict() for _, row in df.iterrows()]
    return format_response({"matches": matches, "count": len(matches)})


@mcp.tool()
def search_by_type(node_type: str = "Controller", limit: int = 50) -> dict:
    """
    List all symbols of a given type.

    Args:
        node_type: Type to list (Controller, OrmTable, Action, etc.)
        limit: Maximum results.
    """
    conn = get_server_conn()
    result = conn.execute(
        f"MATCH (n:{node_type}) "
        f"RETURN n.node_id AS id, n.name AS name "
        f"ORDER BY n.name "
        f"LIMIT {limit}",
    )
    df = result.get_as_df()
    symbols = [row.to_dict() for _, row in df.iterrows()]
    return format_response({"symbols": symbols, "count": len(symbols), "type": node_type})
