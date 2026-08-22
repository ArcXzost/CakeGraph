"""
Cross-stack tools -- questions that span the CakePHP and Laravel graphs.

A legacy PHP estate often runs two applications over one database. In the
codebase this was built against, 644 of 851 physical
tables are referenced from both the CakePHP 2 monolith and the Laravel app.
The shared DbTable node is the only identifier the two stacks agree on, so it
is the join for every question of the form "I am changing this on one side --
what breaks on the other?".

No existing tool could answer that, which is the main reason the graph exists.

Tools: table_consumers, shared_tables, cross_stack_blast_radius, find_table
"""

from __future__ import annotations

import logging
import os
from functools import lru_cache

from phpkg.mcp_server.formatters import format_error, format_response
from phpkg.mcp_server.server import get_server_conn, mcp

logger = logging.getLogger(__name__)

# Labels that can touch a table, grouped by which stack they belong to.
CAKE_TABLE_LABELS = ("Model", "OrmTable")
LARAVEL_TABLE_LABELS = ("LaravelModel", "Repository", "Service")
TABLE_RELS = ("MAPS_TO_TABLE", "READS_TABLE", "WRITES_TABLE")


def _rows(conn, cypher: str, params: dict | None = None) -> list[dict]:
    df = conn.execute(cypher, params or {}).get_as_df()
    return [r.to_dict() for _, r in df.iterrows()]


@lru_cache(maxsize=1)
def _repo_stacks() -> dict[str, str]:
    """
    repo name -> declared stack, from the project's own configuration.

    Read once per process; the repo list only changes when the config does,
    and this is consulted per result row.
    """
    try:
        from phpkg.config import resolve_repos

        from phpkg.config import get_project_root

        root = os.environ.get("PHPKG_PROJECT_ROOT") or str(get_project_root())
        return {r.name: r.stack for r in resolve_repos(root)}
    except Exception as e:  # noqa: BLE001
        logger.debug("could not resolve repo stacks: %s", e)
        return {}


def _stack_of_method(source_key: str) -> str:
    """
    Method is a shared label; the repo prefix on source_key disambiguates.

    Resolved from the repo's *declared* stack rather than its name. The name
    is not a signal: this previously answered "laravel" only when the repo
    name happened to contain that word, which was true of the codebase this
    was built against and false for a Laravel app called `api`, silently
    labelling it CakePHP.
    """
    repo = (source_key or "").split(":", 1)[0]
    stack = _repo_stacks().get(repo, "")
    if stack:
        return "laravel" if stack.startswith("laravel") else "cake"
    # Unknown repo (graph indexed under a config that has since changed):
    # the old heuristic is still better than asserting "cake".
    return "laravel" if "laravel" in repo.lower() else "cake"


