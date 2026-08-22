"""
MCP Server — FastMCP server setup.

Exposes 22 tools to AI coding agents via stdio or Streamable HTTP transport.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import kuzu
from fastmcp import FastMCP

from cake_kg.config import get_config, load_config
from cake_kg.db.connection import get_connection, get_db, get_default_db_path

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


def get_server_db() -> kuzu.Database:
    """Get or create the database instance."""
    global _db
    if _db is None:
        config = get_config()
        db_path = os.environ.get("CAKE_KG_DB", config.database.path)
        read_only = config.mcp.read_only or config.database.read_only
        # ponytail: MCP server only serves reads, 512MB buffer pool is plenty
        _db = get_db(db_path, read_only=read_only, buffer_pool_size=512_000_000)
    return _db


def get_server_conn() -> kuzu.Connection:
    """Get or create the database connection."""
    global _conn
    if _conn is None:
        _conn = get_connection(get_server_db())
    return _conn


def get_nvidia_client():
    """Returns None if NVIDIA_API_KEY not set (embeddings disabled)."""
    key = os.environ.get("NVIDIA_API_KEY")
    if not key:
        config = get_config()
        key = config.indexer.nvidia_api_key
    if not key:
        return None
    from cake_kg.indexer.embeddings import get_embed_client

    return get_embed_client(key)


# ---------------------------------------------------------------------------
# Import all tool modules (registers tools via @mcp.tool())
# ---------------------------------------------------------------------------
from cake_kg.mcp_server.tools import (
    cake,  # noqa: E402, F401
    impact,  # noqa: E402, F401
    lookup,  # noqa: E402, F401
    meta,  # noqa: E402, F401
    navigate,  # noqa: E402, F401
    search,  # noqa: E402, F401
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
