"""
CLI entry point — Click-based CLI with subcommands.

Subcommands: index, watch, serve, status, query, blast-radius, dead-code, coupling, data-flow, ide-helpers, summarize
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from phpkg.config import get_db_path, load_config

console = Console()


@click.group()
@click.version_option(version="0.1.0", prog_name="phpkg")
@click.option(
    "--project-root",
    default=".",
    type=click.Path(exists=True),
    help="Project root directory",
)
@click.pass_context
def cli(ctx, project_root):
    """phpkg — code knowledge graph for legacy PHP (CakePHP 2/3 + Laravel)."""
    ctx.ensure_object(dict)
    ctx.obj["project_root"] = str(Path(project_root).resolve())
    # Load config early to pick up env vars
    load_config(ctx.obj["project_root"])
    pass


@cli.command(name="mcp-config")
@click.argument(
    "client",
    type=click.Choice(
        ["claude-code", "opencode", "cursor", "zed", "codex", "generic"],
        case_sensitive=False,
    ),
)
@click.argument("project_root", default=".", type=click.Path(exists=True))
@click.option("--write", is_flag=True, help="Write the config file instead of printing it")
@click.option(
    "--command",
    "command_override",
    default=None,
    help="How to launch the server (default: 'uvx --from phpkg phpkg', "
    "or 'phpkg' when it is already on PATH).",
)
def mcp_config(client, project_root, write, command_override):
    """
    Print (or write) MCP client config for CLIENT.

    Claude Code users should install the plugin instead -- it wires up the
    server, skill and hooks together. This is for every other agent, and for
    Claude Code users who would rather not install a plugin.
    """
    import json as _json
    import shutil as _shutil

    client = client.lower()
    project_root = str(Path(project_root).resolve())
    db_path = get_db_path(project_root)

    if command_override:
        argv = command_override.split()
    elif _shutil.which("phpkg"):
        argv = ["phpkg"]
    else:
        argv = ["uvx", "--from", "phpkg", "phpkg"]
    argv = argv + ["serve"]

    env = {"PHPKG_DB": db_path}

    if client == "opencode":
        payload = {
            "$schema": "https://opencode.ai/config.json",
            "mcp": {
                "phpkg": {
                    "type": "local",
                    "command": argv,
                    "enabled": True,
                    "environment": env,
                }
            },
        }
        target = Path(project_root) / "opencode.json"
    elif client == "zed":
        payload = {
            "context_servers": {
                "phpkg": {"command": {"path": argv[0], "args": argv[1:], "env": env}}
            }
        }
        target = Path(project_root) / ".zed" / "settings.json"
    else:
        # Claude Code, Cursor, Codex and most others take this shape.
        payload = {
            "mcpServers": {
                "phpkg": {"command": argv[0], "args": argv[1:], "env": env}
            }
        }
        target = Path(project_root) / {
            "claude-code": ".mcp.json",
            "cursor": ".cursor/mcp.json",
            "codex": ".codex/mcp.json",
        }.get(client, "mcp.json")

    text = _json.dumps(payload, indent=2)

    if not write:
        console.print(f"[dim]# {client}: merge this into {target}[/dim]")
        click.echo(text)
        if not Path(db_path).parent.exists():
            console.print(
                "\n[yellow]Note:[/yellow] no graph at "
                f"{Path(db_path).parent} yet -- run [cyan]phpkg init && phpkg index[/cyan] first, "
                "or every tool will correctly report an empty graph."
            )
        return

    # Merging beats overwriting: these files usually already hold other
    # servers, and clobbering someone's editor config to add one entry is not
    # a reasonable thing for a setup command to do.
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        try:
            existing = _json.loads(target.read_text())
        except (OSError, _json.JSONDecodeError) as e:
            console.print(f"[red]Error: {target} exists but is not valid JSON ({e}).[/red]")
            console.print("  Refusing to overwrite it -- merge the snippet above by hand.")
            raise SystemExit(1) from e
        for key, block in payload.items():
            if key.startswith("$"):
                continue
            existing.setdefault(key, {}).update(block)
        merged = existing
    else:
        merged = payload

    target.write_text(_json.dumps(merged, indent=2) + "\n")
    console.print(f"[bold green]OK[/bold green] wrote {target}")


@cli.command()
@click.argument("project_root", default=".", type=click.Path(exists=True))
@click.option("--force", is_flag=True, help="Overwrite an existing phpkg.yaml")
@click.option(
    "--print", "print_only", is_flag=True,
    help="Show what was detected without writing anything.",
)
def init(project_root, force, print_only):
    """
    Detect the PHP apps in PROJECT_ROOT and write phpkg.yaml.

    Run this once per codebase. Detection reads composer.json constraints and
    layout markers -- it never guesses a CakePHP major version from a
    directory name, because the wrong extractor yields a confidently empty
    graph rather than an error.
    """
    import yaml as _yaml

    from phpkg.detect import detect_repos, to_config_dict

    project_root = str(Path(project_root).resolve())
    repos = detect_repos(project_root)

    if not repos:
        console.print(f"[yellow]No CakePHP or Laravel app found under {project_root}.[/yellow]")
        console.print(
            "  phpkg looks for composer.json (cakephp/cakephp, laravel/framework), "
            "app/Controller, src/Controller, artisan or bootstrap/app.php."
        )
        console.print("  If your layout is unusual, write phpkg.yaml by hand -- see the README.")
        raise SystemExit(1)

    table = Table(title=f"Detected in {project_root}")
    for col, style in (
        ("Name", "cyan"), ("Stack", "green"), ("Root", "white"),
        ("App", "white"), ("Confidence", "magenta"),
    ):
        table.add_column(col, style=style)
    for r in repos:
        table.add_row(r.name, r.stack, r.root, r.app_path, r.confidence)
    console.print(table)
    for r in repos:
        console.print(f"  [dim]{r.name}: {'; '.join(r.evidence) or 'no evidence'}[/dim]")

    ambiguous = [r for r in repos if r.confidence == "ambiguous"]
    if ambiguous:
        console.print(
            "\n[yellow]Could not tell which CakePHP major version "
            f"{', '.join(r.name for r in ambiguous)} uses[/yellow] -- defaulted to cake2. "
            "If it is CakePHP 3+, set `stack: cake3` in the file below, or the graph "
            "will come out empty."
        )

    if print_only:
        console.print("\n[dim]--print given; nothing written.[/dim]")
        return

    target = Path(project_root) / "phpkg.yaml"
    if target.exists() and not force:
        console.print(f"\n[yellow]{target} already exists.[/yellow] Re-run with --force to overwrite.")
        raise SystemExit(1)

    payload = to_config_dict(repos)
    target.write_text(
        "# phpkg configuration -- generated by `phpkg init`.\n"
        "# Edit freely; `phpkg init --force` regenerates from detection.\n"
        + _yaml.safe_dump(payload, sort_keys=False, default_flow_style=False)
    )
    console.print(f"\n[bold green]OK[/bold green] wrote {target}")
    console.print("  next: [cyan]phpkg index[/cyan]")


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
    from phpkg.indexer.pipeline import run_index

    if embeddings and not nvidia_api_key:
        console.print("[red]Error: --embeddings requires NVIDIA_API_KEY[/red]")
        raise SystemExit(1)

    project_root = str(Path(project_root).resolve())
    console.print("[bold blue]cake-kg[/bold blue] indexer v0.1.0")
    console.print(f"  Project: {project_root}")
    console.print()

    def log(msg: str) -> None:
        console.print(msg)

    stats = run_index(
        project_root,
        force=force,
        embeddings=embeddings,
        nvidia_api_key=nvidia_api_key,
        no_community=no_community,
        quiet=False,
        log=log,
    )
    console.print()
    if stats["changed"]:
        console.print(
            f"[bold green]✓ Indexed {stats['nodes']} nodes, {stats['edges']} edges[/bold green]"
        )
        console.print("  live MCP servers pick this up on their next tool call.")
    else:
        console.print("[green]Graph is up to date.[/green]")


@cli.command()
@click.argument("project_root", default=".", type=click.Path(exists=True))
@click.option(
    "--debounce",
    default=1500,
    help="Milliseconds of quiet after the last change before reindexing.",
)
@click.option(
    "--interval",
    default=0,
    help="Fallback: reindex every N seconds even with no filesystem events "
    "(0 disables). Safety net for changes a watcher can miss -- network "
    "filesystems, some editors' atomic-save behavior.",
)
@click.option("--no-community", is_flag=True, help="Skip community detection")
def watch(project_root, debounce, interval, no_community):
    """
    Watch for file changes and incrementally update the graph.

    Runs the exact same pipeline as `phpkg index` -- schema, multi-repo
    dispatch, resolver contexts, CALLS_METHOD/table resolution, generation
    promotion -- on a debounce timer, so a live MCP server keeps serving
    correctly and picks up each update on its next tool call.
    """
    import threading
    import time as time_mod

    from phpkg.config import RepoRouter
    from phpkg.indexer.pipeline import run_index
    from phpkg.indexer.walker import BatchFileWatcher

    project_root = str(Path(project_root).resolve())
    router = RepoRouter.for_project(project_root)

    run_lock = threading.Lock()
    rerun_requested = threading.Event()

    def do_run(reason: str):
        # If a run is already in flight when another batch/interval fires,
        # don't overlap it (two indexers writing generations concurrently is
        # harmless but wasteful) -- just mark that another pass is owed and
        # let the in-flight run pick it up when it finishes.
        if not run_lock.acquire(blocking=False):
            rerun_requested.set()
            return
        try:
            while True:
                rerun_requested.clear()
                console.print(f"[dim]{time_mod.strftime('%H:%M:%S')}[/dim] {reason}")
                try:
                    stats = run_index(
                        project_root, no_community=no_community, quiet=True,
                        log=console.print,
                    )
                    if stats["changed"]:
                        console.print(
                            f"  [green]promoted generation {stats['generation']}[/green] "
                            f"({stats['files_indexed']} files, {stats['purged']} purged)"
                        )
                except Exception as e:  # noqa: BLE001
                    console.print(f"  [red]index run failed: {e}[/red]")
                if not rerun_requested.is_set():
                    break
                reason = "changes arrived during previous run"
        finally:
            run_lock.release()

    def on_batch(paths: set[str]):
        do_run(f"{len(paths)} file(s) changed")

    watcher = BatchFileWatcher(project_root, router, on_batch, debounce_ms=debounce)

    console.print(f"[bold blue]Watching[/bold blue] {project_root}")
    for repo in router.repos:
        console.print(f"  repo [cyan]{repo.name}[/cyan] ({repo.stack}) → {repo.abs_root}")
    console.print(f"  debounce: {debounce}ms" + (f", fallback interval: {interval}s" if interval else ""))
    console.print("  running an initial incremental index...")
    do_run("initial index")

    watcher.start()
    console.print("Press Ctrl+C to stop.")

    stop_event = threading.Event()

    def interval_loop():
        while not stop_event.wait(interval):
            do_run(f"{interval}s fallback interval")

    interval_thread = None
    if interval > 0:
        interval_thread = threading.Thread(target=interval_loop, daemon=True)
        interval_thread.start()

    try:
        while True:
            time_mod.sleep(1)
    except KeyboardInterrupt:
        stop_event.set()
        watcher.flush_pending()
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

    from phpkg.mcp_server.server import run_server

    run_server(transport=transport, port=port)


@cli.command()
@click.argument("project_root", default=".", type=click.Path(exists=True))
def status(project_root):
    """Show the status of the knowledge graph."""
    from phpkg.config import get_db_path
    from phpkg.db.connection import get_connection, get_db
    from phpkg.db.queries import get_all_node_counts

    from phpkg.db.generations import resolve_db_path, store_for_db_path

    project_root = str(Path(project_root).resolve())
    db_path = get_db_path(project_root)
    store = store_for_db_path(db_path)
    resolved = resolve_db_path(db_path)

    if not Path(resolved).exists():
        console.print("[yellow]No graph found. Run 'phpkg index' first.[/yellow]")
        return

    marker = store.read_marker()
    if marker:
        stats = marker.get("stats", {})
        console.print(
            f"[bold]Generation[/bold] {marker.get('generation')} "
            f"({marker.get('path')}) indexed {marker.get('indexed_at')}"
        )
        if stats:
            console.print(
                f"  files={stats.get('files_indexed','?')} "
                f"nodes={stats.get('nodes','?')} edges={stats.get('edges','?')} "
                f"shared_tables={stats.get('shared_tables','?')}"
            )
        gens = sorted(store._existing_numbers(), reverse=True)
        console.print(f"  generations on disk: {gens}")
    else:
        console.print("[dim]Pre-generation database (no marker).[/dim]")

    db = get_db(resolved, read_only=True)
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
    from phpkg.config import get_db_path
    from phpkg.db.connection import get_connection, get_db

    db_path = get_db_path()
    if not Path(db_path).exists():
        console.print("[yellow]No graph found. Run 'phpkg index' first.[/yellow]")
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


@cli.group()
def summarize():
    """
    Build the semantic layer: method summaries and module narratives.

    The agent writes the prose, not an API -- so there is no key to configure
    and no per-run cost. The loop is:

    \b
        phpkg summarize next <module> -o batch.json   # work out
        ... agent writes {id: sentence} into answers.json ...
        phpkg summarize apply answers.json            # summaries in
        phpkg summarize module <module>               # narrative + markdown

    `next` is resumable by construction: it only ever returns methods whose
    summary is still empty, so re-running it walks the module to completion.
    """


def _summarize_paths(project_root: str) -> tuple[str, str]:
    from phpkg.db.generations import resolve_db_path

    project_root = str(Path(project_root).resolve())
    db_path = get_db_path(project_root)
    if not Path(resolve_db_path(db_path)).exists():
        console.print("[yellow]No graph found. Run 'phpkg index' first.[/yellow]")
        raise SystemExit(1)
    return project_root, db_path


@summarize.command("status")
@click.argument("module_name")
@click.argument("project_root", default=".", type=click.Path(exists=True))
def summarize_status(module_name, project_root):
    """How much of MODULE_NAME has been summarized so far."""
    from phpkg.indexer import summarize as summarizer

    project_root, db_path = _summarize_paths(project_root)
    with summarizer.open_snapshot(db_path) as snap:
        total = snap.execute(
            "MATCH (c)-[:IN_MODULE]->(:Module {name: $m}), "
            "(c)-[:HAS_METHOD]->(meth:Method) RETURN count(DISTINCT meth) AS n",
            {"m": module_name},
        ).get_as_df()["n"][0]
        pending = len(summarizer.select_methods_for_summary(snap, module_name, limit=10**9))
        described = snap.execute(
            "MATCH (mo:Module {name: $m}) RETURN mo.*", {"m": module_name}
        ).get_as_df()

    if not total:
        console.print(f"[yellow]No methods found for module '{module_name}'[/yellow]")
        raise SystemExit(1)

    done = int(total) - pending
    has_narrative = (
        not described.empty
        and summarizer._s(described.iloc[0].get("mo.description")).strip() != ""
    )
    console.print(f"[bold]{module_name}[/bold]")
    console.print(f"  methods summarized: [green]{done}[/green]/{total} ({pending} pending)")
    console.print(f"  module narrative:   {'[green]yes[/green]' if has_narrative else '[dim]not yet[/dim]'}")


@summarize.command("next")
@click.argument("module_name")
@click.argument("project_root", default=".", type=click.Path(exists=True))
@click.option(
    "--repo",
    "repo_name",
    default=None,
    help="Repo name -- only needed to resolve Laravel's repo-relative file "
    "paths (see RepoRouter); a CakePHP module stores absolute paths already.",
)
@click.option(
    "--batch-size",
    default=None,
    type=int,
    help="Methods per batch (default 40). One module can be 669 methods / "
    "~371k tokens of source, which is why this is chunked at all.",
)
@click.option("-o", "--out", "out_file", default=None, help="Write the batch here (default: stdout)")
def summarize_next(module_name, project_root, repo_name, batch_size, out_file):
    """Emit the next batch of unsummarized methods in MODULE_NAME, with source."""
    import json as _json

    from phpkg.config import RepoRouter
    from phpkg.indexer import summarize as summarizer

    project_root, db_path = _summarize_paths(project_root)
    batch_size = batch_size or summarizer.DEFAULT_BATCH_SIZE

    router = RepoRouter.for_project(project_root)
    repo_roots = {r.name: r.abs_root for r in router.repos}
    if repo_name and repo_name not in repo_roots:
        console.print(f"[red]Error: unknown repo '{repo_name}'. Known: {list(repo_roots)}[/red]")
        raise SystemExit(1)

    with summarizer.open_snapshot(db_path) as snap:
        # A misspelled module otherwise yields an empty batch that is
        # indistinguishable from "fully summarized" -- which silently ends a
        # `while count > 0` loop and reads as success.
        known = snap.execute(
            "MATCH (mo:Module {name: $m}) RETURN count(mo) AS n", {"m": module_name}
        ).get_as_df()["n"][0]
        if not known:
            names = snap.execute(
                "MATCH (mo:Module) RETURN mo.name AS n ORDER BY mo.name"
            ).get_as_df()["n"].tolist()
            console.print(f"[red]Error: no module named '{module_name}'.[/red]")
            console.print(f"  known modules: {', '.join(names)}")
            raise SystemExit(1)
        targets = summarizer.select_methods_for_summary(snap, module_name, limit=batch_size)

    batch = summarizer.build_work_batch(targets, repo_roots, module_name=module_name)
    payload = _json.dumps(batch, indent=2)

    if out_file:
        Path(out_file).write_text(payload)
        console.print(
            f"[bold green]{batch['count']}[/bold green] method(s) -> {out_file}"
            if batch["count"]
            else f"[green]Nothing left to summarize in {module_name}.[/green]"
        )
    else:
        click.echo(payload)


@summarize.command("apply")
@click.argument("answers_file", type=click.Path(exists=True))
@click.argument("project_root", default=".", type=click.Path(exists=True))
def summarize_apply(answers_file, project_root):
    """Write agent-written summaries from ANSWERS_FILE into the graph."""
    from phpkg.indexer import summarize as summarizer

    project_root, db_path = _summarize_paths(project_root)

    try:
        summaries = summarizer.load_summaries(answers_file)
    except ValueError as e:
        console.print(f"[red]Error: {e}[/red]")
        raise SystemExit(1) from e

    if not summaries:
        console.print(f"[yellow]No summaries found in {answers_file}[/yellow]")
        raise SystemExit(1)

    with summarizer.open_for_write(db_path, log=console.print) as conn:
        written, unknown = summarizer.write_summaries(conn, summaries)

    if unknown:
        console.print(
            f"  [yellow]{len(unknown)} id(s) matched no method and were skipped[/yellow] "
            f"-- ids come from the answers file, so check for mangled or "
            f"invented ones: {', '.join(unknown[:5])}"
            + (f" (+{len(unknown) - 5} more)" if len(unknown) > 5 else "")
        )
    if not written:
        console.print("[red]Error: nothing was written.[/red]")
        raise SystemExit(1)
    console.print(f"  [bold green]OK[/bold green] wrote {written} method summaries")


@summarize.command("module")
@click.argument("module_name")
@click.argument("project_root", default=".", type=click.Path(exists=True))
@click.option(
    "--text",
    default=None,
    help="The narrative paragraph. Omit to print the brief for the agent to "
    "write from; pass '-' to read the paragraph from stdin.",
)
@click.option("--out-dir", default=None, help="Markdown output dir (default: <project>/.cake-kg/graft)")
@click.option(
    "--links-only",
    is_flag=True,
    help="Skip the narrative and just regenerate markdown from what is "
    "already in the graph. Costs nothing and needs no agent.",
)
def summarize_module(module_name, project_root, text, out_dir, links_only):
    """Module narrative (Pass 2) and the .cake-kg/graft/ markdown."""
    from phpkg.indexer import summarize as summarizer

    project_root, db_path = _summarize_paths(project_root)

    # The brief is read-only -- print it and stop, so the agent can compose the
    # paragraph before anything writes.
    if text is None and not links_only:
        with summarizer.open_snapshot(db_path) as snap:
            links = summarizer.compute_module_links(snap, module_name)
            method_summaries = summarizer.gather_method_summaries(snap, module_name)
        if not method_summaries:
            console.print(
                f"[yellow]No method summaries yet for {module_name} -- run "
                f"`phpkg summarize next {module_name}` first.[/yellow]"
            )
            raise SystemExit(1)
        click.echo(summarizer.build_module_prompt(module_name, method_summaries, links))
        return

    if text == "-":
        text = sys.stdin.read()
    description = (text or "").strip()

    out_dir = out_dir or str(Path(project_root) / ".cake-kg" / "graft")
    with summarizer.open_for_write(db_path, log=console.print) as conn:
        links = summarizer.compute_module_links(conn, module_name)
        console.print(
            f"  {len(links.calls_out)} module(s) called into, "
            f"{len(links.shares_tables)} module(s) sharing tables"
        )
        if description:
            summarizer.write_module_description(conn, module_name, description)
            console.print("  [green]wrote module description[/green]")
        elif links_only:
            df = conn.execute(
                "MATCH (mo:Module {name: $m}) RETURN mo.description AS d", {"m": module_name}
            ).get_as_df()
            description = summarizer._s(df["d"][0]) if not df.empty else ""
        path = summarizer.emit_module_markdown(conn, module_name, description, links, out_dir)

    console.print(f"  [bold green]OK[/bold green] wrote {path}")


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
    from phpkg.config import get_db_path
    from phpkg.db.connection import get_connection, get_db

    db_path = get_db_path()
    if not Path(db_path).exists():
        console.print("[yellow]No graph found. Run 'phpkg index' first.[/yellow]")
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
                f"label(r) AS rel_type LIMIT {max_nodes}",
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
    from phpkg.config import get_db_path
    from phpkg.db.connection import get_connection, get_db

    db_path = get_db_path()
    if not Path(db_path).exists():
        console.print("[yellow]No graph found. Run 'phpkg index' first.[/yellow]")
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
    from phpkg.config import get_db_path
    from phpkg.db.connection import get_connection, get_db

    db_path = get_db_path()
    if not Path(db_path).exists():
        console.print("[yellow]No graph found. Run 'phpkg index' first.[/yellow]")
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
    from phpkg.config import get_db_path
    from phpkg.db.connection import get_connection, get_db

    db_path = get_db_path()
    if not Path(db_path).exists():
        console.print("[yellow]No graph found. Run 'phpkg index' first.[/yellow]")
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
                f"RETURN n.name AS source, label(n) AS source_type, "
                f"label(r) AS relation, m.name AS target, label(m) AS target_type "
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

    from phpkg.config import get_db_path
    from phpkg.db.connection import get_connection, get_db

    db_path = get_db_path(project_root)
    if not Path(db_path).exists():
        console.print("[yellow]No graph found. Run 'phpkg index' first.[/yellow]")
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

        lines.append("    /**")
        for assoc_type, target_name in props:
            target = target_name.replace("Table", "")
            lines.append(f"     * @property {target} ${target}")
        if not props:
            lines.append("     * (no associations)")
        lines.append("     */")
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

        lines.append("    /**")
        for _, comp in comp_df.iterrows():
            comp_name = str(comp["name"]).replace("Component", "")
            lines.append(f"     * @property {comp_name}Component ${comp_name}")
        lines.append("     */")
        lines.append(f"    class {ctrl_name} extends \\AppController {{}}")
        lines.append("")

    lines.append("}")
    lines.append("")

    path = Path(output_dir) / "_ide_helpers.php"
    path.write_text("\n".join(lines))
    console.print(f"  [green]✓[/green] {path}")


if __name__ == "__main__":
    cli()
