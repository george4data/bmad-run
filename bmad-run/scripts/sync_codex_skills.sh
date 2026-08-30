#!/usr/bin/env bash
# sync_codex_skills.sh [project_dir]
#
# Expose BMAD persona/workflow skills to Codex without copying them. Existing
# Codex-native skills always win; only missing .agents/skills/bmad-* entries are
# linked to a provider-visible BMAD skill with a SKILL.md.
set -euo pipefail

PROJECT="${1:-$PWD}"
DEST="$PROJECT/.agents/skills"
mkdir -p "$DEST"

LINKED=0
EXISTING=0
SOURCES=0
for source_base in "$PROJECT/.claude/skills" "$PROJECT/.grok/skills" "$PROJECT/.agy/skills"; do
  [ -d "$source_base" ] || continue
  for source in "$source_base"/bmad-*; do
    [ -d "$source" ] || continue
    [ -f "$source/SKILL.md" ] || continue
    name="$(basename "$source")"
    [ "$name" = "bmad-run" ] && continue
    SOURCES=$((SOURCES + 1))
    target="$DEST/$name"
    if [ -e "$target" ] || [ -L "$target" ]; then
      EXISTING=$((EXISTING + 1))
      continue
    fi
    relative="$(python3 - "$source" "$DEST" <<'PY'
import os, sys
print(os.path.relpath(sys.argv[1], sys.argv[2]))
PY
)"
    ln -s "$relative" "$target"
    LINKED=$((LINKED + 1))
  done
done

echo "CODEX_SKILLS linked=$LINKED existing=$EXISTING sources=$SOURCES target=$DEST"
