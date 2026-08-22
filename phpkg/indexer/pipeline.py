"""
The indexing pipeline, extracted so `index` and `watch` share one implementation.

`watch` used to carry its own, much older copy of this logic: a raw
`get_db(db_path)` (no generation store, so it fights a live MCP server for the
lock), `extract_file(...)` called directly with no repo/context routing (so
Laravel files were never handled and CakePHP calls/table-bindings were never
resolved), a writer that was never `.flush()`-ed (so buffered rows could sit
unwritten indefinitely), and no FTS drop/rebuild or DbTable finalization. It
had drifted out of sync with everything built for `index` since.

Rather than patch that copy in place, `watch` now just calls `run_index()`
repeatedly on a debounce timer -- so every fix applied to indexing (schema,
multi-repo dispatch, CALLS_METHOD, generation store, ...) applies to watch mode
automatically, with no second implementation to keep correct.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

_VERSION_FILE = "extractor_version.json"


def _stored_extractor_version(store_root: Path) -> int:
    p = store_root / _VERSION_FILE
    if not p.exists():
        return 0
    try:
        return int(json.loads(p.read_text()).get("version", 0))
    except (OSError, ValueError, json.JSONDecodeError):
        return 0


def _write_extractor_version(store_root: Path, version: int) -> None:
    (store_root / _VERSION_FILE).write_text(json.dumps({"version": version}))


class _NullProgress:
    """No-op stand-in for rich.progress.Progress, used in quiet mode."""

    def add_task(self, *a, **kw):
        return 0

    def update(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def run_index(
    project_root: str,
    force: bool = False,
    embeddings: bool = False,
    nvidia_api_key: str | None = None,
    no_community: bool = False,
    quiet: bool = False,
    log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """
    Index a project into the knowledge graph, returning summary stats.

    This is the full pipeline: schema, walk, purge-stale, resolver contexts,
    extract+write, DbTable finalization, FTS rebuild, community detection,
    BM25, optional embeddings, then generation promotion.

    Args:
        project_root: Project root directory.
        force: Force a full re-index instead of incremental.
        embeddings: Generate semantic embeddings (requires nvidia_api_key).
        nvidia_api_key: NVIDIA NIM API key.
        no_community: Skip community detection.
        quiet: Suppress the rich progress bar and most log lines -- used by
            `watch`, which calls this repeatedly and would otherwise flood the
            terminal with a fresh progress bar per debounce firing.
        log: Called with each log line. Defaults to a plain print. Always
            called for the final summary and any warnings, regardless of
            `quiet`.

    Returns:
        {"changed": bool, "files_indexed": int, "purged": int, "nodes": int,
         "edges": int, "generation": int, "dropped_edges": int}
    """
    from phpkg.config import RepoRouter, get_config, get_db_path
    from phpkg.db.connection import get_connection, get_db
    from phpkg.db.generations import store_for_db_path
    from phpkg.db.queries import finalize_db_tables, get_all_edge_counts, get_all_node_counts
    from phpkg.db.schema import build_fts_indexes, drop_fts_indexes, init_schema
    from phpkg.indexer.dispatch import build_contexts, extract_for_stack
    from phpkg.indexer.graph_writer import GraphWriter
    from phpkg.indexer.resolver.plugins import detect_cake_version
    from phpkg.indexer.walker import FileWalker, HashStore

    _log = log or print

    def verbose(msg: str) -> None:
        if not quiet:
            _log(msg)

    project_root = str(Path(project_root).resolve())
    db_path = get_db_path(project_root)
    cake_version = detect_cake_version(project_root)

    # Index into a fresh generation rather than the live database file. Kuzu
    # takes an exclusive cross-process lock even read-only, so writing where
    # the MCP server (or another watch process) is reading is impossible.
    store = store_for_db_path(db_path)
    store.adopt_legacy(db_path)

    from phpkg.indexer.version import EXTRACTOR_VERSION

    stored_version = _stored_extractor_version(store.root)
    if stored_version != EXTRACTOR_VERSION:
        # The extraction *logic* changed since this graph was built. Hash-based
        # incremental detection has no way to see that -- it only notices when
        # a source file's content changes -- so without this a fix to the
        # extractor silently applies to only the files that happen to change
        # on their own next time, and stays inert on everything else until
        # someone remembers to pass --force.
        if stored_version:
            verbose(
                f"extractor version changed ({stored_version} -> {EXTRACTOR_VERSION}), "
                "forcing full reindex"
            )
        force = True

    generation = store.allocate(seed_from_current=not force)

    verbose(f"phpkg indexer -- building {generation.name}")

    db = get_db(str(generation.path), buffer_pool_size=2_000_000_000)
    conn = get_connection(db)

    progress_cls = _NullProgress
    if not quiet:
        from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn

        def progress_cls():
            return Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
            )

    with progress_cls() as progress:
        task = progress.add_task("Creating schema...", total=1)
        init_schema(conn)
        progress.update(task, completed=1)

        hash_store_path = store.root / "hashes.json"
        hash_store = HashStore(hash_store_path)
        if force:
            hash_store.clear()

        router = RepoRouter.for_project(project_root)
        for repo in router.repos:
            verbose(f"  repo {repo.name} ({repo.stack}) -> {repo.abs_root}")

        walker = FileWalker(project_root, hash_store, router=router, force=force)
        task = progress.add_task("Scanning files...", total=1)
        new_items, changed_items, deleted_keys = walker.walk()
        progress.update(task, completed=1)

        items_to_process = new_items + changed_items
        verbose(
            f"  {len(new_items)} new, {len(changed_items)} changed, "
            f"{len(deleted_keys)} deleted"
        )

        writer = GraphWriter(conn)

        # Kuzu 0.11.3 SIGBUSes on a batched UNWIND MERGE over an FTS-indexed
        # column; drop the indexes for the load, rebuild after.
        drop_fts_indexes(conn)

        stale_keys = deleted_keys + [i.key for i in changed_items]
        purged = 0
        if stale_keys:
            purged = writer.delete_by_file_keys(stale_keys)
            verbose(f"  purged {purged} stale nodes")

        if not items_to_process:
            hash_store.save()
            build_fts_indexes(conn)
            node_counts = get_all_node_counts(conn)
            edge_counts = get_all_edge_counts(conn)
            total_nodes, total_edges = sum(node_counts.values()), sum(edge_counts.values())
            del conn, db
            store.promote(
                generation,
                {
                    "note": "deletions only" if purged else "no changes",
                    "unchanged": True, "purged": purged,
                    "nodes": total_nodes, "edges": total_edges,
                },
            )
            removed = store.gc(get_config().database.keep_generations)
            _write_extractor_version(store.root, EXTRACTOR_VERSION)
            if purged:
                # A pure deletion still needs a promoted generation -- the
                # purge happened in `generation`, so "no changes" would be
                # wrong and a live server would keep serving stale nodes.
                _log(
                    f"phpkg: purged {purged} stale nodes (no new/changed files) "
                    f"-> promoted {generation.name}"
                    + (f", gc'd {', '.join(removed)}" if removed else "")
                )
            else:
                _log("phpkg: up to date, no changes.")
            return {
                "changed": purged > 0, "files_indexed": 0, "purged": purged,
                "nodes": total_nodes, "edges": total_edges,
                "generation": generation.number, "dropped_edges": 0,
            }

        task = progress.add_task("Building resolver contexts...", total=1)
        contexts = build_contexts(items_to_process, router)
        progress.update(task, completed=1)
        for name, rctx in contexts.items():
            summary = rctx.summary
            bits = [f"{summary['classes']} classes"]
            for key, lbl in (
                ("route_files_registered", "route files"),
                ("model_tables", "model tables"),
                ("methods", "methods"),
                ("models_with_associations", "models w/ assoc"),
                ("controllers_with_model_bindings", "ctrls w/ bindings"),
            ):
                if key in summary:
                    bits.append(f"{summary[key]} {lbl}")
            verbose(f"  {name}: " + ", ".join(bits))

        failures: list[str] = []
        total_items = len(items_to_process)
        task = progress.add_task("Indexing files...", total=total_items)
        for item in items_to_process:
            try:
                result = extract_for_stack(
                    item, project_root=project_root, cake_version=cake_version,
                    router=router,
                )
                writer.write_nodes(result.nodes, source_key=item.key)
                writer.write_edges(result.edges)
            except Exception as e:  # noqa: BLE001
                failures.append(f"{item.repo_name}:{item.rel_path}: {e}")
                _log(f"  warning: {item.repo_name}:{item.rel_path}: {e}")
            progress.update(task, advance=1)

        writer.flush()
        hash_store.save()

        # Per-file extraction failures are downgraded to warnings so one bad
        # file cannot abort a 10,000-file run. But when *every* file fails the
        # run is not a success with an empty result -- it is a broken install,
        # and saying "indexed 0 nodes" with a tick is how an incompatible
        # dependency shipped undetected. Surface it as the error it is.
        if failures and len(failures) == total_items:
            raise IndexError(
                f"all {total_items} file(s) failed to extract -- this is an "
                f"environment problem, not an empty codebase. First error: "
                f"{failures[0]}"
            )

        stats = writer.stats
        verbose(
            f"  wrote {stats['nodes']} nodes, {stats['edges']} edges"
            + (f", {stats['dropped_edges']} edges dropped" if stats["dropped_edges"] else "")
        )

    repo_stacks = {r.name: r.stack for r in router.repos}
    tbl = finalize_db_tables(conn, repo_stacks)
    verbose(
        f"  DbTable: {tbl['shared']} shared, {tbl['cake_only']} cake-only, "
        f"{tbl['laravel_only']} laravel-only (of {tbl['total']})"
    )

    verbose("Rebuilding full-text indexes...")
    created = build_fts_indexes(conn)
    verbose(f"  {len(created)} FTS indexes")

    if not no_community and writer.total_writes > 0:
        try:
            from phpkg.indexer.community import run_community_detection

            partition = run_community_detection(conn)
            verbose(f"  found {len(set(partition.values()))} communities")
        except Exception as e:  # noqa: BLE001
            verbose(f"  community detection failed: {e}")

    try:
        from phpkg.indexer.search_index import BM25Index

        bm25 = BM25Index()
        bm25.build(conn)
        bm25.save(store.root / "bm25.pkl")
    except Exception as e:  # noqa: BLE001
        verbose(f"  BM25 index failed: {e}")

    if embeddings:
        try:
            from phpkg.indexer.search_index import build_vector_index

            build_vector_index(conn, api_key=nvidia_api_key)
        except Exception as e:  # noqa: BLE001
            verbose(f"  embeddings failed: {e}")

    node_counts = get_all_node_counts(conn)
    edge_counts = get_all_edge_counts(conn)
    total_nodes = sum(node_counts.values())
    total_edges = sum(edge_counts.values())

    # Release our lock before flipping the marker, so promotion never races a
    # reader that reopens mid-write.
    del conn, db
    store.promote(
        generation,
        {
            "nodes": total_nodes,
            "edges": total_edges,
            "files_indexed": len(items_to_process),
            "shared_tables": tbl.get("shared", 0),
            "repos": repo_stacks,
        },
    )
    removed = store.gc(get_config().database.keep_generations)
    _write_extractor_version(store.root, EXTRACTOR_VERSION)

    _log(
        f"phpkg: indexed {total_nodes} nodes, {total_edges} edges "
        f"({len(items_to_process)} files) -> promoted {generation.name}"
        + (f", gc'd {', '.join(removed)}" if removed else "")
    )

    return {
        "changed": True,
        "files_indexed": len(items_to_process),
        "purged": purged,
        "nodes": total_nodes,
        "edges": total_edges,
        "generation": generation.number,
        "dropped_edges": writer.stats["dropped_edges"],
    }
