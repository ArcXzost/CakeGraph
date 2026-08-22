"""
MCP Server — FastMCP server setup.

Exposes 22 tools to AI coding agents via stdio or Streamable HTTP transport.
"""

from __future__ import annotations

import logging
import os
import sys

import kuzu
from fastmcp import FastMCP

from phpkg.config import get_config, load_config
from phpkg.db.connection import get_connection, get_db, get_default_db_path

# Configure logging to stderr (never stdout — corrupts JSON-RPC)
logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="%(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# Initialize FastMCP server
mcp = FastMCP("cake-kg")

# ---------------------------------------------------------------------------
# Database + NVIDIA client singletons
# ---------------------------------------------------------------------------
_db: kuzu.Database | None = None
_conn: kuzu.Connection | None = None
# (generation, marker mtime) of the generation we currently have open.
_open_stamp: tuple[int, float] | None = None


def _configured_db_path() -> str:
    """
    Where this server should read the graph from.

    Order matters. An explicit PHPKG_DB/CAKE_KG_DB always wins. Otherwise fall
    back to PHPKG_PROJECT_ROOT, which is how the Claude Code plugin passes the
    *user's* project down: the server process starts in the plugin directory,
    so a bare relative default would resolve against the plugin instead of the
    codebase and serve an empty graph while looking perfectly healthy.
    """
    explicit = os.environ.get("PHPKG_DB") or os.environ.get("CAKE_KG_DB")
    if explicit:
        return explicit

    project_root = os.environ.get("PHPKG_PROJECT_ROOT")
    if project_root:
        from phpkg.config import get_db_path

        return get_db_path(project_root)

    config = get_config()
    return config.database.path or get_default_db_path()


def get_server_db() -> kuzu.Database:
    """Get or create the database instance."""
    global _db
    if _db is None:
        _open_generation()
    assert _db is not None
    return _db


def _open_generation() -> None:
    """Open (or reopen) the database against the current generation."""
    global _db, _conn, _open_stamp

    from phpkg.db.generations import resolve_db_path, store_for_db_path

    config = get_config()
    configured = _configured_db_path()
    resolved = resolve_db_path(configured)
    read_only = config.mcp.read_only or config.database.read_only

    # Drop the old handles first so the previous generation's lock is released
    # and it becomes eligible for garbage collection.
    _conn = None
    _db = None

    # ponytail: MCP server only serves reads, 512MB buffer pool is plenty
    _db = get_db(resolved, read_only=read_only, buffer_pool_size=512_000_000)
    _conn = get_connection(_db)
    _open_stamp = store_for_db_path(configured).marker_stamp()
    logger.info("opened graph at %s (generation %s)", resolved, _open_stamp[0])


def maybe_reload() -> bool:
    """
    Reopen the graph if the indexer has promoted a newer generation.

    Kuzu holds an exclusive cross-process lock on whatever directory it has
    open, so a long-lived reader can never see another process's writes. The
    indexer therefore writes a *new* generation directory and flips a marker;
    this notices the flip and reopens. Cheap enough to call per tool
    invocation -- it stats one small file.

    Returns True if a reload happened.
    """
    global _open_stamp

    from phpkg.db.generations import store_for_db_path

    if _db is None:
        _open_generation()
        return True

    stamp = store_for_db_path(_configured_db_path()).marker_stamp()
    if stamp == _open_stamp or stamp[0] == 0:
        return False

    logger.info("generation changed %s -> %s, reopening", _open_stamp, stamp)
    _open_generation()
    return True


def get_server_conn() -> kuzu.Connection:
    """
    Get the database connection, picking up a newly promoted generation.

    Every tool goes through here, which is what makes reindex-while-serving
    visible without restarting the server.
    """
    global _conn
    if _conn is None:
        _open_generation()
    else:
        maybe_reload()
    assert _conn is not None
    return _conn


def get_nvidia_client():
    """Returns None if NVIDIA_API_KEY not set (embeddings disabled)."""
    key = os.environ.get("NVIDIA_API_KEY")
    if not key:
        config = get_config()
        key = config.indexer.nvidia_api_key
    if not key:
        return None
    from phpkg.indexer.embeddings import get_embed_client

    return get_embed_client(key)


# ---------------------------------------------------------------------------
# Import all tool modules (registers tools via @mcp.tool())
# ---------------------------------------------------------------------------
from phpkg.mcp_server.tools import (
    cake,  # noqa: E402, F401
    crossstack,  # noqa: E402, F401
    impact,  # noqa: E402, F401
    laravel,  # noqa: E402, F401
    lookup,  # noqa: E402, F401
    meta,  # noqa: E402, F401
    navigate,  # noqa: E402, F401
    search,  # noqa: E402, F401
    semantics,  # noqa: E402, F401
)


def run_server(transport: str = "stdio", port: int = 8765) -> None:
    """Start the MCP server."""
    # Ensure config is loaded (triggers env var reading)
    load_config()

    if transport == "stdio":
        # No logging to stdout - only stderr
        logger.info("Starting cake-kg MCP server (stdio)")
        mcp.run(transport="stdio")
    elif transport == "streamable-http":
        logger.info("Starting cake-kg MCP server (HTTP port %d)", port)
        mcp.run(transport="streamable-http", port=port)
    else:
        raise ValueError(f"Unknown transport: {transport}")
