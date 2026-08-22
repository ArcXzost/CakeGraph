"""
Graph Writer -- writes extracted nodes and edges to KuzuDB.

Buffers by table and flushes with UNWIND, which is what makes indexing this
size of codebase viable. Measured on Kuzu 0.11.3 for 5,000 nodes:

    per-row MERGE, autocommit   58.27 s   (86 writes/s)
    per-row MERGE, one txn       1.01 s   (58x)
    UNWIND batches of 1000       0.15 s   (389x)

and for 2,000 edges: 23.89 s per-row vs 0.14 s batched (171x). The cost was
never the query plan -- it was one commit/fsync per statement.

Also owns deletion. MERGE can only ever add, so without an explicit purge a
renamed or deleted symbol lives in the graph forever.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any, Iterable

import kuzu
import orjson as json

from phpkg.db.schema import SHARED_NODE_LABELS

logger = logging.getLogger(__name__)

# Batch size for UNWIND flushes. 1000 measured well; larger batches gain
# little and grow peak memory.
BATCH_SIZE = 1000

# Node labels that are shared or derived rather than owned by a single file.
# Purging a file must not remove these -- a DbTable is referenced by hundreds
# of files across both stacks.
NON_FILE_OWNED_LABELS = SHARED_NODE_LABELS


class GraphWriter:
    """
    Writes extracted graph data to KuzuDB.

    Usage:
        writer = GraphWriter(conn)
        writer.write_nodes(nodes, source_key="myapp:app/Model/User.php")
        writer.write_edges(edges)
        writer.flush()          # required -- buffered writes are not automatic
    """

    def __init__(self, conn: kuzu.Connection, batch_size: int = BATCH_SIZE):
        self.conn = conn
        self.batch_size = batch_size
        # label -> list of prop dicts
        self._node_buf: dict[str, list[dict[str, Any]]] = defaultdict(list)
        # (rel_type, from_label, to_label) -> list of {from_id, to_id, **props}
        self._edge_buf: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
        self._node_writes = 0
        self._edge_writes = 0
        self._dropped_edges = 0
        # node_id -> label, learned from nodes we write. Lets us emit edges
        # against concrete labels instead of a label-free MATCH.
        self._label_of: dict[str, str] = {}

    # -- public API --------------------------------------------------------
    def write_nodes(self, nodes: Iterable[Any], source_key: str = "") -> int:
        """Buffer a batch of nodes. Returns the number buffered."""
        count = 0
        for node in nodes:
            try:
                label = getattr(node, "node_type", "")
                props = self._node_to_props(node)
                node_id = props.get("node_id")
                if not label or not node_id:
                    continue
                if label not in NON_FILE_OWNED_LABELS:
                    props["source_key"] = source_key
                self._label_of[node_id] = label
                self._node_buf[label].append(props)
                count += 1
            except Exception as e:  # noqa: BLE001
                logger.warning(
                    "Failed to buffer node %s (%s): %s",
                    getattr(node, "node_id", "?"),
                    getattr(node, "node_type", "?"),
                    e,
                )
        if count:
            self._maybe_flush_nodes()
        return count

    def write_edges(self, edges: Iterable[Any]) -> int:
        """
        Buffer a batch of edges.

        Edges whose endpoint labels are unknown are deferred to flush time,
        where they are resolved against the labels already written.
        """
        count = 0
        for edge in edges:
            try:
                if not edge.from_id or not edge.to_id:
                    continue
                props = self._edge_to_props(edge)
                props.pop("from_id", None)
                props.pop("to_id", None)
                props.pop("edge_type", None)

                from_label = getattr(edge, "from_label", "") or self._label_of.get(edge.from_id, "")
                to_label = getattr(edge, "to_label", "") or self._label_of.get(edge.to_id, "")

                self._edge_buf[(edge.edge_type, from_label, to_label)].append(
                    {"from_id": edge.from_id, "to_id": edge.to_id, **props}
                )
                count += 1
            except Exception as e:  # noqa: BLE001
                logger.debug("Failed to buffer edge %s: %s", getattr(edge, "edge_type", "?"), e)
        return count

    def flush(self) -> None:
        """Write everything still buffered. Nodes first, then edges."""
        self._flush_nodes(force=True)
        self._flush_edges()

    def delete_by_file_keys(self, keys: list[str]) -> int:
        """
        Remove every file-owned node whose source_key is in `keys`.

        DETACH DELETE drops the node's relationships too, so a renamed method
        or a deleted class leaves nothing behind. Shared nodes (DbTable,
        Module, ...) are never touched.
        """
        if not keys:
            return 0

        from phpkg.db.schema import NODE_TABLE_NAMES

        self.flush()
        removed = 0
        for label in NODE_TABLE_NAMES:
            if label in NON_FILE_OWNED_LABELS:
                continue
            try:
                df = self.conn.execute(
                    f"MATCH (n:{label}) WHERE list_contains($keys, n.source_key) "
                    f"RETURN count(n) AS c",
                    {"keys": keys},
                ).get_as_df()
                n = int(df.iloc[0]["c"]) if not df.empty else 0
                if n:
                    self.conn.execute(
                        f"MATCH (n:{label}) WHERE list_contains($keys, n.source_key) "
                        f"DETACH DELETE n",
                        {"keys": keys},
                    )
                    removed += n
            except Exception as e:  # noqa: BLE001
                logger.debug("purge skipped for %s: %s", label, e)
        return removed

    @property
    def total_writes(self) -> int:
        return self._node_writes + self._edge_writes

    @property
    def stats(self) -> dict[str, int]:
        return {
            "nodes": self._node_writes,
            "edges": self._edge_writes,
            "dropped_edges": self._dropped_edges,
        }

    # -- flushing ----------------------------------------------------------
    def _maybe_flush_nodes(self) -> None:
        if sum(len(v) for v in self._node_buf.values()) >= self.batch_size:
            self._flush_nodes(force=True)

    def _flush_nodes(self, force: bool = False) -> None:
        for label, rows in list(self._node_buf.items()):
            if not rows:
                continue
            if not force and len(rows) < self.batch_size:
                continue
            for chunk in _chunks(rows, self.batch_size):
                self._merge_nodes(label, chunk)
            self._node_buf[label] = []

    def _merge_nodes(self, label: str, rows: list[dict[str, Any]]) -> None:
        """One UNWIND MERGE per (label, property-shape) group."""
        # De-duplicate by node_id first. Kuzu's MERGE does not observe rows
        # created earlier in the *same* UNWIND, so three rows sharing a
        # node_id silently produce three nodes with the same primary key.
        # Shared nodes (DbTable, Module, Facade) are emitted once per
        # referencing method, so this happens constantly.
        deduped: dict[str, dict[str, Any]] = {}
        for r in rows:
            nid = r.get("node_id")
            if nid is None:
                continue
            prev = deduped.get(nid)
            if prev is None:
                deduped[nid] = r
            else:
                # Keep the richest version -- later rows may carry more fields.
                merged = {**prev}
                merged.update({k: v for k, v in r.items() if v not in (None, "", [])})
                deduped[nid] = merged
        rows = list(deduped.values())

        by_shape: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            by_shape[tuple(sorted(r.keys()))].append(r)

        for shape, group in by_shape.items():
            setters = ", ".join(f"n.{k} = row.{k}" for k in shape if k != "node_id")
            query = (
                f"UNWIND $rows AS row "
                f"MERGE (n:{label} {{node_id: row.node_id}})"
                + (f" SET {setters}" if setters else "")
            )
            try:
                self.conn.execute(query, {"rows": group})
                self._node_writes += len(group)
            except Exception as e:  # noqa: BLE001
                logger.warning(
                    "Batch node write failed for %s (%d rows): %s -- retrying per row",
                    label, len(group), e,
                )
                self._merge_nodes_individually(label, group, setters)

    def _merge_nodes_individually(
        self, label: str, rows: list[dict[str, Any]], setters: str
    ) -> None:
        """Fallback so one bad row cannot lose a whole batch."""
        for row in rows:
            try:
                self.conn.execute(
                    f"MERGE (n:{label} {{node_id: $node_id}})"
                    + (f" SET {setters.replace('row.', '$')}" if setters else ""),
                    row,
                )
                self._node_writes += 1
            except Exception as e:  # noqa: BLE001
                logger.warning("node %s:%s failed: %s", label, row.get("node_id"), e)

    def _flush_edges(self) -> None:
        for (rel_type, from_label, to_label), rows in list(self._edge_buf.items()):
            if not rows:
                continue
            # Resolve any endpoint labels we did not know at buffer time.
            resolved: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
            for r in rows:
                fl = from_label or self._lookup_label(r["from_id"])
                tl = to_label or self._lookup_label(r["to_id"])
                if not fl or not tl:
                    # Endpoint was never written -- e.g. an edge to a Helper
                    # that lives in a directory we exclude. Counted, not hidden.
                    self._dropped_edges += 1
                    continue
                resolved[(fl, tl)].append(r)

            for (fl, tl), group in resolved.items():
                for chunk in _chunks(group, self.batch_size):
                    self._merge_edges(rel_type, fl, tl, chunk)
            self._edge_buf[(rel_type, from_label, to_label)] = []

    def _merge_edges(
        self, rel_type: str, from_label: str, to_label: str, rows: list[dict[str, Any]]
    ) -> None:
        prop_keys = [k for k in rows[0].keys() if k not in ("from_id", "to_id")]
        setters = ", ".join(f"e.{k} = row.{k}" for k in prop_keys)
        query = (
            f"UNWIND $rows AS row "
            f"MATCH (a:{from_label} {{node_id: row.from_id}}), "
            f"(b:{to_label} {{node_id: row.to_id}}) "
            f"MERGE (a)-[e:{rel_type}]->(b)"
            + (f" SET {setters}" if setters else "")
        )
        try:
            self.conn.execute(query, {"rows": rows})
            self._edge_writes += len(rows)
        except Exception as e:  # noqa: BLE001
            # A missing endpoint pair in the schema is a real bug worth seeing,
            # not a debug-level shrug.
            logger.warning(
                "Batch edge write failed %s (%s->%s, %d rows): %s",
                rel_type, from_label, to_label, len(rows), e,
            )
            self._dropped_edges += len(rows)

    def _lookup_label(self, node_id: str) -> str:
        """Find an already-persisted node's label. Cached."""
        if node_id in self._label_of:
            return self._label_of[node_id]
        from phpkg.db.schema import NODE_TABLE_NAMES

        for label in NODE_TABLE_NAMES:
            try:
                df = self.conn.execute(
                    f"MATCH (n:{label} {{node_id: $id}}) RETURN n.node_id LIMIT 1",
                    {"id": node_id},
                ).get_as_df()
                if not df.empty:
                    self._label_of[node_id] = label
                    return label
            except Exception:  # noqa: BLE001,S112
                continue
        return ""

    # -- serialization -----------------------------------------------------
    def _node_to_props(self, node: Any) -> dict[str, Any]:
        """Convert a Pydantic node model to a flat dict for Kuzu."""
        data = node.model_dump()
        data.pop("node_type", None)
        for k, v in list(data.items()):
            if isinstance(v, dict):
                data[k] = json.dumps(v).decode("utf-8")
        return data

    def _edge_to_props(self, edge: Any) -> dict[str, Any]:
        """Convert a Pydantic edge model to a flat dict for Kuzu."""
        data = edge.model_dump()
        data.pop("from_label", None)
        data.pop("to_label", None)
        for k, v in list(data.items()):
            if isinstance(v, dict):
                data[k] = json.dumps(v).decode("utf-8")
        return data


def _chunks(rows: list[Any], size: int):
    for i in range(0, len(rows), size):
        yield rows[i : i + size]
