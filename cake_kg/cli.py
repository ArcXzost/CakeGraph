"""
CLI entry point — Click-based CLI with subcommands.

Subcommands: index, watch, serve, status, query, blast-radius, dead-code, coupling, data-flow, ide-helpers
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn
from rich.table import Table

from cake_kg.config import get_config, get_db_path, get_project_root, load_config

console = Console()


@click.group()
@click.version_option(version="0.1.0", prog_name="cake-kg")
@click.option(
    "--project-root",
    default=".",
    type=click.Path(exists=True),
    help="Project root directory",
)
@click.pass_context
def cli(ctx, project_root):
    """cake-kg — CakePHP Knowledge Graph + MCP Server."""
    ctx.ensure_object(dict)
    ctx.obj["project_root"] = str(Path(project_root).resolve())
    # Load config early to pick up env vars
    load_config(ctx.obj["project_root"])
    pass


@cli.command()
@click.argument("project_root", default=".", type=click.Path(exists=True))
@click.option("--force", is_flag=True, help="Force full re-index")
@click.option(
    "--embeddings",
    is_flag=True,
    help="Generate semantic embeddings via NVIDIA NIM API",
)
@click.option(
    "--nvidia-api-key",
    envvar="NVIDIA_API_KEY",
    help="NVIDIA NIM API key (or set NVIDIA_API_KEY env var)",
)
@click.option("--no-community", is_flag=True, help="Skip community detection")
@click.pass_context
def index(ctx, project_root, force, embeddings, nvidia_api_key, no_community):
    """Index a CakePHP project into the knowledge graph."""
    from cake_kg.config import get_db_path
    from cake_kg.db.connection import get_connection, get_db
    from cake_kg.db.schema import init_schema
    from cake_kg.indexer.extractor import extract_file
    from cake_kg.indexer.graph_writer import GraphWriter
    from cake_kg.indexer.resolver.plugins import detect_cake_version
    from cake_kg.indexer.walker import FileWalker, HashStore

    if embeddings and not nvidia_api_key:
        console.print("[red]Error: --embeddings requires NVIDIA_API_KEY[/red]")
        raise SystemExit(1)

    project_root = str(Path(project_root).resolve())
    db_path = get_db_path(project_root)
    cake_version = detect_cake_version(project_root)

    console.print(f"[bold blue]cake-kg[/bold blue] indexer v0.1.0")
    console.print(f"  Project: {project_root}")
    console.print(f"  Database: {db_path}")
    console.print(f"  CakePHP version: {cake_version}")
    console.print()

    # Initialize database
    # ponytail: cap buffer pool at 2GB during indexing to avoid OOM
    db = get_db(db_path, buffer_pool_size=2_000_000_000)
    conn = get_connection(db)

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
        console=console,
    ) as progress:
        # Step 1: Schema
        task = progress.add_task("Creating schema...", total=1)
        init_schema(conn)
        progress.update(task, completed=1)

        # Step 2: Walk files
        hash_store_path = Path(db_path).parent / "hashes.json"
        if force:
            hash_store = HashStore(hash_store_path)
            hash_store.clear()
        else:
            hash_store = HashStore(hash_store_path)

        walker = FileWalker(project_root, hash_store, force=force)
        task = progress.add_task("Scanning files...", total=1)
        new_files, changed_files, deleted_files = walker.walk()
        progress.update(task, completed=1)

        files_to_process = new_files + changed_files
        console.print(
            f"  [green]{len(new_files)} new[/green], "
            f"[yellow]{len(changed_files)} changed[/yellow], "
            f"[red]{len(deleted_files)} deleted[/red]"
        )

        if not files_to_process:
            console.print("[green]Graph is up to date.[/green]")
            hash_store.save()
            return

        # Step 3: Extract and write
        writer = GraphWriter(conn)
        task = progress.add_task("Indexing files...", total=len(files_to_process))

        for file_path in files_to_process:
            try:
                from cake_kg.indexer.walker import compute_file_hash

                file_hash = compute_file_hash(file_path)
                result = extract_file(
                    file_path,
                    project_root,
                    file_hash=file_hash,
                    cake_version=cake_version,
                )
                writer.write_nodes(result.nodes)
                writer.write_edges(result.edges)
            except Exception as e:
                console.print(
                    f"  [yellow]Warning: {Path(file_path).name}: {e}[/yellow]"
                )
            progress.update(task, advance=1)

        hash_store.save()

    # Step 4: Community detection
    if not no_community and writer.total_writes > 0:
        console.print("[bold]Running community detection...[/bold]")
        try:
            from cake_kg.indexer.community import run_community_detection

            partition = run_community_detection(conn)
            console.print(
                f"  Found [green]{len(set(partition.values()))}[/green] communities"
            )
        except Exception as e:
            console.print(f"  [yellow]Community detection failed: {e}[/yellow]")

    # Step 5: Build search index
    console.print("[bold]Building search index...[/bold]")
    try:
        from cake_kg.indexer.search_index import BM25Index

        bm25 = BM25Index()
        bm25.build(conn)
        bm25.save(Path(db_path).parent / "bm25.pkl")
    except Exception as e:
        console.print(f"  [yellow]BM25 index failed: {e}[/yellow]")

    # Step 6: Embeddings (optional)
    if embeddings:
        console.print("[bold]Building vector embeddings...[/bold]")
        try:
            from cake_kg.indexer.search_index import build_vector_index

            build_vector_index(conn, api_key=nvidia_api_key)
        except Exception as e:
            console.print(f"  [yellow]Embeddings failed: {e}[/yellow]")

    # Summary
    from cake_kg.db.queries import get_all_node_counts

    counts = get_all_node_counts(conn)
    total = sum(counts.values())
    console.print()
    console.print(
        f"[bold green]✓ Indexed {total} nodes "
        f"({writer.total_writes} writes)[/bold green]"
    )


@cli.command()
@click.argument("project_root", default=".", type=click.Path(exists=True))
def watch(project_root):
    """Watch for file changes and incrementally update the graph."""
    from cake_kg.config import get_db_path
    from cake_kg.db.connection import get_connection, get_db
    from cake_kg.db.schema import init_schema
    from cake_kg.indexer.extractor import extract_file
    from cake_kg.indexer.graph_writer import GraphWriter
    from cake_kg.indexer.resolver.plugins import detect_cake_version
    from cake_kg.indexer.walker import (
        HashStore,
        compute_file_hash,
        create_file_watcher,
    )

    project_root = str(Path(project_root).resolve())
    db_path = get_db_path(project_root)
    cake_version = detect_cake_version(project_root)

    db = get_db(db_path)
    conn = get_connection(db)
    init_schema(conn)
    writer = GraphWriter(conn)

    hash_store_path = Path(db_path).parent / "hashes.json"
    hash_store = HashStore(hash_store_path)

    def on_change(file_path: str):
        try:
            file_hash = compute_file_hash(file_path)
            result = extract_file(
                file_path,
                project_root,
                file_hash=file_hash,
                cake_version=cake_version,
            )
            n = writer.write_nodes(result.nodes)
            e = writer.write_edges(result.edges)
            rel_path = str(Path(file_path).relative_to(project_root))
            hash_store.set(rel_path, file_hash)
            hash_store.save()
            console.print(
                f"  [green]{Path(file_path).name}[/green]: {n} nodes, {e} edges"
            )
        except Exception as e:
            console.print(f"  [yellow]{Path(file_path).name}: {e}[/yellow]")

    watcher = create_file_watcher(project_root, on_change)
    console.print(f"[bold blue]Watching[/bold blue] {project_root}")
    console.print("Press Ctrl+C to stop.")

    watcher.start()
    try:
        import time

        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        watcher.stop()
        console.print("\n[bold]Stopped.[/bold]")


@cli.command()
@click.option(
    "--transport",
    default="stdio",
    type=click.Choice(["stdio", "streamable-http"]),
    help="Transport protocol",
)
@click.option("--port", default=8765, help="Port for HTTP transport")
@click.option("--db", "db_path", default=None, help="Database path")
@click.option(
    "--read-only",
    "read_only",
    is_flag=True,
    default=None,
    help="Open database in read-only mode (allows concurrent access)",
)
def serve(transport, port, db_path, read_only):
    """Start the MCP server."""
    if db_path:
        os.environ["CAKE_KG_DB"] = db_path
    if read_only is not None:
        os.environ["CAKE_KG_READ_ONLY"] = "true" if read_only else "false"

    from cake_kg.mcp_server.server import run_server

    run_server(transport=transport, port=port)


@cli.command()
@click.argument("project_root", default=".", type=click.Path(exists=True))
def status(project_root):
    """Show the status of the knowledge graph."""
    from cake_kg.config import get_db_path
    from cake_kg.db.connection import get_connection, get_db
    from cake_kg.db.queries import get_all_node_counts

    project_root = str(Path(project_root).resolve())
    db_path = get_db_path(project_root)

    if not Path(db_path).exists():
        console.print("[yellow]No graph found. Run 'cake-kg index' first.[/yellow]")
        return

    db = get_db(db_path)
    conn = get_connection(db)
    counts = get_all_node_counts(conn)

    table = Table(title="Knowledge Graph Status")
    table.add_column("Node Type", style="cyan")
    table.add_column("Count", justify="right", style="green")

    total = 0
    for node_type, count in sorted(counts.items()):
        if count > 0:
            table.add_row(node_type, str(count))
            total += count

    table.add_row("─" * 20, "─" * 6, style="dim")
    table.add_row("Total", str(total), style="bold")

    console.print(table)
    console.print(f"\nDatabase: {db_path}")


@cli.command()
@click.argument("query_string")
@click.option("--type", "node_type", default="Method", help="Node type to search")
@click.option("--limit", default=20, help="Max results")
def query(query_string, node_type, limit):
    """Search the knowledge graph."""
    from cake_kg.config import get_db_path
    from cake_kg.db.connection import get_connection, get_db

    db_path = get_db_path()
    if not Path(db_path).exists():
        console.print("[yellow]No graph found. Run 'cake-kg index' first.[/yellow]")
        return

    db = get_db(db_path)
    conn = get_connection(db)

    # Simple CONTAINS search
    result = conn.execute(
        f"MATCH (n:{node_type}) "
        f"WHERE n.name CONTAINS $query "
        f"RETURN n.name AS name, n.file_path AS file "
        f"LIMIT {limit}",
        {"query": query_string},
    )
    df = result.get_as_df()

    if df.empty:
        console.print(f"No {node_type} matching '{query_string}'")
        return

    table = Table(title=f"Search: {query_string}")
    table.add_column("Name", style="cyan")
    table.add_column("File", style="dim")

    for _, row in df.iterrows():
        table.add_row(
            str(row.get("name", "")),
            str(row.get("file", "")),
        )

    console.print(table)


# ---------------------------------------------------------------------------
# Impact Analysis Commands
# ---------------------------------------------------------------------------


@cli.command(name="blast-radius")
@click.argument("symbol_name")
@click.option(
    "--type",
    "node_type",
    default="Method",
    help="Node type (Method, Controller, Action, etc.)",
)
@click.option("--max-depth", default=3, help="Maximum traversal depth")
@click.option("--max-nodes", default=50, help="Maximum nodes to return")
def blast_radius(symbol_name, node_type, max_depth, max_nodes):
    """Analyze the blast radius of changing a code symbol."""
    from cake_kg.config import get_db_path
    from cake_kg.db.connection import get_connection, get_db

    db_path = get_db_path()
    if not Path(db_path).exists():
        console.print("[yellow]No graph found. Run 'cake-kg index' first.[/yellow]")
        return

    db = get_db(db_path)
    conn = get_connection(db)

    result = conn.execute(
        f"MATCH (n:{node_type}) WHERE n.name = $name RETURN n.node_id AS id",
        {"name": symbol_name},
    )
    df = result.get_as_df()
    if df.empty:
        console.print(f"[red]No {node_type} named '{symbol_name}'[/red]")
        return

    target_id = df.iloc[0]["id"]
    by_depth: dict[int, list] = {}
    visited = {target_id}
    current_ids = [target_id]

    for depth in range(1, max_depth + 1):
        if not current_ids:
            break

        id_list = ", ".join(f"'{nid}'" for nid in current_ids)
        try:
            hop_result = conn.execute(
                f"MATCH (dep)-[r]->(n) "
                f"WHERE n.node_id IN [{id_list}] "
                f"RETURN dep.node_id AS id, dep.name AS name, "
                f"type(r) AS rel_type LIMIT {max_nodes}",
            )
            hop_df = hop_result.get_as_df()
        except Exception:
            break

        level_nodes = []
        next_ids = []
        for _, row in hop_df.iterrows():
            dep_id = row["id"]
            if dep_id not in visited:
                visited.add(dep_id)
                next_ids.append(dep_id)
                level_nodes.append(
                    {
                        "node_id": dep_id,
                        "name": row.get("name", ""),
                        "relation": row.get("rel_type", ""),
                    }
                )

        if level_nodes:
            by_depth[depth] = level_nodes
        current_ids = next_ids

    total = sum(len(v) for v in by_depth.values())
    risk = "LOW" if total <= 3 else "MEDIUM" if total <= 10 else "HIGH"

    console.print(
        f"[bold]Blast Radius:[/bold] {symbol_name} ([bold]{risk}[/bold] risk, {total} affected)"
    )
    for depth in sorted(by_depth.keys()):
        label = {1: "WILL BREAK", 2: "LIKELY AFFECTED", 3: "MAY NEED TESTING"}.get(
            depth, f"d={depth}"
        )
        console.print(f"\n  [yellow]d={depth}: {label}[/yellow]")
        for n in by_depth[depth]:
            console.print(f"    {n['name']} ({n['relation']})")


@cli.command(name="dead-code")
@click.option(
    "--type", "node_type", default="Method", help="Node type (Method, Action, etc.)"
)
@click.option("--limit", default=50, help="Max results")
def dead_code(node_type, limit):
    """Find potentially dead code — symbols with no incoming references."""
    from cake_kg.config import get_db_path
    from cake_kg.db.connection import get_connection, get_db

    db_path = get_db_path()
    if not Path(db_path).exists():
        console.print("[yellow]No graph found. Run 'cake-kg index' first.[/yellow]")
        return

    db = get_db(db_path)
    conn = get_connection(db)

    result = conn.execute(
        f"MATCH (n:{node_type}) "
        f"WHERE NOT EXISTS {{ MATCH ()-[]->(n) }} "
        f"RETURN n.node_id AS id, n.name AS name, "
        f"n.file_path AS file_path "
        f"LIMIT {limit}",
    )
    df = result.get_as_df()

    if df.empty:
        console.print(f"[green]No dead {node_type} found![/green]")
        return

    table = Table(title=f"Potentially Dead {node_type}")
    table.add_column("Name", style="yellow")
    table.add_column("File", style="dim")

    for _, row in df.iterrows():
        table.add_row(
            str(row.get("name", "")),
            str(row.get("file_path", "")),
        )

    console.print(table)
    console.print(f"[yellow]{len(df)} potentially dead symbols[/yellow]")


@cli.command(name="coupling")
@click.option("--type", "node_type", default="Controller", help="Node type to analyze")
@click.option("--limit", default=20, help="Max results")
def coupling(node_type, limit):
    """Analyze coupling between components."""
    from cake_kg.config import get_db_path
    from cake_kg.db.connection import get_connection, get_db

    db_path = get_db_path()
    if not Path(db_path).exists():
        console.print("[yellow]No graph found. Run 'cake-kg index' first.[/yellow]")
        return

    db = get_db(db_path)
    conn = get_connection(db)

    result = conn.execute(
        f"MATCH (n:{node_type})-[r]-(other) "
        f"RETURN n.name AS name, n.node_id AS id, count(r) AS connections "
        f"ORDER BY connections DESC "
        f"LIMIT {limit}",
    )
    df = result.get_as_df()

    table = Table(title=f"Coupling Analysis: {node_type}")
    table.add_column("Name", style="cyan")
    table.add_column("Connections", justify="right", style="yellow")

    for _, row in df.iterrows():
        table.add_row(
            str(row.get("name", "")),
            str(row.get("connections", 0)),
        )

    console.print(table)


@cli.command(name="data-flow")
@click.argument("start_symbol")
@click.option("--type", "start_type", default="Action", help="Starting node type")
@click.option("--max-depth", default=5, help="Maximum traversal depth")
def data_flow(start_symbol, start_type, max_depth):
    """Follow the data flow from a starting symbol through the graph."""
    from cake_kg.config import get_db_path
    from cake_kg.db.connection import get_connection, get_db

    db_path = get_db_path()
    if not Path(db_path).exists():
        console.print("[yellow]No graph found. Run 'cake-kg index' first.[/yellow]")
        return

    db = get_db(db_path)
    conn = get_connection(db)

    result = conn.execute(
        f"MATCH (n:{start_type}) WHERE n.name = $name "
        f"RETURN n.node_id AS id, n.name AS name",
        {"name": start_symbol},
    )
    df = result.get_as_df()
    if df.empty:
        console.print(f"[red]No {start_type} named '{start_symbol}'[/red]")
        return

    start_id = df.iloc[0]["id"]
    console.print(
        f"[bold]Data Flow from:[/bold] {start_symbol} ({start_type}:{start_id[:12]}...)"
    )

    current_ids = [start_id]
    visited = {start_id}

    for depth in range(1, max_depth + 1):
        if not current_ids:
            break

        id_list = ", ".join(f"'{nid}'" for nid in current_ids)
        try:
            hop_result = conn.execute(
                f"MATCH (n)-[r]->(m) "
                f"WHERE n.node_id IN [{id_list}] "
                f"RETURN n.name AS source, labels(n)[0] AS source_type, "
                f"type(r) AS relation, m.name AS target, labels(m)[0] AS target_type "
                f"ORDER BY source, relation LIMIT 30",
            )
            hop_df = hop_result.get_as_df()
        except Exception:
            break

        if hop_df.empty:
            break

        table = Table(title=f"Depth {depth}")
        table.add_column("Source", style="cyan")
        table.add_column("Source Type", style="dim")
        table.add_column("Relation", style="yellow")
        table.add_column("Target", style="green")
        table.add_column("Target Type", style="dim")

        next_ids = []
        for _, row in hop_df.iterrows():
            table.add_row(
                str(row.get("source", "")),
                str(row.get("source_type", "")),
                str(row.get("relation", "")),
                str(row.get("target", "")),
                str(row.get("target_type", "")),
            )
            target_name = str(row.get("target", ""))
            if target_name not in visited:
                visited.add(target_name)
                # We'd need the actual node_id — this is simplified

        console.print(table)
        console.print()


# ---------------------------------------------------------------------------
# IDE Helpers Generation
# ---------------------------------------------------------------------------


@cli.command(name="ide-helpers")
@click.argument("project_root", default=".", type=click.Path(exists=True))
@click.option("--output-dir", default=".", help="Output directory for helper files")
@click.option("--with-phpstorm-meta", is_flag=True, help="Generate .phpstorm.meta.php")
@click.option("--with-ide-models", is_flag=True, help="Generate _ide_models.php")
@click.option("--with-ide-helpers", is_flag=True, help="Generate _ide_helpers.php")
@click.option("--all", "generate_all", is_flag=True, help="Generate all helper files")
def ide_helpers(
    project_root,
    output_dir,
    with_phpstorm_meta,
    with_ide_models,
    with_ide_helpers,
    generate_all,
):
    """Generate IDE helper files for better autocompletion."""
    if not any([with_phpstorm_meta, with_ide_models, with_ide_helpers, generate_all]):
        console.print(
            "[yellow]Specify at least one: --with-phpstorm-meta, --with-ide-models, --with-ide-helpers, or --all[/yellow]"
        )
        return

    project_root = str(Path(project_root).resolve())
    output_dir = str(Path(output_dir).resolve())
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    from cake_kg.config import get_db_path
    from cake_kg.db.connection import get_connection, get_db

    db_path = get_db_path(project_root)
    if not Path(db_path).exists():
        console.print("[yellow]No graph found. Run 'cake-kg index' first.[/yellow]")
        return

    db = get_db(db_path)
    conn = get_connection(db)

    if generate_all:
        with_phpstorm_meta = True
        with_ide_models = True
        with_ide_helpers = True

    if with_phpstorm_meta:
        _generate_phpstorm_meta(conn, output_dir)
    if with_ide_models:
        _generate_ide_models(conn, output_dir)
    if with_ide_helpers:
        _generate_ide_helpers(conn, output_dir)

    console.print(f"[bold green]✓ Helper files written to {output_dir}[/bold green]")


# ---------------------------------------------------------------------------
# IDE Helper generation internals
# ---------------------------------------------------------------------------


def _generate_phpstorm_meta(conn, output_dir: str):
    """Generate .phpstorm.meta.php for ClassRegistry::init() and fetchTable()."""
    # Get all OrmTable names
    result = conn.execute(
        "MATCH (t:OrmTable) RETURN t.name AS name, t.fqn AS fqn ORDER BY t.name"
    )
    df = result.get_as_df()

    lines = ["<?php", "namespace PHPSTORM_META {", ""]

    # ClassRegistry::init() for CakePHP 2
    if not df.empty:
        lines.append("    override(")
        lines.append("        \\ClassRegistry::init(0),")
        lines.append("        map([")
        for _, row in df.iterrows():
            name = str(row["name"]).replace("Table", "")
            fqn = str(row["fqn"])
            lines.append(f"            '{name}' => \\{fqn}::class,")
        lines.append("        ])")
        lines.append("    );")
        lines.append("")

    # TableRegistry::get() for CakePHP 3+
    if not df.empty:
        lines.append("    override(")
        lines.append("        \\Cake\\ORM\\TableRegistry::get(0),")
        lines.append("        map([")
        for _, row in df.iterrows():
            name = str(row["name"]).replace("Table", "")
            fqn = str(row["fqn"])
            lines.append(f"            '{name}' => \\{fqn}::class,")
        lines.append("        ])")
        lines.append("    );")
        lines.append("")

    lines.append("}")
    lines.append("")

    path = Path(output_dir) / ".phpstorm.meta.php"
    path.write_text("\n".join(lines))
    console.print(f"  [green]✓[/green] {path}")


def _generate_ide_models(conn, output_dir: str):
    """Generate _ide_models.php with @property annotations for associations."""
    # Get all OrmTables with their associations
    result = conn.execute(
        "MATCH (t:OrmTable)-[r:HAS_ASSOCIATION]->(target:OrmTable) "
        "RETURN t.name AS source, r.association_type AS assoc_type, "
        "target.name AS target ORDER BY t.name"
    )
    assocs = result.get_as_df()

    # Group associations by source table
    from collections import defaultdict

    assoc_map: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for _, row in assocs.iterrows():
        assoc_map[str(row["source"])].append(
            (str(row["assoc_type"]), str(row["target"]))
        )

    lines = ["<?php", "namespace {", "    exit; // Prevent execution", ""]

    for source_name in sorted(assoc_map.keys()):
        props = assoc_map[source_name]
        table_name = source_name.replace("Table", "")

        # Try to find the actual FQN
        fqn_result = conn.execute(
            "MATCH (t:OrmTable {name: $name}) RETURN t.fqn AS fqn",
            {"name": source_name},
        )
        fqn_df = fqn_result.get_as_df()
        fqn = str(fqn_df.iloc[0]["fqn"]) if not fqn_df.empty else table_name

        lines.append(f"    /**")
        for assoc_type, target_name in props:
            target = target_name.replace("Table", "")
            lines.append(f"     * @property {target} ${target}")
        if not props:
            lines.append(f"     * (no associations)")
        lines.append(f"     */")
        lines.append(f"    class {table_name} extends \\AppModel {{}}")
        lines.append("")

    lines.append("}")
    lines.append("")

    path = Path(output_dir) / "_ide_models.php"
    path.write_text("\n".join(lines))
    console.print(f"  [green]✓[/green] {path}")


def _generate_ide_helpers(conn, output_dir: str):
    """Generate _ide_helpers.php with @method annotations for magic methods."""
    lines = [
        "<?php",
        "// Auto-generated IDE helper for CakePHP dynamic methods",
        "namespace {",
        "    exit;",
        "",
    ]

    # Controllers and their components
    result = conn.execute(
        "MATCH (c:Controller) RETURN c.name AS name, c.fqn AS fqn ORDER BY c.name"
    )
    ctrl_df = result.get_as_df()

    for _, row in ctrl_df.iterrows():
        ctrl_name = str(row["name"])
        ctrl_fqn = str(row["fqn"])

        # Get components
        comp_result = conn.execute(
            "MATCH (c:Controller {name: $name})-[:USES_COMPONENT]->(comp:Component) "
            "RETURN comp.name AS name",
            {"name": ctrl_name},
        )
        comp_df = comp_result.get_as_df()

        # Get actions
        act_result = conn.execute(
            "MATCH (c:Controller {name: $name})-[:HAS_ACTION]->(a:Action) "
            "RETURN a.name AS name",
            {"name": ctrl_name},
        )
        act_df = act_result.get_as_df()

        lines.append(f"    /**")
        for _, comp in comp_df.iterrows():
            comp_name = str(comp["name"]).replace("Component", "")
            lines.append(f"     * @property {comp_name}Component ${comp_name}")
        lines.append(f"     */")
        lines.append(f"    class {ctrl_name} extends \\AppController {{}}")
        lines.append("")

    lines.append("}")
    lines.append("")

    path = Path(output_dir) / "_ide_helpers.php"
    path.write_text("\n".join(lines))
    console.print(f"  [green]✓[/green] {path}")


if __name__ == "__main__":
    cli()
