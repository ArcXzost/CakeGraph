# AGENTS.md — phpkg Tool Reference for AI Agents

## Overview

phpkg provides a CakePHP-aware knowledge graph with 22+ tools accessible via MCP.
The graph is stored in an embedded KuzuDB database — no external server required.

Supports **CakePHP 2, 3, 4, and 5** with framework-aware indexing.

## Configuration

Place a `phpkg.yaml` in your project root (or `~/.config/phpkg/config.yaml`):

```yaml
# phpkg.yaml
project:
    root: /path/to/your-project
    cake_version: 2 # Auto-detected if omitted
    cakephp_core_path: /usr/share/php/Cake_2.10 # External Cake core

database:
    path: .phpkg/graph.db

mcp:
    read_only: true # Prevents lock conflicts with indexer
```

## Available Tools

### Lookup

| Tool                  | Purpose                         | Key Args                  |
| --------------------- | ------------------------------- | ------------------------- |
| `get_symbol`          | Find a symbol by name/FQN/ID    | `name`, `node_type`, `by` |
| `get_file`            | Get file info + defined symbols | `path`                    |
| `get_class_hierarchy` | Inheritance chain up/down       | `class_name`, `node_type` |

### Navigation

| Tool               | Purpose                         | Key Args                                  |
| ------------------ | ------------------------------- | ----------------------------------------- |
| `get_callers`      | Who calls this method?          | `method_name`, `class_name`               |
| `get_callees`      | What does this method call?     | `method_name`, `class_name`               |
| `get_dependencies` | Outgoing deps                   | `symbol_name`, `node_type`                |
| `get_dependents`   | Incoming deps                   | `symbol_name`, `node_type`                |
| `get_data_flow`    | ⭐ Trace data through the graph | `start_symbol`, `start_type`, `max_depth` |

### Impact

| Tool                | Purpose                       | Key Args                                |
| ------------------- | ----------------------------- | --------------------------------------- |
| `blast_radius`      | What breaks if I change this? | `symbol_name`, `node_type`, `max_depth` |
| `find_dead_code`    | Unreferenced symbols          | `node_type`                             |
| `coupling_analysis` | Most-connected symbols        | `node_type`                             |

### Search

| Tool             | Purpose                        | Key Args                     |
| ---------------- | ------------------------------ | ---------------------------- |
| `search_symbols` | Keyword/semantic/hybrid search | `query`, `mode`, `node_type` |
| `find_pattern`   | Substring match                | `pattern`, `node_type`       |
| `search_by_type` | List all of a type             | `node_type`                  |

### CakePHP-Specific

| Tool                     | Purpose                           | Key Args               |
| ------------------------ | --------------------------------- | ---------------------- |
| `get_controller_action`  | Controller + actions + components | `controller`, `action` |
| `get_model_associations` | belongsTo/hasMany/etc.            | `model_name`           |
| `get_route_handler`      | URL → controller::action          | `route_path`           |
| `get_template_vars`      | Variables passed to template      | `controller`, `action` |
| `get_behaviors`          | Model behaviors                   | `model_name`           |
| `get_plugin_namespace`   | Plugin symbols                    | `plugin_name`          |

### Meta

| Tool               | Purpose                   | Key Args |
| ------------------ | ------------------------- | -------- |
| `graph_stats`      | Node counts, index status | —        |
| `list_communities` | Code communities          | `limit`  |
| `health_check`     | System health             | —        |

## Node Types

| Type         | CakePHP Version | Description                      |
| ------------ | --------------- | -------------------------------- |
| File         | All             | Any indexed file                 |
| Controller   | All             | Controller classes               |
| Action       | All             | Controller action methods        |
| OrmTable     | 3+              | ORM Table classes                |
| **Model**    | **2**           | **AppModel-based models**        |
| Entity       | 3+              | Entity classes                   |
| Behavior     | All             | Behavior classes                 |
| Component    | All             | Component classes                |
| Helper       | All             | Helper classes                   |
| ViewTemplate | All             | View template files              |
| Element      | All             | Element template files           |
| Route        | All             | Route definitions                |
| Plugin       | All             | Plugin namespaces                |
| Middleware   | 3+              | Middleware classes               |
| Event        | All             | Event dispatches/listeners       |
| Method       | All             | Any class method                 |
| Cell         | 3+              | Cell classes                     |
| Command      | 3+              | CLI Command classes              |
| **Shell**    | **2**           | **CakePHP 2 Shell classes**      |
| **Task**     | **2**           | **CakePHP 2 Shell Task classes** |
| TestCase     | All             | Test case classes                |
| Community    | All             | Community detection clusters     |

## CLI Commands

| Command                | Purpose                  | Example                                     |
| ---------------------- | ------------------------ | ------------------------------------------- |
| `phpkg index`        | Index project into graph | `phpkg index /path/to/your-project`        |
| `phpkg serve`        | Start MCP server         | `phpkg serve --db /path/to/graph.db`      |
| `phpkg watch`        | Watch for changes        | `phpkg watch /path/to/your-project`        |
| `phpkg status`       | Show graph stats         | `phpkg status /path/to/your-project`       |
| `phpkg query`        | Search graph             | `phpkg query "Margin" --type Model`       |
| `phpkg blast-radius` | Impact analysis          | `phpkg blast-radius "save" --type Method` |
| `phpkg dead-code`    | Find unused symbols      | `phpkg dead-code --type Method`           |
| `phpkg coupling`     | Coupling analysis        | `phpkg coupling --type Controller`        |
| `phpkg data-flow`    | Trace data flow          | `phpkg data-flow "index" --type Action`   |
| `phpkg ide-helpers`  | Generate IDE helpers     | `phpkg ide-helpers --all`                 |

## IDE Helper Generation

`phpkg ide-helpers --all` generates:

| File                 | Purpose                                               |
| -------------------- | ----------------------------------------------------- |
| `.phpstorm.meta.php` | Maps `ClassRegistry::init('Model')` → return type     |
| `_ide_models.php`    | `@property` annotations for model associations        |
| `_ide_helpers.php`   | `@property` annotations for components on controllers |

## Workflow Tips

1. Start with `phpkg status` to check what's indexed
2. Use `search_symbols` to find what you need
3. Use `get_data_flow` to understand how code connects
4. Use `blast_radius` before making changes
5. Use `phpkg ide-helpers --all` after indexing for IDE autocompletion
6. CakePHP 2 projects: set `cake_version: 2` in config for proper detection
