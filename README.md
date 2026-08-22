# cake-kg

**CakePHP Knowledge Graph + MCP Server**

A local-first, zero-server knowledge graph tool that indexes a CakePHP codebase into a structural graph database and exposes it to AI coding agents through a Model Context Protocol (MCP) server.

## Quick Start

```bash
# Install
uv sync

# Index a CakePHP project
cake-kg index /path/to/cakephp-project

# Start the MCP server (stdio for local agents)
cake-kg serve

# Check graph status
cake-kg status /path/to/cakephp-project

# Search the graph
cake-kg query "ArticlesController" --type Controller
```

## Features

- **22 MCP tools** for AI coding agents
- **CakePHP convention awareness** — resolves associations, routes, templates, behaviors, components, helpers, and plugin namespaces automatically
- **Incremental indexing** with xxhash64 change detection
- **Live file watching** with watchdog
- **Hybrid search** — BM25 keyword + NVIDIA NIM vector search + RRF fusion
- **Community detection** — Leiden clustering via graspologic
- **Zero server** — embedded KuzuDB, no external database needed

## Architecture

```
cake-kg/
├── cake_kg/
│   ├── cli.py                  # Click CLI (index, watch, serve, status, query)
│   ├── indexer/
│   │   ├── parser.py           # tree-sitter PHP parser
│   │   ├── extractor.py        # AST → nodes/edges
│   │   ├── walker.py           # File walker + watchdog
│   │   ├── graph_writer.py     # KuzuDB MERGE writer
│   │   ├── community.py        # Leiden community detection
│   │   ├── embeddings.py       # NVIDIA NIM embedding client
│   │   ├── search_index.py     # BM25 + vector + RRF
│   │   └── resolver/
│   │       ├── inflector.py    # CakePHP Inflector port
│   │       ├── associations.py # ORM association resolver
│   │       ├── routes.py       # Convention routing
│   │       ├── views.py        # View template binder
│   │       ├── mixins.py       # Behavior/Component/Helper
│   │       └── plugins.py      # Plugin namespace resolver
│   ├── db/
│   │   ├── schema.py           # KuzuDB DDL (18 tables, 21 rels)
│   │   ├── connection.py       # DB connection factory
│   │   └── queries.py          # Cypher query templates
│   ├── mcp_server/
│   │   ├── server.py           # FastMCP server
│   │   ├── formatters.py       # Response formatting
│   │   └── tools/              # 22 tool definitions
│   └── models/
│       ├── nodes.py            # Pydantic node models
│       └── edges.py            # Pydantic edge models
```

## MCP Tools (22)

### Lookup
- `get_symbol` — Look up a symbol by name, FQN, or ID
- `get_file` — Get file info and contained symbols
- `get_class_hierarchy` — Trace inheritance chains

### Navigation
- `get_callers` — Find all callers of a method
- `get_callees` — Find all methods called by a method
- `get_dependencies` — Outgoing dependencies
- `get_dependents` — Incoming dependencies
- `get_data_flow` — **Flagship** — trace data flow through the graph

### Impact Analysis
- `blast_radius` — Blast radius of changing a symbol
- `find_dead_code` — Find unreferenced symbols
- `coupling_analysis` — Measure component coupling

### Search
- `search_symbols` — Keyword/semantic/hybrid search
- `find_pattern` — Substring pattern matching
- `search_by_type` — List all symbols of a type

### CakePHP
- `get_controller_action` — Controller + actions + bindings
- `get_model_associations` — ORM associations (belongsTo, hasMany, etc.)
- `get_route_handler` — Find handler for a URL route
- `get_template_vars` — Template variables set by an action
- `get_behaviors` — Behaviors attached to a model
- `get_plugin_namespace` — Symbols within a plugin

### Meta
- `graph_stats` — Node counts and index status
- `list_communities` — Detected code communities
- `health_check` — System health

## Embeddings (Optional)

To enable semantic search, set the NVIDIA API key:

```bash
export NVIDIA_API_KEY=nvapi-...
cake-kg index /path/to/project --embeddings
```

This uses `nvidia/llama-nemotron-embed-1b-v2` (2048-dim) via the NVIDIA NIM API. The tool is fully functional without embeddings using BM25 keyword search.

## MCP Server Configuration

### Claude Code / Cursor

```json
{
  "mcpServers": {
    "cake-kg": {
      "command": "cake-kg",
      "args": ["serve"]
    }
  }
}
```

### Remote (HTTP)

```bash
cake-kg serve --transport streamable-http --port 8765
```

## License

MIT
