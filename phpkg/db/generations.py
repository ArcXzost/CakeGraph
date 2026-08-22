"""
Generation store -- lets the indexer run while the MCP server is serving.

The problem: Kuzu 0.11.3 takes an *exclusive, cross-process* lock on a database,
even when it is opened read-only. Measured directly:

    reader open (read_only=True) held
    -> phpkg index  =>  RuntimeError: IO exception: Could not set lock on file

So "MCP server up" and "indexer running" are mutually exclusive on one database
file. The config comment claiming read-only mode "prevents lock conflicts" is
simply wrong. (Two writers inside a *single process* are allowed, which is what
made the claim look plausible.)

The fix is not to share a file. Each index run builds its own generation file
and then atomically repoints a marker:

    .cake-kg/
      current.json                    <- {"generation": 42, "path": "generations/gen-000042.db"}
      generations/gen-000041.db        <- previous, still readable by live readers
      generations/gen-000042.db        <- new, just promoted
      hashes.json                     <- shared, so incrementality survives promotion

The live server holds its lock on gen-41 while the indexer writes gen-42, so
they never contend. After promotion the server notices the marker changed and
reopens against gen-42; gen-41 is garbage-collected on a later run once no
reader needs it.

Note a Kuzu database is a single FILE, not a directory -- passing a directory
raises "Database path cannot be a directory". Incremental indexing survives
because a new generation starts as a copy of the current file (~460 MB, ~0.2s
on SSD), so hash comparison and stale-node purging still apply.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

CURRENT_MARKER = "current.json"
GENERATIONS_DIR = "generations"
GEN_PREFIX = "gen-"
# Generations to retain besides the current one. One is enough to keep a live
# reader working across a single promotion; more only costs disk.
KEEP_GENERATIONS = 2


GEN_SUFFIX = ".db"


@dataclass
class Generation:
    number: int
    path: Path  # a FILE -- Kuzu 0.11.3 rejects a directory as a database path

    @property
    def name(self) -> str:
        return f"{GEN_PREFIX}{self.number:06d}{GEN_SUFFIX}"

    def sidecars(self) -> list[Path]:
        """WAL/shadow files Kuzu may leave beside the database file."""
        return [
            q for q in self.path.parent.glob(self.path.name + "*")
            if q != self.path
        ]


class GenerationStore:
    """
    Manages generation files under a .cake-kg root.

    `root` is the directory that used to hold graph.db directly.
    """

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.generations_dir = self.root / GENERATIONS_DIR
        self.marker = self.root / CURRENT_MARKER

    # -- reading -----------------------------------------------------------
    def read_marker(self) -> dict:
        if not self.marker.exists():
            return {}
        try:
            return json.loads(self.marker.read_text())
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("unreadable generation marker %s: %s", self.marker, e)
            return {}

    def current(self) -> Generation | None:
        """The generation the marker points at, if it exists on disk."""
        data = self.read_marker()
        num, rel = data.get("generation"), data.get("path")
        if num is None or not rel:
            return None
        path = self.root / rel
        return Generation(int(num), path) if path.exists() else None

    def current_db_path(self) -> Path | None:
        gen = self.current()
        return gen.path if gen else None

    def marker_stamp(self) -> tuple[int, float]:
        """
        Cheap change signal: (generation, marker mtime).

        The server polls this instead of re-reading the whole marker.
        """
        data = self.read_marker()
        try:
            mtime = self.marker.stat().st_mtime
        except OSError:
            mtime = 0.0
        return int(data.get("generation", 0)), mtime

    # -- writing -----------------------------------------------------------
    def allocate(self, seed_from_current: bool = True) -> Generation:
        """
        Create the next generation file path.

        When `seed_from_current`, the current generation is copied in first so
        incremental indexing (hash comparison, stale-node purging) still works.
        """
        self.generations_dir.mkdir(parents=True, exist_ok=True)
        existing = self._existing_numbers()
        number = (max(existing) + 1) if existing else 1
        gen = Generation(number, self.generations_dir / f"{GEN_PREFIX}{number:06d}{GEN_SUFFIX}")

        # Clear any leftovers from an aborted previous run.
        for stale in [gen.path, *gen.sidecars()]:
            try:
                stale.unlink()
            except OSError:
                pass

        cur = self.current()
        if seed_from_current and cur is not None and cur.path.exists():
            t = time.perf_counter()
            shutil.copy2(cur.path, gen.path)
            logger.info(
                "seeded %s from %s (%.0f MB) in %.2fs",
                gen.name, cur.path.name,
                gen.path.stat().st_size / 1e6, time.perf_counter() - t,
            )
        # Otherwise leave it absent: Kuzu creates the file on open.

        return gen

    def promote(
        self,
        gen: Generation,
        stats: dict | None = None,
        inherit: dict | None = None,
        extra: dict | None = None,
    ) -> None:
        """
        Make `gen` the current generation, atomically.

        Writes the marker to a temp file and os.replace()s it, so a reader
        never observes a partially-written marker.

        `inherit` carries a prior marker's index provenance forward. A writer
        that promotes a generation *without* reindexing -- `phpkg summarize`
        -- must pass it, otherwise `indexed_at` starts reporting when that
        writer ran and a months-old graph looks freshly built. Agents decide
        whether to reindex off that age, so getting it wrong is not cosmetic.
        `extra` adds writer-specific keys alongside it.
        """
        inherit = inherit or {}
        payload = {
            "generation": gen.number,
            "path": str(gen.path.relative_to(self.root)),
            "indexed_at": inherit.get("indexed_at") or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "indexed_at_epoch": inherit.get("indexed_at_epoch") or int(time.time()),
            "stats": stats if stats is not None else (inherit.get("stats") or {}),
            **(extra or {}),
        }
        tmp = self.marker.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2))
        os.replace(tmp, self.marker)
        logger.info("promoted generation %s", gen.name)

    def gc(self, keep: int = KEEP_GENERATIONS) -> list[str]:
        """
        Delete generations older than the newest `keep`.

        A live reader holds an OS-level lock on its file; on failure we leave it
        alone and try again next run rather than forcing it.
        """
        numbers = sorted(self._existing_numbers(), reverse=True)
        removed: list[str] = []
        for number in numbers[keep:]:
            gen = Generation(
                number, self.generations_dir / f"{GEN_PREFIX}{number:06d}{GEN_SUFFIX}"
            )
            try:
                for q in [gen.path, *gen.sidecars()]:
                    q.unlink()
                removed.append(gen.name)
            except OSError as e:
                logger.info("generation %s still in use, keeping: %s", gen.name, e)
        return removed

    def _existing_numbers(self) -> list[int]:
        if not self.generations_dir.exists():
            return []
        out = []
        for p in self.generations_dir.glob(f"{GEN_PREFIX}*{GEN_SUFFIX}"):
            if not p.is_file():
                continue
            try:
                out.append(int(p.name[len(GEN_PREFIX):-len(GEN_SUFFIX)]))
            except ValueError:
                continue
        return out

    # -- migration ---------------------------------------------------------
    def adopt_legacy(self, legacy_db: str | Path) -> Generation | None:
        """
        Move a pre-generation `graph.db` into generation 1.

        Keeps existing installs working: the first index after upgrading picks
        up the old database instead of rebuilding from scratch.
        """
        legacy = Path(legacy_db)
        if not legacy.exists() or self.current() is not None:
            return None
        self.generations_dir.mkdir(parents=True, exist_ok=True)
        target = self.generations_dir / f"{GEN_PREFIX}000001{GEN_SUFFIX}"
        if target.exists():
            return None
        shutil.move(str(legacy), str(target))
        gen = Generation(1, target)
        self.promote(gen, {"note": "adopted from pre-generation graph.db"})
        logger.info("adopted legacy database into %s", gen.name)
        return gen


# ---------------------------------------------------------------------------
# Convenience for the MCP server / tools
# ---------------------------------------------------------------------------
def store_for_db_path(db_path: str | Path) -> GenerationStore:
    """
    Build a GenerationStore from a configured database path.

    `db_path` is historically `.../.cake-kg/graph.db`; the store lives in its
    parent directory.
    """
    p = Path(db_path)
    root = p.parent if p.suffix == ".db" else p
    return GenerationStore(root)


def resolve_db_path(db_path: str | Path) -> str:
    """
    The directory a reader should actually open.

    Falls back to `db_path` itself when no generation marker exists, so
    pre-generation databases keep working untouched.
    """
    store = store_for_db_path(db_path)
    current = store.current_db_path()
    return str(current) if current else str(db_path)


def read_current_meta(db_path: str | Path | None = None) -> dict:
    """
    Index freshness for graph_stats / health_check.

    Reports generation, timestamp, age and the stats recorded at promotion.
    """
    if db_path is None:
        db_path = os.environ.get("CAKE_KG_DB", "")
        if not db_path:
            try:
                from phpkg.config import get_config

                db_path = get_config().database.path
            except Exception:  # noqa: BLE001
                return {}
    if not db_path:
        return {}

    data = store_for_db_path(db_path).read_marker()
    if not data:
        return {"generation": None, "note": "no generation marker; pre-generation database"}
    epoch = data.get("indexed_at_epoch")
    if epoch:
        age = int(time.time()) - int(epoch)
        data["age_seconds"] = age
        data["age_human"] = _humanize(age)
    return data


def _humanize(seconds: int) -> str:
    if seconds < 90:
        return f"{seconds}s ago"
    if seconds < 5400:
        return f"{seconds // 60}m ago"
    if seconds < 172800:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"
