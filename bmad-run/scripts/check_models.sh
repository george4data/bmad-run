#!/usr/bin/env bash
# check_models.sh [team.json]
#
# Validates every model + effort in .bmad/team.json BEFORE any role is spawned.
# A bad model ID does not fail a launch — the CLI boots and quietly runs on
# something else — so catching it here is the difference between "wrong model for
# the whole run" and "one warning at preflight".
#
# Checks per role (and the orchestrator):
#   - effort is legal for that engine (delegated to model_flags.sh)
#   - claude model looks like a known alias or a well-formed pinned ID
#   - agy model is present in `agy models` (authoritative, queried live)
#   - grok model is present in `grok models` (authoritative, queried live)
#   - codex model + effort are present in `codex debug models --bundled`
# Warn-only: never blocks the run. Exits 0 unless team.json is unreadable.
set -uo pipefail

TEAM="${1:-.bmad/team.json}"
SELF_DIR="$(cd "$(dirname "$0")" && pwd)"
[ -f "$TEAM" ] || { echo "check_models: $TEAM not found" >&2; exit 1; }

warn() { printf '  \033[33m!\033[0m %s\n' "$1"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$1"; }

# Claude aliases + pinned families known good as of the Claude 5 generation.
# Aliases always resolve; pinned IDs are stable. `[1m]` selects the 1M-context
# variant of a model (e.g. claude-opus-5[1m]).
CLAUDE_ALIASES="opus sonnet haiku fable default opusplan"
CLAUDE_PINNED="claude-fable-5 claude-mythos-5 claude-opus-5 claude-opus-4-8 claude-opus-4-7 claude-opus-4-6 claude-sonnet-5 claude-sonnet-4-6 claude-haiku-4-5"

# agy's model list is authoritative and effort is baked into each slug.
AGY_MODELS=""
command -v agy >/dev/null 2>&1 && AGY_MODELS="$(agy models 2>/dev/null || true)"

# grok's model list is authoritative (`grok models`). Parse IDs out of the
# human listing (`* grok-4.6 (default)` / `- grok-4.5`).
GROK_MODELS=""
if command -v grok >/dev/null 2>&1; then
  GROK_MODELS="$(grok models 2>/dev/null | grep -oE 'grok-[A-Za-z0-9._-]+' | sort -u || true)"
fi

# Codex ships a machine-readable bundled model catalog, including the effort
# levels supported by each model. Keep TSV rows: model<TAB>effort,effort,...
CODEX_MODEL_ROWS=""
if command -v codex >/dev/null 2>&1; then
  CODEX_MODEL_ROWS="$(codex debug models --bundled 2>/dev/null | python3 -c '
import json, sys
try:
    for model in json.load(sys.stdin).get("models", []):
        efforts = ",".join(x.get("effort", "") for x in model.get("supported_reasoning_levels", []))
        print(model.get("slug", "") + "\t" + efforts)
except Exception:
    pass
' || true)"
fi
CODEX_MODELS="$(printf '%s\n' "$CODEX_MODEL_ROWS" | cut -f1)"

# roles + orchestrator as "name<TAB>engine<TAB>model<TAB>effort" lines
rows() {
  python3 - "$TEAM" <<'PY'
import json,sys
t=json.load(open(sys.argv[1]))
def row(name,cfg):
    print("\t".join([name, cfg.get("engine","claude"),
                     str(cfg.get("model","") or ""), str(cfg.get("effort","") or "")]))
row("orchestrator", t.get("orchestrator") or {})
for name,cfg in (t.get("roles") or {}).items():
    row(name, cfg or {})
PY
}

ISSUES=0
ROLES_SEEN=0
EFFORTS_SEEN=0
LEGACY_PICKER=0
while IFS=$'\t' read -r ROLE ENGINE MODEL EFFORT; do
  [ -n "${ROLE:-}" ] || continue
  ROLES_SEEN=$((ROLES_SEEN+1))
  [ -n "$EFFORT" ] && EFFORTS_SEEN=$((EFFORTS_SEEN+1))

  # 1. Effort legality — model_flags.sh owns the per-engine rules; reuse them.
  MSG="$(bash "$SELF_DIR/model_flags.sh" "$ENGINE" "$MODEL" "$EFFORT" 2>&1 >/dev/null || true)"
  if [ -n "$MSG" ]; then warn "$ROLE: $MSG"; ISSUES=$((ISSUES+1)); fi

  # 2. Model plausibility.
  if [ -n "$MODEL" ]; then
    case "$ENGINE" in
      claude)
        BASE="${MODEL%\[1m\]}"                       # strip 1M-context suffix
        if ! printf '%s %s' "$CLAUDE_ALIASES" "$CLAUDE_PINNED" | tr ' ' '\n' | grep -qx -- "$BASE"; then
          case "$BASE" in
            claude-*-[0-9]*) warn "$ROLE: '$MODEL' isn't in this skill's known list — fine if it's a newer/dated ID, but verify with: claude -p hi --model '$MODEL'" ;;
            *) warn "$ROLE: '$MODEL' doesn't look like a claude alias or model ID (expected e.g. claude-opus-5, claude-sonnet-5, or opus/sonnet/haiku)"; ISSUES=$((ISSUES+1)) ;;
          esac
        fi ;;
      agy)
        # model_flags.sh may have appended an effort suffix — validate the same
        # string it will actually pass to `agy --model`.
        RESOLVED="$(bash "$SELF_DIR/model_flags.sh" agy "$MODEL" "$EFFORT" 2>/dev/null | sed -E "s/.*--model '([^']*)'.*/\1/")"
        if [ -n "$AGY_MODELS" ] && ! printf '%s\n' "$AGY_MODELS" | grep -qx -- "$RESOLVED"; then
          warn "$ROLE: agy has no model '$RESOLVED'. Available: $(printf '%s' "$AGY_MODELS" | tr '\n' ' ')"
          ISSUES=$((ISSUES+1))
        fi ;;
      grok)
        if [ -n "$GROK_MODELS" ] && ! printf '%s\n' "$GROK_MODELS" | grep -qx -- "$MODEL"; then
          case "$MODEL" in
            grok-*) warn "$ROLE: '$MODEL' isn't in grok models right now — fine if it's a newer/dated ID, but verify with: grok models" ;;
            *) warn "$ROLE: '$MODEL' doesn't look like a grok model ID (expected e.g. grok-4.6, grok-4.5). Available: $(printf '%s' "$GROK_MODELS" | tr '\n' ' ')"
               ISSUES=$((ISSUES+1)) ;;
          esac
        fi ;;
      codex)
        if [ -n "$CODEX_MODELS" ] && ! printf '%s\n' "$CODEX_MODELS" | grep -qx -- "$MODEL"; then
          case "$MODEL" in
            gpt-*|o[0-9]*) warn "$ROLE: '$MODEL' isn't in Codex's bundled catalog — fine if it is account-specific/newer, but verify with: codex debug models --bundled" ;;
            *) warn "$ROLE: '$MODEL' doesn't look like a Codex model ID (expected e.g. gpt-5.6-sol or gpt-5.6-terra)"
               ISSUES=$((ISSUES+1)) ;;
          esac
        elif [ -n "$EFFORT" ] && [ -n "$CODEX_MODEL_ROWS" ]; then
          SUPPORTED="$(printf '%s\n' "$CODEX_MODEL_ROWS" | awk -F '\t' -v m="$MODEL" '$1 == m { print $2; exit }')"
          if [ -n "$SUPPORTED" ] && ! printf '%s' "$SUPPORTED" | tr ',' '\n' | grep -qx -- "$EFFORT"; then
            warn "$ROLE: Codex model '$MODEL' does not support effort '$EFFORT' (supported: $SUPPORTED)"
            ISSUES=$((ISSUES+1))
          fi
        fi ;;
      *) warn "$ROLE: unknown engine '$ENGINE' (claude|agy|grok|codex)"; ISSUES=$((ISSUES+1)) ;;
    esac
  fi
