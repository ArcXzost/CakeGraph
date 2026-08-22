"""
Graph Writer — writes extracted nodes and edges to KuzuDB.

Uses MERGE for upserts, batches transactions for performance,
and generates stable node IDs via xxhash64.
"""

from __future__ import annotations

import logging
from typing import Any

import kuzu
import orjson as json

from cake_kg.db.queries import merge_edge, merge_node
from cake_kg.models.edges import GraphEdge
from cake_kg.models.nodes import GraphNode

logger = logging.getLogger(__name__)


class GraphWriter:
    """
    Writes extracted graph data to KuzuDB.

    Usage:
        writer = GraphWriter(conn)
        writer.write_nodes(nodes)
        writer.write_edges(edges)
    """

    def __init__(self, conn: kuzu.Connection):
        self.conn = conn
        self._write_count = 0

    def write_nodes(self, nodes: list[Any]) -> int:
        """
        Write a batch of nodes to KuzuDB using MERGE.

        Returns the number of nodes written.
        """
        count = 0
        for node in nodes:
            try:
                props = self._node_to_props(node)
                if not props.get("node_id"):
                    continue

                merge_node(
                    self.conn,
                    node.node_type,
                    props["node_id"],
                    props,
                )
                count += 1
            except Exception as e:
                logger.warning(
                    "Failed to write node %s (%s): %s",
                    getattr(node, "node_id", "?"),
                    getattr(node, "node_type", "?"),
                    e,
                )
        self._write_count += count
        return count

    def write_edges(self, edges: list[Any]) -> int:
        """
        Write a batch of edges to KuzuDB using MERGE.

        Returns the number of edges written.
        """
        count = 0
        for edge in edges:
            try:
                if not edge.from_id or not edge.to_id:
                    continue

                props = self._edge_to_props(edge)
                # Remove from_id, to_id, edge_type from properties
                props.pop("from_id", None)
                props.pop("to_id", None)
                props.pop("edge_type", None)

                # For polymorphic edges, we need to determine types
                # from the node_id prefix or use a generic approach
                self.conn.execute(
                    f"MATCH (a {{node_id: $from_id}}), (b {{node_id: $to_id}}) "
                    f"MERGE (a)-[r:{edge.edge_type}]->(b)"
                    + (
                        " SET " + ", ".join(f"r.{k} = ${k}" for k in props)
                        if props
                        else ""
                    ),
                    {"from_id": edge.from_id, "to_id": edge.to_id, **props},
                )
                count += 1
            except Exception as e:
                logger.debug(
                    "Failed to write edge %s (%s->%s): %s",
                    edge.edge_type,
                    edge.from_id[:8] if edge.from_id else "?",
                    edge.to_id[:8] if edge.to_id else "?",
                    e,
                )
        self._write_count += count
        return count

    @property
    def total_writes(self) -> int:
        return self._write_count

    def _node_to_props(self, node: Any) -> dict[str, Any]:
        """Convert a Pydantic node model to a flat dict for Kuzu."""
        data = node.model_dump()
        # Remove internal fields
        data.pop("node_type", None)
        # Serialize complex types to JSON strings
        for k, v in data.items():
            if isinstance(v, dict):
                data[k] = json.dumps(v).decode("utf-8")
        return data

    def _edge_to_props(self, edge: Any) -> dict[str, Any]:
        """Convert a Pydantic edge model to a flat dict for Kuzu."""
        data = edge.model_dump()
        # Serialize complex types
        for k, v in data.items():
            if isinstance(v, dict):
                data[k] = json.dumps(v).decode("utf-8")
        return data
