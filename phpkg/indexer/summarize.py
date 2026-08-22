"""
Semantic enrichment: what cake-kg's structural graph never captured.

Inspired by a two-pass architecture (tree-sitter graph -> LLM file summaries
-> grouped nodes with typed links) shown to us as a reference design. The
"tree-sitter, no model" tier is not something to add here -- cake-kg's Kuzu
graph already exceeds it (typed edges, cross-stack DbTable joins, 34 MCP
tools). The genuinely new part is the semantic layer: cake-kg knows *where*
a method is and *what calls it*, never *what it does or why*.

**No API key, no spend.** The reference design calls a model from inside the
indexer; we don't. The agent already driving cake-kg writes the summaries
itself, so this module's job is to hand it a bounded batch of work and take
the answers back. Summarization then inherits whatever model the user is
already running, with no second provider to configure and no per-run cost.

    phpkg summarize next   <module>  -> a JSON work batch (source code out)
        ... the agent writes one sentence per method ...
    phpkg summarize apply  <file>    -> summaries land on Method.summary
    phpkg summarize module <module>  -> narrative + .cake-kg/graft/*.md

Two passes:

  Pass 1 -- per-METHOD summarization (not per-file: the biggest files here are
  447k tokens to read, so "summarize each file" would reintroduce the exact
  token-burn problem this tool exists to prevent). Uses the line ranges
  already extracted (Method.start_line/end_line) to slice a bounded body.
  Batched because 669 methods in one module is ~371k tokens of source -- more
  than one context holds, so `next` hands over a chunk at a time and is
  resumable by construction.

  Pass 2 -- a module's cross-boundary links are aggregated *mechanically* from
  edges the graph already has (CALLS_METHOD crossing module boundaries, shared
  DbTable access) -- pure Cypher, no model involved, correct even for a module
  nobody has summarized yet. Only the narrative paragraph needs the agent, and
  it reads the short Pass 1 summaries rather than raw code.

Caching is free: Method is purge-then-recreate on file change (see
MethodNode's docstring), so `summary = ''` is already the correct "needs
re-summarizing" signal with no separate invalidation bookkeeping -- the same
property that made CALLS_METHOD/table-access caching work for free.

Never imported by the indexer's normal path -- only `phpkg summarize`
reaches in.
"""

from __future__ import annotations

import json
import logging
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

MAX_METHOD_CHARS = 6000  # bounds a pathological 3k-line method
# Methods per work batch. 40 x ~2.2k chars is ~22k tokens of source -- a
# chunk the agent can summarize in one pass without crowding out its own
# working context.
DEFAULT_BATCH_SIZE = 40

METHOD_INSTRUCTION = (
    "For each item below, write ONE sentence (max 25 words) saying what the "
    "method does and why -- behavior and intent, not syntax. A developer "
    "skimming an index should learn something the method name alone does not "
    "tell them. Reply with a JSON object mapping each item's `id` to its "
    "sentence, and nothing else."
)

MODULE_INSTRUCTION = (
    "Write 2-4 sentences describing what this module is responsible for and "
    "how it relates to the rest of the system, for a developer who has never "
    "seen it. Ground it in the method summaries and the mechanically-derived "
    "links below. No preamble, no markdown headers, just the paragraph."
)


@contextmanager
def open_snapshot(db_path: str | Path):
    """
    A throwaway read-only copy of the current generation.

    Kuzu 0.11.3 takes an exclusive cross-process lock *even read-only* (see
    db/generations.py), so a live MCP server makes the real database
    unreadable. Reads go against a copy instead, which also means the graph
    is never held open while the agent is off writing summaries -- a
    concurrent `phpkg index` would otherwise promote a generation that our
    stale copy then clobbers. Copying is ~0.2s for a ~460MB graph.
    """
    import shutil
    import tempfile

    from phpkg.db.connection import get_connection, get_db
    from phpkg.db.generations import resolve_db_path

    src = resolve_db_path(db_path)
    tmpdir = tempfile.mkdtemp(prefix="cake-kg-snapshot-")
    snap = Path(tmpdir) / "snapshot.db"
    shutil.copy2(src, snap)
    try:
        yield get_connection(get_db(str(snap), read_only=True))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