done < <(rows)

# LEGACY CONFIG DETECTION. A team.json written before effort support is still
# perfectly VALID — every model resolves, nothing errors — so it sails through the
# checks above while quietly running every role at its model's default depth. That
# silence is the whole problem: the config looks fine and the run is under-powered.
LEGACY_PICKER="$(python3 - "$TEAM" <<'PY'
import json,sys
t=json.load(open(sys.argv[1]))
print(sum(1 for c in (t.get("roles") or {}).values() if (c or {}).get("picker_index") is not None))
PY
)"
if [ "$ROLES_SEEN" -gt 0 ] && [ "$EFFORTS_SEEN" -eq 0 ]; then
  warn "LEGACY CONFIG: no role sets 'effort' — every role will run at its model's default depth."
  warn "  Regenerate:  mv $TEAM $TEAM.bak && bash $SELF_DIR/init_team.sh --max"
  warn "  Or hand-add \"effort\" per role (architect xhigh, dev high, …). See references/team.schema.json."
  ISSUES=$((ISSUES+1))
fi
if [ "${LEGACY_PICKER:-0}" -gt 0 ]; then
  warn "LEGACY CONFIG: $LEGACY_PICKER role(s) use 'picker_index'. agy has a real --model now — set 'model' + 'effort' instead (e.g. gemini-3.6-flash-high)."
  ISSUES=$((ISSUES+1))
fi

if [ "$ISSUES" -eq 0 ]; then
  ok "team.json models + effort levels look valid"
else
  warn "$ISSUES model/effort issue(s) above — fix .bmad/team.json before spawning roles."
fi
exit 0