@mcp.tool()
def table_consumers(table_name: str, limit: int = 60) -> dict:
    """
    Everything in BOTH stacks that touches a physical database table.

    Use this before changing a table's schema, or a query against it, to see
    which CakePHP models and which Laravel repositories/services are involved.

    Args:
        table_name: Physical table name, e.g. 'orders'.
        limit: Maximum consumers per category.
    """
    conn = get_server_conn()

    exists = _rows(
        conn,
        "MATCH (t:DbTable) WHERE t.name = $n "
        "RETURN t.name AS name, t.referenced_by_cake AS by_cake, "
        "t.referenced_by_laravel AS by_laravel",
        {"n": table_name},
    )
    if not exists:
        return format_error(
            f"No table '{table_name}' in the graph. "
            f"Try find_table('{table_name[:6]}') for near matches."
        )
    info = exists[0]

    # Classes that map to or query the table, per stack.
    mapped: list[dict] = []
    for label in CAKE_TABLE_LABELS + LARAVEL_TABLE_LABELS:
        stack = "cake" if label in CAKE_TABLE_LABELS else "laravel"
        for rel in TABLE_RELS:
            try:
                for r in _rows(
                    conn,
                    f"MATCH (c:{label})-[e:{rel}]->(t:DbTable) WHERE t.name = $n "
                    f"RETURN c.name AS name, c.fqn AS fqn LIMIT {limit}",
                    {"n": table_name},
                ):
                    mapped.append(
                        {
                            "stack": stack,
                            "kind": label,
                            "name": r.get("name", ""),
                            "relation": rel,
                        }
                    )
            except Exception:  # noqa: BLE001,S112
                continue  # endpoint pair not in the schema

    # Methods that read or write it -- attributed to a stack by source_key.
    readers: list[dict] = []
    writers: list[dict] = []
    for rel, bucket in (("READS_TABLE", readers), ("WRITES_TABLE", writers)):
        for r in _rows(
            conn,
            f"MATCH (m:Method)-[e:{rel}]->(t:DbTable) WHERE t.name = $n "
            f"RETURN m.class_name AS cls, m.name AS method, m.file_path AS file, "
            f"m.source_key AS src, e.via AS via, e.confidence AS confidence "
            f"ORDER BY e.confidence DESC LIMIT {limit}",
            {"n": table_name},
        ):
            bucket.append(
                {
                    "stack": _stack_of_method(str(r.get("src", ""))),
                    "class": r.get("cls", ""),
                    "method": r.get("method", ""),
                    "file": r.get("file", ""),
                    "via": r.get("via", ""),
                    "confidence": r.get("confidence", 0),
                }
            )

    is_shared = bool(info.get("by_cake")) and bool(info.get("by_laravel"))
    return format_response(
        {
            "tbl": table_name,
            "shared_across_stacks": is_shared,
            "referenced_by_cake": bool(info.get("by_cake")),
            "referenced_by_laravel": bool(info.get("by_laravel")),
            "mapped_classes": mapped,
            "readers": readers,
            "writers": writers,
            "counts": {
                "mapped": len(mapped),
                "readers": len(readers),
                "writers": len(writers),
            },
            "warning": (
                "This table is fronted by BOTH stacks. A schema or semantics "
                "change must be reviewed on both sides."
            )
            if is_shared
            else "",
        }
    )


@mcp.tool()
def shared_tables(limit: int = 30, min_refs: int = 1) -> dict:
    """
    Tables referenced by BOTH stacks, ranked by how contended they are.

    The top of this list is where a dual-stack change is most likely to break
    something on the other side.

    Args:
        limit: Maximum tables to return.
        min_refs: Minimum total references to include.
    """
    conn = get_server_conn()
    rows = _rows(
        conn,
        "MATCH (x)-[:READS_TABLE|WRITES_TABLE|MAPS_TO_TABLE]->(t:DbTable) "
        "WHERE t.referenced_by_cake AND t.referenced_by_laravel "
        "RETURN t.name AS tbl, count(x) AS refs "
        "ORDER BY refs DESC LIMIT " + str(limit),
    )
    rows = [r for r in rows if int(r.get("refs", 0)) >= min_refs]

    totals = _rows(
        conn,
        "MATCH (t:DbTable) RETURN "
        "count(t) AS total, "
        "count(CASE WHEN t.referenced_by_cake AND t.referenced_by_laravel "
        "THEN 1 END) AS shared",
    )
    return format_response(
        {
            "tables": rows,
            "count": len(rows),
            "totals": totals[0] if totals else {},
        }
    )


