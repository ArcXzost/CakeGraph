"""
Extractor version stamp.

Incremental indexing is hash-based on *source file content* -- it has no way
to know the extraction *logic* changed. That gap was found the hard way: a fix
to CakePHP's table-access resolution (phpkg.indexer.cake.tables) landed, an
incremental `phpkg index` ran against a live production graph, and the fix
silently applied to only the ~1,500 files that happened to have changed in the
live repo since the last index -- the other ~9,000 unchanged files, including
UsersController.php, kept producing the pre-fix (empty) result until a manual
`--force` full reindex was run.

Bump EXTRACTOR_VERSION whenever a change to any extractor/resolver could
change what an *unchanged* source file produces -- new edge types, new
resolution paths, schema changes. `run_index()` compares this against what's
stored alongside the hash store and forces a full re-extraction when it
differs, so a code upgrade doesn't depend on remembering `--force`.
"""

from __future__ import annotations

EXTRACTOR_VERSION = 4  # bumped 2026-08-21: exclude .claude/worktrees (duplicate repo checkouts corrupted node file_paths)
