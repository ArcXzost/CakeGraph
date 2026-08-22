"""
File Walker & Incremental Indexer.

Walks the project directory, computes xxhash64 per file, compares
to stored hashes for incremental indexing. Integrates watchdog for
live file watching.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Callable

import xxhash

if TYPE_CHECKING:
    from phpkg.config import RepoRouter

logger = logging.getLogger(__name__)


# File extensions to index
PHP_EXTENSIONS = {".php", ".ctp"}

# Directories to skip, matched case-insensitively against each path part.
#
# Case matters: CakePHP 2 uses `app/Vendor` (capital V), so the original
# lowercase-only `vendor` entry never matched and 3,994 vendored files were
# indexed. Multi-segment entries like "webroot/cache" also never matched,
# because the comparison is per path *part* -- those belong in a repo's
# `exclude` list instead.
SKIP_DIRS = {
    ".git", ".svn", "node_modules", "vendor",
    ".cake-kg", "__pycache__", ".idea", ".vscode",
    "tmp", "logs", "storage", "bower_components",
    # Agent/tool state, not source. `.claude/worktrees/` in particular holds
    # full git worktrees -- nested checkouts of the entire repo. Indexing one
    # silently corrupts the graph: CakePHP node ids are make_node_id(type, fqn)
    # with no path component, so `Model:User` from a worktree collides with the
    # real one and overwrites its file_path. Symptom: get_symbol returns paths
    # under .claude/worktrees/, and get_file matches nothing because the File
    # node's path and the symbols' file_path disagree.
    ".claude",
}
_SKIP_DIRS_LOWER = {d.lower() for d in SKIP_DIRS}


class WalkItem:
    """A file to index, tagged with the repo (and therefore stack) that owns it."""

    __slots__ = ("abs_path", "rel_path", "repo_name", "stack", "repo_root", "file_hash")

    def __init__(
        self,
        abs_path: str,
        rel_path: str,
        repo_name: str,
        stack: str,
        repo_root: str,
        file_hash: str,
    ):
        self.abs_path = abs_path
        # Path relative to the *repo* root, not the project root. Stored in the
        # graph so the database stays portable across machines and containers.
        self.rel_path = rel_path
        self.repo_name = repo_name
        self.stack = stack
        self.repo_root = repo_root
        self.file_hash = file_hash

    # Key used in the hash store: repo-qualified so two repos can hold
    # same-named files without colliding.
    @property
    def key(self) -> str:
        return f"{self.repo_name}:{self.rel_path}"

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<WalkItem {self.repo_name}:{self.rel_path}>"


def compute_file_hash(file_path: str | Path) -> str:
    """Compute xxhash64 of a file's contents."""
    h = xxhash.xxh64()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


class HashStore:
    """
    Persistent store for file hashes.

    Tracks which files have been indexed and their content hash
    to enable incremental re-indexing.
    """

    def __init__(self, store_path: str | Path):
        self.store_path = Path(store_path)
        self._hashes: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        """Load hash store from disk."""
        if self.store_path.exists():
            try:
                self._hashes = json.loads(self.store_path.read_text())
            except (json.JSONDecodeError, IOError):
                self._hashes = {}

    def save(self) -> None:
        """Persist hash store to disk."""
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.store_path.write_text(json.dumps(self._hashes, indent=2))

    def get(self, file_path: str) -> str | None:
        """Get the stored hash for a file."""
        return self._hashes.get(file_path)

    def set(self, file_path: str, file_hash: str) -> None:
        """Set the hash for a file."""
        self._hashes[file_path] = file_hash

    def remove(self, file_path: str) -> None:
        """Remove a file from the store."""
        self._hashes.pop(file_path, None)

    def all_files(self) -> set[str]:
        """Return set of all tracked file paths."""
        return set(self._hashes.keys())

    def clear(self) -> None:
        """Clear all stored hashes."""
        self._hashes.clear()


