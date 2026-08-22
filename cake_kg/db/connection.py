"""
KuzuDB connection factory.

Provides database and connection creation for the indexer and MCP server.
"""

from __future__ import annotations

from pathlib import Path

import kuzu

from cake_kg.config import get_db_path

DEFAULT_DB_DIR = ".cake-kg"
DEFAULT_DB_NAME = "graph.db"


def get_default_db_path(project_root: str = ".") -> str:
    """Return the default database path for a project."""
    return str(Path(project_root) / DEFAULT_DB_DIR / DEFAULT_DB_NAME)


def get_db(
    db_path: str | None = None,
    read_only: bool | None = False,
    buffer_pool_size: int = 0,
) -> kuzu.Database:
    """
    Create or open a KuzuDB database.

    Args:
        db_path: Path to the database directory. If None, uses config or default.
        read_only: Open database in read-only mode (allows concurrent readers).
        buffer_pool_size: Buffer pool in bytes. 0 = default (80%% of system RAM).
                          Indexer sets 2GB to avoid OOM. MCP server sets 512MB.
    """
    if db_path is None:
        db_path = get_db_path()

    # Ensure parent directory exists
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    return kuzu.Database(
        db_path, read_only=read_only, buffer_pool_size=buffer_pool_size
    )


def get_connection(db: kuzu.Database) -> kuzu.Connection:
    """Create a synchronous connection (for the indexer)."""
    return kuzu.Connection(db)


def get_async_connection(db: kuzu.Database) -> kuzu.AsyncConnection:
    """Create an async connection (for the MCP server)."""
    return kuzu.AsyncConnection(db)
