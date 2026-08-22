# phpkg

![Python](https://img.shields.io/badge/Python-3.10–3.13-3776AB?logo=python&logoColor=white)
![Kuzu](https://img.shields.io/badge/KuzuDB-embedded-F5A623)
![tree-sitter](https://img.shields.io/badge/tree--sitter-PHP-000000)
![MCP](https://img.shields.io/badge/MCP-36%20tools-6E56CF)
![CakePHP](https://img.shields.io/badge/CakePHP-2%20%2F%203-D33C43?logo=cakephp&logoColor=white)
![Laravel](https://img.shields.io/badge/Laravel-FF2D20?logo=laravel&logoColor=white)
![Claude Code](https://img.shields.io/badge/Claude%20Code-plugin-D97757)
![License](https://img.shields.io/badge/License-MIT-green)

**A code knowledge graph for large legacy PHP monoliths — CakePHP 2/3 and Laravel — served to coding agents over MCP.**

---

## The Problem

Legacy PHP defeats both of an AI agent's usual moves at once.

> **The files are too big to read, and the symbol names are too repetitive to grep.**

Measured on the production monolith this was built against:

| File | Lines | Tokens to read it | `get_file` method index | Saving |
|---|---:|---:|---:|---:|
| `OrderRepository.php` | 34,053 | ~447,000 | **4,249** | 99.0% |
| `PaymentsController.php` | 30,267 | ~399,500 | — | — |
| `UsersController.php` | 18,395 | ~212,700 | **10,427** | 95.1% |

Reading *one* of those files exhausts an entire context window. And the fallback
doesn't work either: **279** methods in that codebase are named `index`, 230
`add`, 211 `edit`. `grep "function index"` returns 279 hits with no way to rank
them.

So the agent burns its context reading the wrong file, or guesses.

---

## What This Is

1. **Parses** the codebase once with tree-sitter — no PHP runtime required.
2. **Resolves** framework structure that isn't in the syntax: CakePHP's
   convention-loaded models, Laravel's container bindings and route files.
3. **Joins both applications** on the physical database tables they share.
4. **Stores** it in an embedded KuzuDB graph — 60k nodes, 100k edges, no server.
5. **Serves** 36 MCP tools so the agent asks precise questions instead of reading.

```
get_symbol("applyScheme")     → file + exact start_line/end_line   (~200 tokens)
get_callers("applyScheme")    → real CALLS_METHOD edges, not text matches
table_consumers("orders")     → every reader/writer, across BOTH stacks
blast_radius("applyScheme")   → what breaks if you change it
```

### Why This Matters

- **Answers survive re-reading.** A line range is ground truth; a grep hit is a guess.
- **Ambiguity is resolved, not ranked.** `get_callers` uses call edges, not string matching.
- **The database is a first-class node type**, so impact analysis crosses application boundaries.
- **No cloud, no API key.** Indexing and serving are entirely local.

---

## Architecture

```mermaid
flowchart LR
    SRC[PHP source] --> TS["tree-sitter<br/>AST per file"]
    TS --> CAKE["CakePHP resolver<br/>conventions"]
    TS --> LAR["Laravel resolver<br/>declarations"]
    CAKE --> G[("KuzuDB<br/>60k nodes / 100k edges")]
    LAR --> G
    CAKE -.->|physical table names| DBT[DbTable nodes]
    LAR -.->|physical table names| DBT
    DBT --> G
    G --> MCP["MCP server<br/>36 tools"]
    MCP --> AGENT["Claude Code · opencode<br/>Cursor · Zed · Codex"]

    classDef db fill:#F5A623,stroke:#333,color:#000
    classDef join fill:#6E56CF,stroke:#333,color:#fff
    class G db
    class DBT join
```

The two resolvers exist because the stacks establish structure in **opposite
directions**. CakePHP 2 infers it from naming conventions at runtime; Laravel
declares it explicitly in route files and service providers. One resolver cannot
do both well.

---

## Why not a generic code-graph tool?

There are good general-purpose code knowledge graphs — [GitNexus](https://github.com/abhigyanpatwari/GitNexus)
(tree-sitter + KuzuDB in the browser, 12 languages, MCP-native),
[CodeGraphContext](https://github.com/codegraphcontext/codegraphcontext) (CLI +
MCP, pluggable FalkorDB/Kuzu/Neo4j backends),
[codegraph-mcp](https://glama.ai/mcp/servers/Ritesh-977/codegraph-mcp) and
[graph-codebase-mcp](https://github.com/eric050828/graph-codebase-mcp) (Neo4j +
embeddings). If you have a modern polyglot repo, **use one of those** — they
cover more languages than phpkg ever will, and GitNexus in particular needs no
install at all.

They struggle on a legacy PHP monolith for one specific, structural reason:

> **A generic AST indexer can only resolve what is syntactically present.
> CakePHP 2 expresses almost none of its structure syntactically.**

There is no `import`, no `use`, no constructor injection to follow:

```php
class OrdersController extends AppController {
    public $uses = array('Order');           // a string in an array
    public function index() {
        $this->Order->recent();              // ← no syntactic link to Order.php
    }
}
```

`$this->Order` is a property that never gets assigned anywhere. It's populated at
runtime by convention, from a string. A generic resolver keyed on imports and
explicit calls sees an unresolvable property access on `$this` and drops the
edge. Do that across a 10,000-file monolith and the call graph quietly hollows
out — you get a graph that *looks* populated but answers "no callers" for code
with fifty of them, which is indistinguishable from dead code.

Laravel has the mirror-image problem: `app(SchemeService::class)` is a function
call, not a dependency edge, unless something teaches the indexer what the
container does.

### How much of the graph this accounts for

Measured on the production graph — every edge type that a purely syntactic
indexer cannot produce:

| | Edges | |
|---|---:|---|
| **Framework-semantic** | **40,665** | **40.6%** |
| Generic AST-shaped (calls, extends, implements) | 59,409 | 59.4% |

Broken down, the largest contributors:

| Edge | Count | Requires knowing… |
|---|---:|---|
| `READS_TABLE` | 10,245 | CakePHP `$useTable` conventions, Laravel `DB::table` |
| `RESOLVES_FROM_CONTAINER` | 9,728 | Laravel's service container |
| `HANDLES_ROUTE` | 4,856 | route files → `Controller@method` |
| `DECLARES_ROUTE` | 3,780 | `RouteServiceProvider` chain |
| `ROUTE_TO_ACTION` | 3,598 | CakePHP routing conventions |
| `WRITES_TABLE` | 1,783 | which calls mutate |
| `USES_FACADE` | 1,757 | Laravel facade aliases |
| `MAPS_TO_TABLE` | 1,607 | model→table inflection rules |

**Two out of every five edges in this graph do not exist in an AST.** They are
the ones that answer "what breaks if I change this."

### The cross-stack question nobody else asks

Legacy PHP estates rarely contain one application. They contain the monolith
*and* the newer framework someone added beside it — both reading the same
database. In the reference codebase, **703 of 890 physical tables are touched by
both stacks.**

That produces a failure no single-application graph can see: CakePHP writes a
row, Laravel's repository reads it and misinterprets it. Every tool above models
one application at a time. phpkg makes the physical table a node type, so:

```
cross_stack_blast_radius("OrderRepository", node_type="Repository")
  → HIGH risk: writes `orders`, which 4 CakePHP models also read
```

### Honest comparison

| | phpkg | GitNexus | CodeGraphContext | codegraph-mcp |
|---|---|---|---|---|
| Languages | PHP only | 12 | Multiple | Multiple |
| Install | `uv tool install` / plugin | none (browser) | CLI | CLI + Neo4j |
| Database | Kuzu (embedded) | Kuzu WASM | Falkor/Kuzu/Neo4j | Neo4j |
| CakePHP conventions | ✅ | ❌ | ❌ | ❌ |
| Laravel container/routes | ✅ | ❌ | ❌ | ❌ |
| DB tables as nodes | ✅ | ❌ | ❌ | ❌ |
| Two apps, one graph | ✅ | ❌ | ❌ | ❌ |
| Reindex while serving | ✅ | n/a | ❌ | ❌ |
| Interactive graph UI | ❌ | ✅ | ❌ | ❌ |
| Runs in a browser | ❌ | ✅ | ❌ | ❌ |

**Choose phpkg** if your problem is a large CakePHP or Laravel codebase — the
narrower the framework focus, the more of its structure gets modelled.
**Choose a generic tool** for anything polyglot, or if you want zero install and
a visual graph.

---

## Quick Start

### Claude Code (plugin: MCP + skill + hooks + commands)

```
/plugin marketplace add ArcXzost/phpkg
/plugin install phpkg@phpkg
```

Then in your PHP project:

```
/phpkg-setup
```

Detects your stacks, builds the graph, verifies it. No Python setup — the plugin
bootstraps its own environment via `uv`.

### Any other agent (opencode, Cursor, Zed, Codex…)

```bash
uv tool install phpkg          # or: pipx install phpkg
phpkg init && phpkg index      # in your PHP project
phpkg mcp-config opencode --write
```

`mcp-config` supports `claude-code`, `opencode`, `cursor`, `zed`, `codex`,
`generic`, and merges into existing config rather than overwriting it.

---

## Usage

```bash
phpkg init          # detect stacks, write phpkg.yaml
phpkg index         # build the graph
phpkg watch         # incremental reindex on file changes
phpkg serve         # start the MCP server
phpkg status        # generation, index age, node/edge counts
phpkg summarize     # plain-English summaries (below)
phpkg mcp-config    # emit MCP config for a given agent
```

### What gets indexed

| Stack | Node types |
|---|---|
| **CakePHP 2/3** | Controllers, actions, models, behaviors, components, helpers, templates, routes, shells |
| **Laravel** | Controllers, Eloquent models, repositories, services, providers, routes, form requests, observers, container bindings |
| **Shared** | `DbTable` — the join between stacks |

### Reindexing while the server is live

Kuzu takes an exclusive cross-process lock *even read-only*, so "server running"
and "indexer running" cannot share a database file. phpkg writes each run to a
new **generation** and atomically flips a marker; the live server reopens on its
next tool call. `phpkg index` is safe at any time; `phpkg watch` is safe to leave
running.

### Semantic summaries (optional, no API key)

The graph knows *where* a method is and *what calls it* — never *what it does*.
`phpkg summarize` fills that in, and **your agent writes the prose**, so there is
no API key and no per-run cost:

```bash
phpkg summarize next <module> -o batch.json   # methods + source out
#   agent writes {id: sentence} into answers.json
phpkg summarize apply answers.json            # summaries in
```

Summaries survive reindexing for unchanged methods. Read them back with
`describe_symbol` / `describe_module`. Module-level *links* (cross-module calls,
shared tables) are derived mechanically from existing edges — free, and correct
before any summarizing happens.

---

## Configuration

`phpkg init` writes `phpkg.yaml`. Detection reads composer.json constraints and
layout markers; it never infers a CakePHP major version from a directory name,
because the wrong extractor produces a confidently *empty* graph rather than an
error. If detection reports `ambiguous`, set `stack:` yourself.

```yaml
repos:
  - name: legacy-monolith
    root: .
    stack: cake2          # cake2 | cake3 | laravel
    app_path: app
    exclude: [app/Vendor, vendor, app/tmp]
  - name: api
    root: app/laravel     # nested apps are normal
    stack: laravel
    app_path: app
    psr4: { "App\\": "app/" }
```

## When *not* to use it

Grep is still correct for string literals, config values, comments, migrations
and template bodies — anything that isn't a PHP symbol. phpkg replaces grep for
**structure**, not for text. The bundled skill says so explicitly, so the agent
doesn't over-apply it.

## Requirements

Python 3.10–3.13. Kuzu and tree-sitter publish no 3.14 wheels yet, which is why
`requires-python` caps there. No PHP runtime needed — parsing is static.

## Testing

```bash
uv run pytest tests -q
uv run ruff check phpkg tests
```

CI runs the 3.10–3.13 matrix plus a **clean-install job** that builds the wheel,
installs it with freshly resolved dependencies, and indexes a real project. That
job exists because the dev tree pins dependencies via `uv.lock` and therefore
structurally cannot catch a break introduced by a *newer* release of one — which
is exactly how xxhash 4.0 once produced a silently empty graph under a success
tick.

## Releasing

PyPI Trusted Publishing (OIDC) — no API token stored anywhere.

```bash
git tag v0.1.0 && git push origin v0.1.0
```

## Technology

- **tree-sitter** — PHP parsing, no runtime required
- **KuzuDB** — embedded property graph, Cypher queries
- **FastMCP** — MCP server
- **graspologic / networkx** — Leiden community detection
- **rank-bm25** — lexical symbol search
- **Pydantic** — node/edge schema

## Status & Contributing

Beta. Built against a ~60k-node, ~100k-edge production monolith; broader
framework-version coverage is where outside testing helps most. Issues and PRs
welcome — especially CakePHP 3/4 and non-standard Laravel layouts.

## License

MIT
