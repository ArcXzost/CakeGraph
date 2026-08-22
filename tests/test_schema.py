"""
Schema integrity tests.

These exist because the original hand-written DDL used `FROM A | B TO C`,
which Kuzu rejects with a *parser* error, and init_schema swallowed it as
"already exists". 11 of 26 relationship tables silently never existed and a
full 16-minute index reported success while writing edges into the void.

Run: .venv/bin/python -m pytest tests/test_schema.py -q
  or .venv/bin/python tests/test_schema.py
"""

from __future__ import annotations

import os
import tempfile

import kuzu
import pytest

from phpkg.db.schema import (
    NODE_TABLE_NAMES,
    REL_SPECS,
    REL_TABLE_NAMES,
    REL_TABLES,
    SchemaError,
    init_schema,
    verify_schema,
)


@pytest.fixture(scope="module")
def conn() -> kuzu.Connection:
    d = tempfile.mkdtemp()
    db = kuzu.Database(os.path.join(d, "schema_test.db"), buffer_pool_size=256_000_000)
    c = kuzu.Connection(db)
    init_schema(c)
    return c


# ---------------------------------------------------------------------------
# DDL shape
# ---------------------------------------------------------------------------
def test_no_multi_label_endpoint_syntax():
    """`FROM A | B TO C` is a Kuzu parser error. It must never be generated."""
    offenders = [d for d in REL_TABLES if "|" in d]
    assert not offenders, f"multi-label endpoint syntax in: {offenders}"


def test_every_rel_spec_has_endpoints():
    empty = [name for name, pairs, _ in REL_SPECS if not pairs]
    assert not empty, f"relationships declared with no endpoint pairs: {empty}"


def test_rel_names_unique():
    dupes = {n for n in REL_TABLE_NAMES if REL_TABLE_NAMES.count(n) > 1}
    assert not dupes, f"duplicate relationship names: {dupes}"


def test_node_names_unique():
    dupes = {n for n in NODE_TABLE_NAMES if NODE_TABLE_NAMES.count(n) > 1}
    assert not dupes, f"duplicate node table names: {dupes}"


# ---------------------------------------------------------------------------
# The regression that mattered: every declared table must actually exist
# ---------------------------------------------------------------------------
def test_all_declared_tables_exist(conn):
    missing = verify_schema(conn)
    assert not missing["missing_nodes"], f"missing node tables: {missing['missing_nodes']}"
    assert not missing["missing_rels"], f"missing rel tables: {missing['missing_rels']}"


def test_every_rel_table_is_queryable(conn):
    """
    A rel table that does not exist raises "Table X does not exist" on MATCH.
    Counting each one proves the whole schema is traversable, not just present
    in show_tables().
    """
    broken = {}
    for name in REL_TABLE_NAMES:
        try:
            conn.execute(f"MATCH ()-[r:{name}]->() RETURN count(r)").get_as_df()
        except Exception as e:  # noqa: BLE001
            broken[name] = str(e)[:120]
    assert not broken, f"rel tables not queryable: {broken}"


def test_init_schema_is_idempotent(conn):
    before = verify_schema(conn)
    init_schema(conn)
    assert verify_schema(conn) == before


def test_init_schema_fails_loudly_on_bad_ddl(conn):
    """A DDL error must raise, not be swallowed as 'already exists'."""
    from phpkg.db import schema as S

    original = S.REL_TABLES
    S.REL_TABLES = [
        "CREATE REL TABLE IF NOT EXISTS BROKEN_REL (FROM Method | Model TO Method, MANY_MANY)"
    ]
    try:
        with pytest.raises(SchemaError):
            S.init_schema(conn)
    finally:
        S.REL_TABLES = original


# ---------------------------------------------------------------------------
# Cross-stack shape: the tables that make the two graphs joinable
# ---------------------------------------------------------------------------
def test_cross_stack_tables_present(conn):
    for name in ("DbTable", "LaravelController", "LaravelModel", "Repository",
                 "Service", "RouteFile", "LaravelRoute", "Module"):
        assert name in NODE_TABLE_NAMES, f"{name} not declared"


def test_dbtable_reachable_from_both_stacks(conn):
    """
    READS_TABLE / MAPS_TO_TABLE must accept endpoints from CakePHP *and*
    Laravel labels -- that is the whole point of the shared DbTable node.
    """
    conn.execute("MERGE (t:DbTable {node_id:'tbl:orders', name:'orders'})")
    conn.execute("MERGE (m:Model {node_id:'cake:Order', name:'Order'})")
    conn.execute("MERGE (lm:LaravelModel {node_id:'lar:Order', name:'Order'})")
    conn.execute("MERGE (r:Repository {node_id:'lar:OrderRepository', name:'OrderRepository'})")

    conn.execute(
        "MATCH (m:Model {node_id:'cake:Order'}), (t:DbTable {node_id:'tbl:orders'}) "
        "MERGE (m)-[e:MAPS_TO_TABLE]->(t) SET e.source='useTable'"
    )
    conn.execute(
        "MATCH (m:LaravelModel {node_id:'lar:Order'}), (t:DbTable {node_id:'tbl:orders'}) "
        "MERGE (m)-[e:MAPS_TO_TABLE]->(t) SET e.source='$table'"
    )
    conn.execute(
        "MATCH (r:Repository {node_id:'lar:OrderRepository'}), (t:DbTable {node_id:'tbl:orders'}) "
        "MERGE (r)-[e:READS_TABLE]->(t) SET e.confidence=1.0, e.via='DB::table'"
    )

    n = conn.execute(
        "MATCH (x)-[:MAPS_TO_TABLE]->(t:DbTable {name:'orders'}) RETURN count(x) AS c"
    ).get_as_df().iloc[0]["c"]
    assert n == 2, f"expected both stacks mapped to 'orders', got {n}"

    n = conn.execute(
        "MATCH (x)-[:READS_TABLE]->(t:DbTable {name:'orders'}) RETURN count(x) AS c"
    ).get_as_df().iloc[0]["c"]
    assert n == 1


def test_label_function_is_label_not_type(conn):
    """
    The MCP tools used `type(r)`, which Kuzu does not have -- it silently
    broke blast_radius/get_data_flow and hard-errored get_dependencies.
    """
    conn.execute("MERGE (t:DbTable {node_id:'tbl:x', name:'x'})")
    conn.execute("MERGE (m:Model {node_id:'cake:X', name:'X'})")
    conn.execute(
        "MATCH (m:Model {node_id:'cake:X'}), (t:DbTable {node_id:'tbl:x'}) "
        "MERGE (m)-[e:MAPS_TO_TABLE]->(t)"
    )
    df = conn.execute(
        "MATCH ()-[r:MAPS_TO_TABLE]->() RETURN label(r) AS l LIMIT 1"
    ).get_as_df()
    assert df.iloc[0]["l"] == "MAPS_TO_TABLE"

    with pytest.raises(Exception):
        conn.execute("MATCH ()-[r:MAPS_TO_TABLE]->() RETURN type(r) AS t LIMIT 1").get_as_df()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
