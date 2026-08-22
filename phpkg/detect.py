"""
Stack auto-detection: find the indexable PHP apps inside an arbitrary project.

Until this existed, the repo list was a hardcoded pair naming one specific
private codebase -- fine for its author, useless to anyone else. Detection is
what makes the tool installable by a stranger: point it at a checkout, and it
works out which frameworks live where.

Two properties matter more than cleverness here:

  * Never guess a *version* from a directory name. CakePHP 2 and 3+ differ
    enough that the wrong extractor produces a confidently empty graph, so
    version comes from real evidence -- composer.json constraints, then
    marker files -- and an undetectable Cake app is reported, not assumed.

  * Nested apps are normal, not an error. The codebase this was built against
    keeps a Laravel app inside a CakePHP monolith (`app/laravel`), sharing one
    database. So detection returns *all* roots and makes each outer repo
    exclude the inner ones, rather than stopping at the first hit -- a
    single-stack project is just the case where that list has one entry.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

# Directories never worth descending into when hunting for an app root.
_PRUNE = {
    "vendor", "node_modules", ".git", ".svn", ".hg", "storage", "tmp",
    "cache", "logs", "coverage", "dist", "build", ".idea", ".vscode",
    "__pycache__", ".venv", "venv", ".cake-kg", ".phpkg", "worktrees",
}
# How deep to search for a nested app root. `app/laravel` is depth 2; going
# much deeper mostly finds vendored copies of frameworks.
_MAX_DEPTH = 4


@dataclass
class DetectedRepo:
    name: str
    root: str  # relative to project root, "." for the project itself
    stack: str  # "cake2" | "cake3" | "laravel"
    app_path: str = "app"
    confidence: str = "high"
    evidence: list[str] = field(default_factory=list)
    psr4: dict[str, str] = field(default_factory=dict)
    exclude: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Evidence readers
# ---------------------------------------------------------------------------
def _read_composer(root: Path) -> dict:
    path = root / "composer.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(errors="replace"))
    except (OSError, json.JSONDecodeError) as e:
        logger.debug("unreadable composer.json at %s: %s", path, e)
        return {}


def _requires(composer: dict) -> dict[str, str]:
    out = {}
    for key in ("require", "require-dev"):
        section = composer.get(key)
        if isinstance(section, dict):
            out.update({str(k).lower(): str(v) for k, v in section.items()})
    return out


def _major_from_constraint(constraint: str) -> int | None:
    """
    First major version in a composer constraint: '^3.10|^4.0' -> 3.

    Deliberately takes the *lowest* stated major rather than the highest: a
    project declaring `^2.10|^3.0` is running 2 in practice far more often
    than 3, and picking the wrong extractor yields an empty graph rather than
    a loud failure.
    """
    majors = [int(m) for m in re.findall(r"(\d+)(?:\.\d+)*", constraint or "")]
    return min(majors) if majors else None


def _psr4_from_composer(composer: dict) -> dict[str, str]:
    autoload = composer.get("autoload")
    if not isinstance(autoload, dict):
        return {}
    psr4 = autoload.get("psr-4")
    if not isinstance(psr4, dict):
        return {}
    out = {}
    for ns, path in psr4.items():
        if isinstance(path, list):
            path = path[0] if path else ""
        if isinstance(path, str) and path:
            out[str(ns)] = path
    return out


# ---------------------------------------------------------------------------
# Per-stack detection
# ---------------------------------------------------------------------------
def detect_laravel(root: Path, rel: str) -> DetectedRepo | None:
    composer = _read_composer(root)
    reqs = _requires(composer)
    evidence: list[str] = []

    if "laravel/framework" in reqs:
        evidence.append(f"composer require laravel/framework {reqs['laravel/framework']}")
    has_artisan = (root / "artisan").is_file()
    if has_artisan:
        evidence.append("artisan")
    # Modular Laravel (nwidart/laravel-modules and friends) often has no
    # app/Http at all, so don't require it.
    has_bootstrap = (root / "bootstrap" / "app.php").is_file()
    if has_bootstrap:
        evidence.append("bootstrap/app.php")

    if not evidence:
        return None
    # artisan alone is weak (some tools ship one); pair it with anything else.
    confidence = "high" if len(evidence) >= 2 else "medium"

    psr4 = _psr4_from_composer(composer) or {"App\\": "app/"}
    app_path = "app"
    for ns, path in psr4.items():
        if ns.rstrip("\\") in ("App", "app"):
            app_path = path.rstrip("/") or "app"
            break

    return DetectedRepo(
        name=root.name if rel != "." else (root.name or "laravel"),
        root=rel,
        stack="laravel",
        app_path=app_path,
        confidence=confidence,
        evidence=evidence,
        psr4=psr4,
        exclude=["vendor", "node_modules", "storage", "public", "bootstrap/cache", "tests"],
    )


def _exists_exact(path: Path) -> bool:
    """
    `Path.is_dir()` is case-INSENSITIVE on macOS and Windows, which silently
    breaks CakePHP version detection: CakePHP 2's `app/Config/bootstrap.php`
    answers a probe for Cake 3's `config/bootstrap.php`, inventing a phantom
    Cake 3 app at `app/`. Compare against the real directory listing instead.
    """
    if not path.exists():
        return False
    try:
        return path.name in {p.name for p in path.parent.iterdir()}
    except OSError:
        return False


def detect_cake(root: Path, rel: str) -> DetectedRepo | None:
    composer = _read_composer(root)
    reqs = _requires(composer)
    evidence: list[str] = []
    major: int | None = None

    for pkg in ("cakephp/cakephp", "cakephp/app"):
        if pkg in reqs:
            major = _major_from_constraint(reqs[pkg])
            evidence.append(f"composer require {pkg} {reqs[pkg]}")
            break

    # Layout markers. CakePHP 2 uses app/Controller (StudlyCase, singular);
    # 3+ uses src/Controller plus config/. Both are strong signals and work
    # for the many Cake 2 apps that predate composer entirely.
    cake2_markers = [
        root / "app" / "Controller",
        root / "app" / "Model",
        root / "lib" / "Cake",
    ]
    # `src/Controller` is the marker that actually discriminates Cake 3+ from
    # Cake 2. `config/bootstrap.php` is NOT: Cake 2 ships app/Config/bootstrap.php,
    # which matches it on any case-insensitive filesystem.
    cake3_markers = [root / "src" / "Controller"]
    hits2 = [str(p.relative_to(root)) for p in cake2_markers if _exists_exact(p)]
    hits3 = [str(p.relative_to(root)) for p in cake3_markers if _exists_exact(p)]

    if not evidence and not hits2 and not hits3:
        return None

    if major is None:
        # No composer constraint -- fall back to layout, which is exactly the
        # situation legacy Cake 2 apps are in.
        if hits2 and not hits3:
            major = 2
        elif hits3 and not hits2:
            major = 3
    evidence += [f"layout {h}" for h in (hits2 + hits3)]

    if major is None:
        # Ambiguous (both layouts, or neither) -- say so instead of picking.
        return DetectedRepo(
            name=root.name if rel != "." else (root.name or "cakephp"),
            root=rel, stack="cake2", app_path="app",
            confidence="ambiguous", evidence=evidence,
            exclude=list(_CAKE_EXCLUDES),
        )

    stack = "cake2" if major == 2 else "cake3"
    app_path = "app" if stack == "cake2" else "src"
    confidence = "high" if (evidence and (hits2 or hits3)) else "medium"
    return DetectedRepo(
        name=root.name if rel != "." else (root.name or "cakephp"),
        root=rel, stack=stack, app_path=app_path,
        confidence=confidence, evidence=evidence,
        exclude=list(_CAKE_EXCLUDES),
    )


_CAKE_EXCLUDES = [
    "app/Vendor",  # capital V -- a case-sensitive skip list misses this
    "app/vendor",
    "app/Test",
    "app/tmp",
    "app/webroot/cache",
    "vendor",
    ".claude",  # agent state; worktrees hold whole extra copies of the repo
]


# ---------------------------------------------------------------------------
# Walk
# ---------------------------------------------------------------------------
def detect_repos(project_root: str | Path) -> list[DetectedRepo]:
    """
    Every PHP app root under `project_root`, outermost first.

    Each repo excludes any repo nested inside it, so one file is never indexed
    twice under two stacks -- the CakePHP-with-a-Laravel-app-inside case that
    motivated multi-repo support in the first place.
    """
    project_root = Path(project_root).resolve()
    found: list[DetectedRepo] = []

    def visit(directory: Path, depth: int) -> None:
        rel = "." if directory == project_root else str(directory.relative_to(project_root))
        for detector in (detect_laravel, detect_cake):
            repo = detector(directory, rel)
            if repo:
                found.append(repo)
                break  # one stack per directory; Laravel wins a tie (it is
                       # the more specific signal -- artisan + bootstrap/app.php)
        if depth >= _MAX_DEPTH:
            return
        try:
            children = sorted(p for p in directory.iterdir() if p.is_dir())
        except OSError:
            return
        for child in children:
            if child.name in _PRUNE or child.name.startswith("."):
                continue
            visit(child, depth + 1)

    visit(project_root, 0)

    # Disambiguate names before wiring excludes -- two dirs can share a
    # basename, and `name` is the key everything downstream joins on.
    seen: dict[str, int] = {}
    for repo in found:
        base = repo.name or "app"
        if base in seen:
            seen[base] += 1
            repo.name = f"{base}-{seen[base]}"
        else:
            seen[base] = 1

    for outer in found:
        for inner in found:
            if inner is outer:
                continue
            if inner.root != "." and (
                outer.root == "." or inner.root.startswith(outer.root.rstrip("/") + "/")
            ):
                nested = (
                    inner.root if outer.root == "."
                    else inner.root[len(outer.root.rstrip("/")) + 1:]
                )
                # Excluding a repo's own app directory would blank its entire
                # index. If a "nested repo" resolves to it, the nested
                # detection was wrong, not the exclusion.
                if not nested or nested == outer.app_path.strip("/"):
                    continue
                if nested not in outer.exclude:
                    outer.exclude.append(nested)

    return found


def to_config_dict(repos: list[DetectedRepo]) -> dict:
    """Shape `detect_repos` output into what the config file expects."""
    out = []
    for r in repos:
        entry = {
            "name": r.name,
            "root": r.root,
            "stack": r.stack,
            "app_path": r.app_path,
            "exclude": r.exclude,
        }
        if r.psr4:
            entry["psr4"] = r.psr4
        out.append(entry)
    return {"repos": out}