@contextmanager
def open_for_write(db_path: str | Path, log: Callable[[str], None] | None = None):
    """
    A fresh generation to write summaries into, promoted on clean exit.

    Same mechanism `phpkg index` uses, so this works with an MCP server
    live. Keep the body short: the window between seeding and promoting is
    where a concurrent index run's work could be lost -- which is exactly why
    `apply` is a separate command from `next` rather than one long session.
    """
    from phpkg.config import get_config
    from phpkg.db.connection import get_connection, get_db
    from phpkg.db.generations import store_for_db_path

    store = store_for_db_path(db_path)
    # Snapshot the marker before allocating: summarize does not reindex, so the
    # promoted marker must keep reporting when the *index* last ran.
    prior = store.read_marker()
    generation = store.allocate(seed_from_current=True)
    if log:
        log(f"  writing into {generation.name}")

    conn = get_connection(get_db(str(generation.path)))
    # Idempotent, and the only thing that adds Method.summary /
    # Module.description to a graph indexed before those migrations existed.
    from phpkg.db.schema import init_schema

    init_schema(conn)
    yield conn
    del conn

    store.promote(
        generation,
        inherit=prior,
        extra={"summarized_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")},
    )
    store.gc(get_config().database.keep_generations)
    if log:
        log(f"  [green]promoted {generation.name}[/green]")


# ---------------------------------------------------------------------------
# Selection: which methods actually need summarizing
# ---------------------------------------------------------------------------
@dataclass
class MethodTarget:
    node_id: str
    name: str
    class_name: str
    file_path: str
    start_line: int
    end_line: int
    source_key: str


def _s(value) -> str:
    """
    Kuzu results arrive via pandas, where a missing string is NaN -- which is
    truthy, so a plain `if value` guard passes it straight through to
    `.split()` and an AttributeError.
    """
    if value is None or value != value:  # NaN is the only value != itself
        return ""
    return str(value)


def has_column(conn, table: str, column: str) -> bool:
    df = conn.execute(f"CALL TABLE_INFO('{table}') RETURN *").get_as_df()
    return column in df["name"].tolist()


def select_methods_for_summary(
    conn, module_name: str, limit: int = 5000
) -> list[MethodTarget]:
    """
    Methods in `module_name` with no summary yet.

    Reaches the module's methods through the same path Pass 2's links use:
    class -[:IN_MODULE]-> Module, class -[:HAS_METHOD]-> Method.
    """
    # A graph indexed before the summary migration has no such column at all;
    # that means nothing is summarized, not that the query should explode.
    unsummarized = (
        "meth.summary IS NULL OR meth.summary = ''"
        if has_column(conn, "Method", "summary")
        else "true"
    )
    df = conn.execute(
        "MATCH (c)-[:IN_MODULE]->(:Module {name: $m}), "
        "(c)-[:HAS_METHOD]->(meth:Method) "
        f"WHERE {unsummarized} "
        "RETURN DISTINCT meth.node_id AS id, meth.name AS name, "
        "meth.class_name AS class_name, meth.file_path AS file_path, "
        "meth.start_line AS start_line, meth.end_line AS end_line, "
        "meth.source_key AS source_key "
        "LIMIT " + str(limit),
        {"m": module_name},
    ).get_as_df()
    return [
        MethodTarget(
            node_id=_s(r["id"]), name=_s(r["name"]), class_name=_s(r["class_name"]),
            file_path=_s(r["file_path"]), start_line=int(r["start_line"] or 0),
            end_line=int(r["end_line"] or 0), source_key=_s(r["source_key"]),
        )
        for _, r in df.iterrows()
    ]


def resolve_abs_path(target: MethodTarget, repo_roots: dict[str, str]) -> str:
    """
    CakePHP File nodes store absolute paths; Laravel ones store paths
    relative to that repo's root. `repo_roots` is {repo_name: abs_root},
    the same thing RepoRouter already knows.
    """
    if os.path.isabs(target.file_path):
        return target.file_path
    repo_name = target.source_key.split(":", 1)[0] if target.source_key else ""
    root = repo_roots.get(repo_name, "")
    return str(Path(root) / target.file_path) if root else target.file_path


def slice_method_body(target: MethodTarget, repo_roots: dict[str, str]) -> str:
    """The method's source text, bounded to MAX_METHOD_CHARS."""
    abs_path = resolve_abs_path(target, repo_roots)
    try:
        with open(abs_path, errors="replace") as f:
            lines = f.readlines()
    except OSError as e:
        logger.debug("could not read %s: %s", abs_path, e)
        return ""
    body = "".join(lines[max(0, target.start_line - 1) : target.end_line])
    if len(body) > MAX_METHOD_CHARS:
        body = body[:MAX_METHOD_CHARS] + "\n... (truncated for summarization)"
    return body


