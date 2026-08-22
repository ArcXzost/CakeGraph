#!/usr/bin/env bash
# Tell the agent, once per session, whether a usable graph exists here.
#
# The failure this prevents: a missing or stale graph makes every phpkg tool
# return "no results" rather than an error, which reads exactly like "this
# symbol has no callers". Stating the index age up front is what stops a stale
# graph from being silently trusted for a whole session.
#
# Advisory only. It never blocks, and it stays quiet in projects that have
# nothing to do with phpkg -- a hook that talks in every unrelated repo is a
# hook people uninstall.
set -uo pipefail

ROOT="${CLAUDE_PROJECT_DIR:-$PWD}"

DB_DIR=""
for candidate in "${ROOT}/.phpkg" "${ROOT}/.cake-kg"; do
  [ -d "$candidate" ] && { DB_DIR="$candidate"; break; }
done

if [ -z "$DB_DIR" ]; then
  # No graph. Only speak up if this actually looks like a PHP project phpkg
  # could help with; otherwise exit silently.
  if [ -f "${ROOT}/composer.json" ] || [ -d "${ROOT}/app/Controller" ] || [ -f "${ROOT}/artisan" ]; then
    echo "phpkg: no code graph in this project yet. Run 'phpkg init && phpkg index' to build one, then symbol/caller/table lookups stop needing grep."
  fi
  exit 0
fi

MARKER="${DB_DIR}/current.json"
if [ ! -f "$MARKER" ]; then
  echo "phpkg: found ${DB_DIR} but no generation marker -- the index may be mid-build or incomplete. Run 'phpkg status' before trusting graph results."
  exit 0
fi

EPOCH=$(sed -n 's/.*"indexed_at_epoch"[[:space:]]*:[[:space:]]*\([0-9]*\).*/\1/p' "$MARKER" | head -1)
if [ -z "$EPOCH" ]; then
  echo "phpkg: code graph available. Call health_check before relying on traversal results."
  exit 0
fi

AGE=$(( $(date +%s) - EPOCH ))
DAYS=$(( AGE / 86400 ))
if [ "$DAYS" -ge 7 ]; then
  echo "phpkg: code graph is ${DAYS} days old. Stale results look like 'no callers' rather than an error -- re-run 'phpkg index' before trusting it for impact analysis."
else
  HOURS=$(( AGE / 3600 ))
  echo "phpkg: code graph available (indexed ${HOURS}h ago). Prefer get_symbol/get_callers/get_file over grep for PHP symbols; grep is still right for string literals, config and template bodies."
fi
exit 0
