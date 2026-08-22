---
description: Generate plain-English summaries for a module's methods
---

Build the semantic layer for module `$ARGUMENTS`. You write the summaries
yourself — there is no API call and no cost.

1. `phpkg summarize status <module>` — how many methods still need summaries.
2. `phpkg summarize next <module> --repo <repo> -o batch.json` — a batch of
   methods with their source. Add `--repo` for Laravel modules (their file paths
   are repo-relative); CakePHP stores absolute paths.
3. Read `batch.json`. For each item write ONE sentence (max 25 words) saying what
   the method does and why — behaviour and intent, not syntax. A reader should
   learn something the method name alone does not tell them. Write
   `{"<id>": "<sentence>"}` to `answers.json`.
4. `phpkg summarize apply answers.json`. It reports any ids that matched no
   method — investigate those rather than ignoring them, they usually mean a
   mangled id.
5. Repeat from step 2 until `status` shows nothing pending.
6. `phpkg summarize module <module>` prints a brief; write the narrative
   paragraph, then pass it back with `--text "..."` to store it and emit
   `.phpkg/graft/<module>.md`.

Summaries survive re-indexing for unchanged methods, so a re-run only costs
effort for code that actually changed.
