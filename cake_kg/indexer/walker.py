"""
File Walker & Incremental Indexer.

Walks the project directory, computes xxhash64 per file, compares
to stored hashes for incremental indexing. Integrates watchdog for
live file watching.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Callable

import xxhash

logger = logging.getLogger(__name__)


# File extensions to index
PHP_EXTENSIONS = {".php", ".ctp"}

# Directories to skip
SKIP_DIRS = {
    ".git", ".svn", "node_modules", "vendor",
    ".cake-kg", "__pycache__", ".idea", ".vscode",
    "tmp", "logs", "webroot/cache",
}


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
    Walks a CakePHP project directory and identifies files to index.

    Supports incremental indexing by comparing file hashes.
    """

    def __init__(
        self,
        project_root: str | Path,
        hash_store: HashStore,
        force: bool = False,
    ):
        self.project_root = Path(project_root).resolve()
        self.hash_store = hash_store
        self.force = force

    def walk(self) -> tuple[list[str], list[str], list[str]]:
        """
        Walk the project and identify changed files.

        Returns:
            (new_files, changed_files, deleted_files)
        """
        new_files: list[str] = []
        changed_files: list[str] = []
        current_files: set[str] = set()

        for file_path in self._iter_php_files():
            rel_path = str(file_path.relative_to(self.project_root))
            current_files.add(rel_path)
            current_hash = compute_file_hash(file_path)

            if self.force:
                new_files.append(str(file_path))
                self.hash_store.set(rel_path, current_hash)
                continue

            stored_hash = self.hash_store.get(rel_path)
            if stored_hash is None:
                new_files.append(str(file_path))
                self.hash_store.set(rel_path, current_hash)
            elif stored_hash != current_hash:
                changed_files.append(str(file_path))
                self.hash_store.set(rel_path, current_hash)

        # Find deleted files
        deleted_files = []
        for old_path in self.hash_store.all_files() - current_files:
            deleted_files.append(old_path)
            self.hash_store.remove(old_path)

        return new_files, changed_files, deleted_files

    def _iter_php_files(self):
        """Iterate over all PHP files in the project."""
        for path in self.project_root.rglob("*"):
            if path.is_file() and path.suffix in PHP_EXTENSIONS:
                # Check if any parent is in skip list
                rel_parts = path.relative_to(self.project_root).parts
                if not any(part in SKIP_DIRS for part in rel_parts):
                    yield path


# ---------------------------------------------------------------------------
# Watchdog integration
# ---------------------------------------------------------------------------
def create_file_watcher(
    project_root: str,
    on_change: Callable[[str], None],
    debounce_ms: int = 500,
) -> "WatchdogHandler":
    """
    Create a file watcher using watchdog.

    Args:
        project_root: Root directory to watch.
        on_change: Callback invoked with the changed file path.
        debounce_ms: Debounce interval in milliseconds.
    """
    from watchdog.observers import Observer
    from watchdog.events import PatternMatchingEventHandler, FileSystemEvent

    class WatchdogHandler(PatternMatchingEventHandler):
        def __init__(self):
            super().__init__(
                patterns=["*.php", "*.ctp"],
                ignore_directories=True,
                ignore_patterns=[
                    "*/vendor/*", "*/node_modules/*",
                    "*/.git/*", "*/.cake-kg/*",
                ],
            )
            self._last_event_time: dict[str, float] = {}
            self._debounce_sec = debounce_ms / 1000.0
            self.observer = Observer()

        def on_any_event(self, event: FileSystemEvent) -> None:
            if event.is_directory:
                return

            file_path = event.src_path
            now = time.time()
            last = self._last_event_time.get(file_path, 0)

            if now - last < self._debounce_sec:
                return

            self._last_event_time[file_path] = now
            logger.info("File changed: %s", file_path)
            on_change(file_path)

        def start(self) -> None:
            self.observer.schedule(self, project_root, recursive=True)
            self.observer.start()
            logger.info("Watching %s for changes...", project_root)

        def stop(self) -> None:
            self.observer.stop()
            self.observer.join()

    return WatchdogHandler()
