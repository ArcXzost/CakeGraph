"""
Stack dispatch -- routes each file to the extractor for its framework.

One project can contain two applications with opposite structural logic. CakePHP 2 is
convention-driven (a route is derived from a controller name); Laravel is
declaration-driven (a route is registered explicitly). Running one extractor
over both produces garbage, which is what happened while app/laravel was being
indexed with CakePHP conventions.

Laravel additionally needs a project-level pre-pass before per-file extraction,
because route strings, container lookups and `$this->Model` property access can
only be resolved against facts from other files. `build_contexts` does that
once per repo; `extract_for_stack` is then a pure per-file call.
"""

from __future__ import annotations

import logging
from typing import Any, Iterable

logger = logging.getLogger(__name__)

# repo_name -> LaravelContext, populated by build_contexts()
_CONTEXTS: dict[str, Any] = {}


def build_contexts(items: Iterable[Any], router) -> dict[str, Any]:
    """
    Run the per-repo pre-pass for every non-CakePHP stack that needs one.

    Must be called before extract_for_stack. Returns {repo_name: context}.
    """
    from phpkg.indexer.cake.context import build_context as build_cake_context
    from phpkg.indexer.laravel.context import build_context as build_laravel_context

    by_repo: dict[str, list[Any]] = {}
    for item in items:
        by_repo.setdefault(item.repo_name, []).append(item)

    _CONTEXTS.clear()
    for repo_name, repo_items in by_repo.items():
        repo = router.by_name(repo_name)
        if repo is None:
            continue
        if repo.stack == "laravel":
            ctx = build_laravel_context(repo_name, repo.abs_root, repo_items)
        elif repo.stack.startswith("cake"):
            # CakePHP needs a pre-pass too: `$this->User->Managerole->find()`
            # resolves through $uses/loadModel/inflection and then through
            # User's associations, none of which are visible in one file.
            ctx = build_cake_context(repo_name, repo_items)
        else:
            continue
        _CONTEXTS[repo_name] = ctx
        logger.info("%s context for %s: %s", repo.stack, repo_name, ctx.summary)
    return dict(_CONTEXTS)


def get_context(repo_name: str):
    return _CONTEXTS.get(repo_name)


def extract_for_stack(
    item,
    project_root: str,
    cake_version: int = 2,
    router=None,
) -> Any:
    """
    Extract one file using the resolver family for its stack.

    `item` is a WalkItem carrying the owning repo and its stack.
    """
    if item.stack == "laravel":
        from phpkg.indexer.laravel.extractor import extract_laravel_file

        ctx = _CONTEXTS.get(item.repo_name)
        if ctx is None:
            raise RuntimeError(
                f"no Laravel context for repo {item.repo_name!r}; "
                "call build_contexts() before extracting"
            )
        return extract_laravel_file(item, ctx)

    # CakePHP: the existing extractor keys off the repo root, and paths in the
    # graph stay repo-relative for portability.
    from phpkg.indexer.extractor import extract_file

    return extract_file(
        item.abs_path,
        item.repo_root,
        file_hash=item.file_hash,
        cake_version=cake_version,
        ctx=_CONTEXTS.get(item.repo_name),
    )
