#!/usr/bin/env bash
# Nudge, do not block, when a Grep looks like a PHP *symbol* hunt.
#
# Blocking was considered and rejected: when the index is stale or a project
# is only partly covered, blocking grep removes the one tool that still works.
# So this only ever adds a note, and only for patterns that are unambiguously
# symbol lookups -- searching for a string literal or a config value is a
# legitimate grep and must stay silent.
set -uo pipefail

INPUT=$(cat 2>/dev/null || true)
ROOT="${CLAUDE_PROJECT_DIR:-$PWD}"

# Silent unless this project actually has a graph to offer.
[ -d "${ROOT}/.phpkg" ] || [ -d "${ROOT}/.cake-kg" ] || exit 0

PATTERN=$(printf '%s' "$INPUT" | sed -nE 's/.*"pattern"[[:space:]]*:[[:space:]]*"([^"]*)".*/\1/p' | head -1)
[ -n "$PATTERN" ] || exit 0

suggest=""
case "$PATTERN" in
  *"function "*)            suggest="get_symbol(name='<method>') returns the file plus exact start_line/end_line, so you can Read just that method instead of scanning hits." ;;
  *"class "*|*"extends "*)  suggest="get_symbol(name='<Class>', node_type='Controller'|'Model') and get_class_hierarchy() resolve classes and inheritance directly." ;;
  *'$belongsTo'*|*'$hasMany'*|*'$hasOne'*|*'$actsAs'*)
                            suggest="get_model_associations(model_name=...) and get_behaviors(model_name=...) return these already parsed." ;;
  *"Route::"*)              suggest="laravel_route_handler(uri=...) follows the real provider -> routes file -> Controller@method chain." ;;
  *"DB::table"*)            suggest="table_consumers(table_name=...) lists every reader/writer of a table across all stacks." ;;
esac

[ -n "$suggest" ] || exit 0

# Build the JSON with a real encoder where one is available: hand-rolled
# interpolation already shipped one unescaped quote and produced output the
# host could not parse.
MSG="phpkg: that grep looks like a PHP symbol lookup. ${suggest} Grep remains correct for string literals, config values, comments and template bodies -- proceeding either way."
if command -v python3 >/dev/null 2>&1; then
  MSG="$MSG" python3 -c 'import json,os;print(json.dumps({"hookSpecificOutput":{"hookEventName":"PreToolUse","additionalContext":os.environ["MSG"]}}))'
else
  ESCAPED=$(printf '%s' "$MSG" | sed 's/\\/\\\\/g; s/"/\\"/g')
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","additionalContext":"%s"}}\n' "$ESCAPED"
fi
exit 0