@mcp.tool()
def cross_stack_blast_radius(
    symbol_name: str,
    node_type: str = "Repository",
    limit: int = 40,
) -> dict:
    """
    Impact of changing a symbol, following the table join into the OTHER stack.

    Traverses: symbol -> its methods -> tables they read/write -> everything on
    the opposite stack that fronts those tables. This is the question that
    single-stack tools structurally cannot answer.

    Args:
        symbol_name: Class name, e.g. 'OrderRepository' or 'Order'.
        node_type: Label of the symbol (Repository, Service, LaravelModel,
            Model, OrmTable, LaravelController, Controller).
        limit: Maximum results per section.
    """
    conn = get_server_conn()

    found = _rows(
        conn,
        f"MATCH (n:{node_type}) WHERE n.name = $n OR n.fqn = $n "
        f"RETURN n.node_id AS id, n.name AS name LIMIT 1",
        {"n": symbol_name},
    )
    if not found:
        return format_error(f"No {node_type} named '{symbol_name}'")

    origin_stack = "laravel" if node_type in (
        "LaravelModel", "Repository", "Service", "LaravelController",
        "ServiceProvider", "FormRequest", "Observer",
    ) else "cake"

    # Tables this symbol's methods touch (plus its own mapping, if a model).
    tables: dict[str, dict] = {}
    for rel in ("READS_TABLE", "WRITES_TABLE"):
        for r in _rows(
            conn,
            f"MATCH (n:{node_type})-[:HAS_METHOD]->(m:Method)-[e:{rel}]->(t:DbTable) "
            f"WHERE n.name = $n "
            f"RETURN DISTINCT t.name AS tbl, e.via AS via LIMIT {limit * 3}",
            {"n": symbol_name},
        ):
            name = str(r.get("tbl", ""))
            entry = tables.setdefault(name, {"tbl": name, "reads": False, "writes": False})
            entry["writes" if rel == "WRITES_TABLE" else "reads"] = True
    try:
        for r in _rows(
            conn,
            f"MATCH (n:{node_type})-[:MAPS_TO_TABLE]->(t:DbTable) WHERE n.name = $n "
            f"RETURN t.name AS tbl",
            {"n": symbol_name},
        ):
            name = str(r.get("tbl", ""))
            tables.setdefault(name, {"tbl": name, "reads": True, "writes": False})
    except Exception:  # noqa: BLE001
        pass

    if not tables:
        return format_response(
            {
                "target": symbol_name,
                "node_type": node_type,
                "origin_stack": origin_stack,
                "tables_touched": [],
                "other_stack_impact": [],
                "risk": "LOW",
                "note": "No table access found, so no cross-stack path exists.",
            }
        )

    table_names = list(tables)
    other_labels = (
        CAKE_TABLE_LABELS if origin_stack == "laravel" else LARAVEL_TABLE_LABELS
    )

    impact: list[dict] = []
    for label in other_labels:
        for rel in TABLE_RELS:
            try:
                for r in _rows(
                    conn,
                    f"MATCH (c:{label})-[:{rel}]->(t:DbTable) "
                    f"WHERE list_contains($names, t.name) "
                    f"RETURN DISTINCT c.name AS name, t.name AS tbl LIMIT {limit}",
                    {"names": table_names},
                ):
                    impact.append(
                        {
                            "kind": label,
                            "name": r.get("name", ""),
                            "via_table": r.get("tbl", ""),
                        }
                    )
            except Exception:  # noqa: BLE001,S112
                continue

    # Methods on the other stack too.
    other_repo_is_laravel = origin_stack == "cake"
    for r in _rows(
        conn,
        "MATCH (m:Method)-[:READS_TABLE|WRITES_TABLE]->(t:DbTable) "
        "WHERE list_contains($names, t.name) "
        "RETURN DISTINCT m.class_name AS cls, m.name AS method, "
        "m.source_key AS src, t.name AS tbl LIMIT " + str(limit * 2),
        {"names": table_names},
    ):
        stack = _stack_of_method(str(r.get("src", "")))
        if (stack == "laravel") == other_repo_is_laravel:
            impact.append(
                {
                    "kind": "Method",
                    "name": f"{r.get('cls','')}::{r.get('method','')}",
                    "via_table": r.get("tbl", ""),
                }
            )

    writes = [t for t in tables.values() if t["writes"]]
    total = len(impact)
    risk = "LOW" if total == 0 else "MEDIUM" if total <= 10 else "HIGH"
    if writes and total:
        risk = "HIGH"

    return format_response(
        {
            "target": symbol_name,
            "node_type": node_type,
            "origin_stack": origin_stack,
            "tables_touched": list(tables.values()),
            "tables_written": [t["tbl"] for t in writes],
            "other_stack_impact": impact[:limit],
            "other_stack_impact_count": total,
            "risk": risk,
            "note": (
                f"{len(writes)} of these tables are WRITTEN by {symbol_name}; "
                f"{total} symbols on the {'cake' if other_repo_is_laravel is False else 'laravel'} "
                f"side front the same tables."
            )
            if writes
            else "",
        }
    )


@mcp.tool()
def find_table(pattern: str, limit: int = 30) -> dict:
    """
    Search physical database tables by substring.

    Args:
        pattern: Substring to match against table names.
        limit: Maximum results.
    """
    conn = get_server_conn()
    rows = _rows(
        conn,
        "MATCH (t:DbTable) WHERE t.name CONTAINS $p "
        "RETURN t.name AS tbl, t.referenced_by_cake AS by_cake, "
        "t.referenced_by_laravel AS by_laravel "
        "ORDER BY t.name LIMIT " + str(limit),
        {"p": pattern},
    )
    return format_response({"tables": rows, "count": len(rows), "pattern": pattern})
