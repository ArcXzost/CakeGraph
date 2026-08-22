---
description: Detect PHP stacks in this project, build the code graph, and verify it
---

Set up phpkg for the current project, end to end.

1. Run `phpkg init --print` to show what stacks are detected and on what evidence.
   - If nothing is detected, stop and tell the user which markers phpkg looked for.
   - If any repo shows confidence `ambiguous`, say so explicitly: it defaulted to
     `cake2`, and if the project is really CakePHP 3+ the graph will come out empty.
2. If detection looks right, run `phpkg init` to write `phpkg.yaml`.
3. Run `phpkg index` — report node/edge counts when it finishes. On a large
   monolith this can take several minutes; do not interrupt it.
4. Call `health_check` and confirm: schema complete, edges non-zero.
   A graph with nodes but no edges is broken, not empty — say so rather than
   reporting success.
5. Show the user two or three example queries against symbols that actually
   exist in their codebase (use `search_symbols` to find real names first).

Report honestly if any step fails. A half-built graph that reports success is
worse than no graph, because every later "no results" looks like a real answer.