class FileWalker:
    """
    Walks a project and identifies files to index, per repo.

    A project may contain several independent applications (the codebase this
    was built against holds a
    CakePHP 2 monolith plus a Laravel app under app/laravel). A RepoRouter
    decides which repo -- and therefore which extractor -- owns each file;
    files owned by no repo are skipped entirely.

    Supports incremental indexing by comparing file hashes. The hash is
    computed once here and carried on the WalkItem, so callers do not need to
    re-read the file to hash it again.
    """

    def __init__(
        self,
        project_root: str | Path,
        hash_store: HashStore,
        router: "RepoRouter | None" = None,
        force: bool = False,
    ):
        self.project_root = Path(project_root).resolve()
        self.hash_store = hash_store
        self.force = force
        if router is None:
            from phpkg.config import RepoRouter

            router = RepoRouter.for_project(self.project_root)
        self.router = router

    def walk(self) -> tuple[list[WalkItem], list[WalkItem], list[str]]:
        """
        Walk the project and identify changed files.

        Returns:
            (new_items, changed_items, deleted_keys)

        `deleted_keys` are "<repo>:<rel_path>" strings for files that were
        indexed previously and no longer exist. Callers MUST delete their
        nodes from the graph -- the hash store forgetting them is not enough.
        """
        new_items: list[WalkItem] = []
        changed_items: list[WalkItem] = []
        current_keys: set[str] = set()

        for abs_path in self._iter_php_files():
            repo = self.router.owner_of(str(abs_path))
            if repo is None:
                continue

            item = WalkItem(
                abs_path=str(abs_path),
                rel_path=repo.relative(str(abs_path)),
                repo_name=repo.name,
                stack=repo.stack,
                repo_root=repo.abs_root,
                file_hash=compute_file_hash(abs_path),
            )
            current_keys.add(item.key)

            stored_hash = self.hash_store.get(item.key)
            if self.force or stored_hash is None:
                new_items.append(item)
            elif stored_hash != item.file_hash:
                changed_items.append(item)
            else:
                continue  # unchanged
            self.hash_store.set(item.key, item.file_hash)

        deleted_keys = sorted(self.hash_store.all_files() - current_keys)
        for key in deleted_keys:
            self.hash_store.remove(key)

        return new_items, changed_items, deleted_keys

    def _iter_php_files(self):
        """Iterate over all PHP files in the project, pruning skipped dirs."""
        for dirpath, dirnames, filenames in os.walk(self.project_root):
            # Prune in place so we never descend into vendor/node_modules/etc.
            dirnames[:] = [
                d for d in dirnames if d.lower() not in _SKIP_DIRS_LOWER
            ]
            for name in filenames:
                if Path(name).suffix in PHP_EXTENSIONS:
                    yield Path(dirpath) / name


# ---------------------------------------------------------------------------
# Watchdog integration
# ---------------------------------------------------------------------------
class BatchFileWatcher:
    """
    Watches a project for PHP/CTP changes and fires a callback after a quiet
    period, batching however many files changed in that window into one call.

    Two things the previous implementation got wrong:

    1. Relevance filtering used watchdog's `ignore_patterns` with `*/vendor/*`
       style globs. Modern watchdog matches those with `PurePath.match`, which
       does not cross path separators -- `*/vendor/*` only matches when
       `vendor` is the file's *immediate* parent, so `app/vendor/x/y.php` (and
       `.git/...`, `node_modules/...` two levels down) were never excluded.
       This reuses the same `RepoRouter` the indexer uses to decide what's
       indexed, so watch and index can never disagree about what's relevant.

    2. Debouncing reset on the *first* event and ignored every event for the
       next `debounce_ms` -- a throttle, not a debounce. A burst of saves (a
       `git checkout`, a find-and-replace across files) would fire mid-burst
       and read half-written files. This resets the timer on every event and
       only fires once `debounce_ms` has passed with no new events.
    """

    def __init__(
        self,
        project_root: str,
        router: "RepoRouter",
        on_batch: Callable[[set[str]], None],
        debounce_ms: int = 1500,
    ):
        self.project_root = project_root
        self.router = router
        self.on_batch = on_batch
        self.debounce_sec = debounce_ms / 1000.0
        self._observer = None
        self._timer: threading.Timer | None = None
        self._pending: set[str] = set()
        self._lock = threading.Lock()

    def _is_relevant(self, path: str) -> bool:
        if Path(path).suffix not in PHP_EXTENSIONS:
            return False
        return self.router.owner_of(path) is not None

    def _on_event(self, path: str) -> None:
        if not self._is_relevant(path):
            return
        with self._lock:
            self._pending.add(path)
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self.debounce_sec, self._fire)
            self._timer.daemon = True
            self._timer.start()

    def _fire(self) -> None:
        with self._lock:
            batch = self._pending
            self._pending = set()
            self._timer = None
        if batch:
            logger.info("%d file(s) changed, running batch", len(batch))
            self.on_batch(batch)

    def start(self) -> None:
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer

        watcher = self

        class Handler(FileSystemEventHandler):
            def on_any_event(self, event):
                if event.is_directory:
                    return
                watcher._on_event(event.src_path)
                # A move/rename touches both endpoints.
                dest = getattr(event, "dest_path", None)
                if dest:
                    watcher._on_event(dest)

        self._observer = Observer()
        self._observer.schedule(Handler(), self.project_root, recursive=True)
        self._observer.start()
        logger.info("Watching %s for changes...", self.project_root)

    def stop(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        if self._observer is not None:
            self._observer.stop()
            self._observer.join()

    def flush_pending(self) -> None:
        """Fire immediately on whatever is pending, e.g. before shutdown."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        self._fire()
