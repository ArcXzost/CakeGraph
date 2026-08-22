---
description: Trace a symbol — definition, callers, callees, and blast radius
---

Trace `$ARGUMENTS` through the code graph. Do not grep and do not read whole files.

1. `health_check` if you have not already this session — a stale index returns
   "no callers" rather than an error, which is indistinguishable from dead code.
2. `search_symbols` / `get_symbol` to pin down the exact symbol. If the name is
   common (`index`, `add`, `save`, `find`), **always pass `class_name`** —
   otherwise you get every class that happens to share the method name.
3. `Read(file, offset=start_line, limit=end_line-start_line+1)` to see the body.
   The line range from step 2 is ground truth; do not re-grep to confirm it.
4. `get_callers` and `get_callees` to establish the real call chain.
   **Never infer "A calls B" from search results — confirm it with these tools.**
5. If the symbol touches a database table, run `table_consumers` on that table.
   In a two-stack codebase the other stack may read what this one writes, and a
   single-stack trace cannot see that.
6. `blast_radius` (or `cross_stack_blast_radius` if a shared table is involved)
   before recommending any change.

Present the chain as a list with `file:line` references, and state plainly which
links you confirmed versus which you could not resolve.
