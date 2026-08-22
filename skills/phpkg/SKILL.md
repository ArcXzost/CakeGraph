---
name: phpkg
description: Navigate and trace code in large CakePHP (2/3) and Laravel codebases WITHOUT grep or reading huge files. Use whenever you need to find where something is defined, who calls a method, what a file contains, what a route maps to, what tables code touches, what a change will break, or what depends on what. Trigger on "where is", "who calls", "find usages", "find all references", "trace", "what calls this", "what breaks if", "blast radius", "impact of changing", "what handles this URL", "who touches this table", "search the codebase", "find the method/model/controller/repository", or any impulse to grep/rg/find or read a Controller/Model/Repository file in a PHP project that has a phpkg graph.
---

# phpkg — query the code graph instead of grepping

Legacy PHP codebases defeat both of an agent's usual moves. Files are too big to
read, and symbol names are too repetitive to grep. Real numbers from the
codebase this was built against:

| File | Lines | Tokens to read | `get_file` method index | Saving |
|---|---|---|---|---|
| `OrderRepository.php` | 34,053 | ~447,000 | **4,249** | 99.0% |
| `PaymentsController.php` | 30,267 | ~399,500 | — | — |
| `UsersController.php` | 18,395 | ~212,700 | **10,427** | 95.1% |
| `User.php` | 7,983 | ~76,800 | **2,553** | 96.7% |

Reading *one* of those can consume an entire context window. And grep can't
disambiguate: in that same codebase **279** methods are named `index`, 230
`add`, 211 `edit`. `grep "function index"` returns 279 hits with no ranking.

**Call `health_check` once per session before trusting any result.** It reports
index age and flags a nodes-but-no-edges graph explicitly. A stale or broken
index is the one thing that makes everything below quietly wrong — it returns
"no callers" rather than an error, which reads exactly like "this is dead code".

---

## Reach for this instead of that

Indexed by what you were *about* to type:

| About to run | Use instead |
|---|---|
| `grep -rn "function getFoo"` | `get_symbol(name="getFoo")` → file + `start_line`/`end_line` |
| `grep -rn "class FooController"` | `get_symbol(name="FooController", node_type="Controller")` |
| `grep -rn "\->getFoo("` (find callers) | `get_callers(method_name="getFoo", class_name="Foo")` |
| `grep -rn "Foo" --include=*.php` (fuzzy hunt) | `search_symbols(query="Foo")` or `find_pattern(pattern="Foo")` |
| **Reading a Controller/Model/Repository** to list its methods | `get_file(path=...)` → every method with line ranges |
| `grep -n "function bar" Big.php` then reading around it | `get_symbol` → `Read(file, offset=start_line, limit=end_line-start_line+1)` |
| `grep -rn "\$belongsTo\|\$hasMany"` | `get_model_associations(model_name="Foo")` |
| `grep -rn "\$actsAs"` | `get_behaviors(model_name="Foo")` |
| `grep -rn "extends FooController"` | `get_class_hierarchy(class_name="FooController")` |
| `grep -rln "sometable"` (who uses a table) | `table_consumers(table_name="sometable")` — **every stack** |
| `grep -rn "Route::.*FooController"` | `laravel_route_handler(uri="...")` |
| `grep -rn "app(FooService::class)"` | `laravel_container_consumers(class_name="FooService")` |
| `grep -rn "DB::table('orders')"` | `laravel_repository(name="...")` or `table_consumers("orders")` |
| Guessing what a change might break | `blast_radius` / `cross_stack_blast_radius` |
| "what does this method actually do?" | `describe_symbol(name=...)` if summaries were generated |

**Grep is still correct** for string literals, config values, comments,
migrations, and Blade/`.ctp` template bodies — anything that isn't a PHP symbol.
Use it without hesitation there.

---

## Which toolset

Path decides. A file under a Laravel repo root → `laravel_*` tools. Otherwise →
the CakePHP tools. They're separate because the stacks resolve structure in
opposite directions: CakePHP infers from naming conventions, Laravel reads
explicit registrations (routes files, container bindings, service providers).

`phpkg status` lists the repo roots and which stack each one is.

---

## Three disciplines that matter more than tool choice

A controlled A/B on one real ticket found the graph-assisted run took **56
turns** to a grep-only run's **25** — and still reached the *wrong* root cause.
It inferred a call chain from search results instead of confirming it. All three
failures below came from skipping these:

1. **A `start_line`/`end_line` is ground truth, not a hint.** Go straight to
   `Read(offset=start_line, limit=end_line-start_line+1)`. Re-grepping to
   "double check" was over half the tool calls in the slow run and caught
   nothing.

2. **`search_symbols` finds a symbol once you have a name — it is not for
   brainstorming one.** If two calls with different phrasings haven't converged,
   stop guessing and grep for a concrete anchor (an ID, a DB value, an exact
   string from the ticket) the way you would without a graph at all.

3. **Never infer a call chain — confirm it.** If your theory depends on "A calls
   B", check it with `get_callers`/`get_callees` before it becomes the premise
   of a conclusion. That is exactly where the wrong answer came from.

---

## Cross-stack: the failure single-stack tracing cannot see

Many legacy PHP estates run two apps over one database — a monolith plus a newer
framework alongside it, sharing physical tables. When that's the case, a change
that looks local isn't:

- `shared_tables()` — tables both stacks touch, ranked by contention.
- `table_consumers("orders")` — everything on *either* stack reading or writing
  a table, flagged when shared.
- `cross_stack_blast_radius("OrderRepository", node_type="Repository")` — follows
  a symbol through the tables it touches into whatever fronts those same tables
  on the other stack. Escalates to HIGH when the origin *writes* a shared table.

Run one of these before changing anything that touches a table. This is what
catches "stack A wrote data that stack B then read incorrectly", which no
single-stack trace can reveal.

---

## Typical session

```
health_check()                      # once — is the graph fresh and intact?
search_symbols("SchemeCapping")     # find the name
get_symbol(name="applyScheme")      # exact file + line range
Read(file, offset=..., limit=...)   # read ONLY that method
get_callers(method_name="applyScheme", class_name="SchemeRepository")
blast_radius("applyScheme", node_type="Method")   # before changing it
```

If `health_check` reports a stale index, reindex before continuing:

```bash
phpkg index /path/to/project
```

This is safe to run while the MCP server is live — the indexer writes a new
generation and atomically flips a marker, and the server picks it up on its next
tool call. No restart needed.
