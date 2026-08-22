"""
Community Detection — Leiden clustering via graspologic.

Builds a NetworkX graph from KuzuDB edges, runs Leiden community
detection, and writes Community nodes + IN_COMMUNITY edges back to Kuzu.
"""

from __future__ import annotations

import logging
from typing import Any

import kuzu
import networkx as nx
from graspologic.partition import leiden

from cake_kg.db.queries import merge_node, merge_edge, get_node_count
from cake_kg.models.nodes import make_node_id, CommunityNode

logger = logging.getLogger(__name__)


def build_networkx_graph(conn: kuzu.Connection) -> nx.Graph:
    """
    Build a NetworkX undirected graph from KuzuDB relationships.

    Includes edges from: HAS_ACTION, HAS_METHOD, FETCHES_TABLE,
    HAS_ASSOCIATION, USES_BEHAVIOR, USES_COMPONENT, CALLS_METHOD,
    RENDERS_TEMPLATE, DISPATCHES_EVENT, LISTENS_TO_EVENT.
    """
    G = nx.Graph()

    # Relationship types to include in community analysis
    rel_types = [
        "HAS_ACTION", "HAS_METHOD", "FETCHES_TABLE",
        "HAS_ASSOCIATION", "USES_BEHAVIOR", "USES_COMPONENT",
        "CALLS_METHOD", "RENDERS_TEMPLATE",
        "DISPATCHES_EVENT", "LISTENS_TO_EVENT",
        "EXTENDS", "HANDLES_ROUTE",
    ]

    for rel_type in rel_types:
        try:
            result = conn.execute(
                f"MATCH (a)-[:{rel_type}]->(b) "
                f"RETURN a.node_id AS src, b.node_id AS dst"
            )
            df = result.get_as_df()
            for _, row in df.iterrows():
                G.add_edge(row["src"], row["dst"])
        except Exception as e:
            logger.debug("Skipping rel type %s: %s", rel_type, e)

    logger.info(
        "Built NetworkX graph with %d nodes and %d edges",
        G.number_of_nodes(),
        G.number_of_edges(),
    )
    return G


def run_community_detection(
    conn: kuzu.Connection,
    trials: int = 5,
    random_seed: int = 42,
) -> dict[str, int]:
    """
    Run Leiden community detection and write results to KuzuDB.

    Returns:
        dict mapping node_id → community_id
    """
    G = build_networkx_graph(conn)

    if G.number_of_nodes() == 0:
        logger.warning("Empty graph — skipping community detection")
        return {}

    # Run Leiden algorithm
    logger.info(
        "Running Leiden community detection (trials=%d)...", trials
    )
    partition = leiden(G, random_seed=random_seed, trials=trials)

    # Count members per community
    community_members: dict[int, list[str]] = {}
    for node_id, comm_id in partition.items():
        community_members.setdefault(comm_id, []).append(node_id)

    logger.info(
        "Found %d communities across %d nodes",
        len(community_members),
        len(partition),
    )

    # Write Community nodes
    for comm_id, members in community_members.items():
        community = CommunityNode(
            community_id=comm_id,
            label=f"Community {comm_id}",
            member_count=len(members),
        )
        community.compute_id(f"community:{comm_id}")

        merge_node(
            conn,
            "Community",
            community.node_id,
            community.model_dump(exclude={"node_type"}),
        )

        # Write IN_COMMUNITY edges
        for member_id in members:
            try:
                conn.execute(
                    "MATCH (a {node_id: $member_id}) "
                    "MATCH (c:Community {node_id: $comm_id}) "
                    "MERGE (a)-[:IN_COMMUNITY]->(c)",
                    {
                        "member_id": member_id,
                        "comm_id": community.node_id,
                    },
                )
            except Exception:
                pass  # node type doesn't participate in IN_COMMUNITY

    return partition