# ---------------------------------------------------------------------------
# Pass 1: batched per-method summarization
# ---------------------------------------------------------------------------
def build_work_batch(
    targets: list[MethodTarget],
    repo_roots: dict[str, str],
    module_name: str = "",
) -> dict:
    """
    A self-describing JSON work batch for the agent to summarize.

    Carries the instruction alongside the items so the file is meaningful on
    its own -- it can be handed to a subagent, committed, or picked up in a
    later session without the surrounding conversation.
    """
    items = []
    for t in targets:
        body = slice_method_body(t, repo_roots)
        if not body.strip():
            continue
        items.append(
            {
                "id": t.node_id,
                "class": t.class_name,
                "method": t.name,
                "file": t.file_path,
                "lines": f"{t.start_line}-{t.end_line}",
                "code": body,
            }
        )
    return {
        "module": module_name,
        "instruction": METHOD_INSTRUCTION,
        "reply_format": {"<id>": "<one sentence>"},
        "count": len(items),
        "items": items,
    }


def load_summaries(path: str | Path) -> dict[str, str]:
    """
    Read agent-written summaries: {id: sentence} JSON, JSONL, or a work batch
    echoed back with a `summary` on each item.

    Tolerant about shape because the agent hand-writes this file; strict about
    content, so a malformed entry is reported rather than silently dropped.
    """
    text = Path(path).read_text().strip()
    if not text:
        return {}

    out: dict[str, str] = {}

    def take(key, value) -> None:
        key, value = _s(key).strip(), _s(value).strip()
        if key and value:
            out[key] = value

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # JSONL: one {"id": ..., "summary": ...} per line.
        for lineno, line in enumerate(text.splitlines(), 1):
            line = line.strip().rstrip(",")
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as e:
                raise ValueError(f"{path}:{lineno} is neither JSON nor JSONL: {e}") from e
            if isinstance(row, dict) and "id" in row:
                take(row["id"], row.get("summary", ""))
            elif isinstance(row, dict):
                for k, v in row.items():
                    take(k, v)
        return out

    if isinstance(data, dict) and "items" in data:  # work batch echoed back
        for item in data["items"]:
            take(item.get("id"), item.get("summary", ""))
    elif isinstance(data, dict):  # the expected {id: sentence}
        for k, v in data.items():
            take(k, v)
    elif isinstance(data, list):
        for row in data:
            if isinstance(row, dict):
                take(row.get("id"), row.get("summary", ""))
    else:
        raise ValueError(f"{path}: expected a JSON object mapping id -> sentence")

    return out


def build_module_prompt(
    module_name: str, summaries: list[dict], links: "ModuleLinks"
) -> str:
    """The Pass 2 brief: method summaries plus the mechanical link list."""
    lines = [f"- {s['class_name']}::{s['method']}: {s['summary']}" for s in summaries[:200]]
    link_lines = [f"- calls into {m} ({n} call sites)" for m, n in links.calls_out.items()]
    link_lines += [
        f"- shares table(s) {', '.join(t)} with {m}" for m, t in links.shares_tables.items()
    ]
    return (
        f"{MODULE_INSTRUCTION}\n\nModule: {module_name}\n\n"
        f"Method summaries ({len(summaries)}):\n" + "\n".join(lines) +
        "\n\nCross-module relationships (mechanically derived from the graph):\n" +
        ("\n".join(link_lines) if link_lines else "(none detected)")
    )


def write_summaries(
    conn, summaries: dict[str, str], batch_size: int = 500
) -> tuple[int, list[str]]:
    """
    Batched write of {node_id: summary} onto Method.summary.

    Returns (written, unknown_ids). The ids are agent-authored, so a mangled
    or hallucinated one is a live failure mode -- MATCH simply finds nothing
    and the SET is a silent no-op. Counting the rows we *sent* would report
    those as written, so the matches are counted explicitly instead.
    """
    written = 0
    unknown: list[str] = []
    items = list(summaries.items())
    for i in range(0, len(items), batch_size):
        chunk = items[i : i + batch_size]
        ids = [nid for nid, _ in chunk]
        found = set(
            conn.execute(
                "UNWIND $ids AS id MATCH (m:Method {node_id: id}) "
                "RETURN m.node_id AS id",
                {"ids": ids},
            ).get_as_df()["id"].tolist()
        )
        unknown.extend(nid for nid in ids if nid not in found)
        rows = [{"id": nid, "summary": s} for nid, s in chunk if nid in found]
        if rows:
            conn.execute(
                "UNWIND $rows AS row MATCH (m:Method {node_id: row.id}) "
                "SET m.summary = row.summary",
                {"rows": rows},
            )
        written += len(rows)
    return written, unknown


# ---------------------------------------------------------------------------
# Pass 2: mechanical links + one narrative call per module
# ---------------------------------------------------------------------------
@dataclass
class ModuleLinks:
    calls_out: dict[str, int] = field(default_factory=dict)  # other module -> call count
    shares_tables: dict[str, list[str]] = field(default_factory=dict)  # other module -> tables


def compute_module_links(conn, module_name: str) -> ModuleLinks:
    """Cross-module CALLS_METHOD and shared-table edges. Pure Cypher, no LLM."""
    links = ModuleLinks()

    calls_df = conn.execute(
        "MATCH (c)-[:IN_MODULE]->(:Module {name: $m}), "
        "(c)-[:HAS_METHOD]->(:Method)-[:CALLS_METHOD]->(om:Method)"
        "<-[:HAS_METHOD]-(oc)-[:IN_MODULE]->(other:Module) "
        "WHERE other.name <> $m "
        "RETURN other.name AS module, count(*) AS n",
        {"m": module_name},
    ).get_as_df()
    for _, r in calls_df.iterrows():
        links.calls_out[r["module"]] = int(r["n"])

    my_tables = conn.execute(
        "MATCH (c)-[:IN_MODULE]->(:Module {name: $m}), "
        "(c)-[:HAS_METHOD]->(:Method)-[:READS_TABLE|WRITES_TABLE]->(t:DbTable) "
        "RETURN DISTINCT t.name AS tbl",
        {"m": module_name},
    ).get_as_df()
    for table in my_tables["tbl"].tolist() if not my_tables.empty else []:
        other_df = conn.execute(
            "MATCH (oc)-[:IN_MODULE]->(other:Module), "
            "(oc)-[:HAS_METHOD]->(:Method)-[:READS_TABLE|WRITES_TABLE]->(t:DbTable {name: $t}) "
            "WHERE other.name <> $m "
            "RETURN DISTINCT other.name AS module",
            {"t": table, "m": module_name},
        ).get_as_df()
        for other in other_df["module"].tolist() if not other_df.empty else []:
            links.shares_tables.setdefault(other, []).append(table)

    return links


def gather_method_summaries(conn, module_name: str, limit: int = 300) -> list[dict]:
    df = conn.execute(
        "MATCH (c)-[:IN_MODULE]->(:Module {name: $m}), "
        "(c)-[:HAS_METHOD]->(meth:Method) "
        "WHERE meth.summary IS NOT NULL AND meth.summary <> '' "
        "RETURN c.name AS class_name, meth.name AS method, meth.summary AS summary "
        "LIMIT " + str(limit),
        {"m": module_name},
    ).get_as_df()
    return df.to_dict("records")


def write_module_description(conn, module_name: str, description: str) -> None:
    """
    Standalone SET, deliberately outside the extractor/GraphWriter path.

    Module is shared and never purged, so this must never be reachable from
    the normal index MERGE...SET flow -- see ModuleNode's docstring.
    """
    conn.execute(
        "MATCH (mo:Module {name: $m}) SET mo.description = $d",
        {"m": module_name, "d": description},
    )


# ---------------------------------------------------------------------------
# Markdown emission
# ---------------------------------------------------------------------------
def emit_module_markdown(
    conn, module_name: str, description: str, links: ModuleLinks, out_dir: str | Path
) -> Path:
    """Write .cake-kg/graft/<slug>.md -- the human/agent-readable artifact."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = module_name.replace("/", "_")
    path = out_dir / f"{slug}.md"

    summaries = gather_method_summaries(conn, module_name, limit=1000)
    by_class: dict[str, list[dict]] = {}
    for s in summaries:
        by_class.setdefault(s["class_name"], []).append(s)

    lines = [f"# {module_name}", ""]
    if description:
        lines += [description, ""]

    if links.calls_out or links.shares_tables:
        lines += ["## Links", ""]
        for m, n in sorted(links.calls_out.items(), key=lambda kv: -kv[1]):
            lines.append(f"- **calls into** `{m}` ({n} call sites)")
        for m, tables in links.shares_tables.items():
            lines.append(f"- **shares table(s)** {', '.join(f'`{t}`' for t in tables)} with `{m}`")
        lines.append("")

    lines += ["## Symbols", ""]
    for class_name in sorted(by_class):
        lines.append(f"### {class_name}")
        for s in sorted(by_class[class_name], key=lambda x: x["method"]):
            lines.append(f"- `{s['method']}` — {s['summary']}")
        lines.append("")

    path.write_text("\n".join(lines))
    return path
