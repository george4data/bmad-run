#!/usr/bin/env bash
# spawn_role.sh <role> <engine> [cwd] [model] [persona_skill] [launch_flags]
# Creates a cmux split in the current/working workspace, launches the engine's
# interactive CLI in it, switches model if given, loads the BMAD persona if given,
# and prints the new surface UUID (so the orchestrator can record it in run-state).
#
# [launch_flags]: extra CLI flags appended to the engine command (also via
# SPAWN_FLAGS env), e.g. for the agy reviewer:
#   "--sandbox --dangerously-skip-permissions"
#
# This launches a LIVE INTERACTIVE session (never -p / headless).
set -euo pipefail

ROLE="${1:?usage: spawn_role.sh <role> <engine> [cwd] [model] [persona_skill] [launch_flags]}"
ENGINE="${2:?engine required (claude|agy)}"
CWD="${3:-$PWD}"
MODEL="${4:-}"
PERSONA="${5:-}"
FLAGS="${6:-${SPAWN_FLAGS:-}}"
DIRECTION="${SPAWN_DIRECTION:-right}"   # left|right|up|down

# ALWAYS pass --workspace (from $CMUX_WORKSPACE_ID) so handles resolve.
WS="${CMUX_WORKSPACE_ID:-}"
WSARG=""; [ -n "$WS" ] && WSARG="--workspace $WS"

# Create the split in the current workspace (orchestrator's workspace by default).
# Capture both ref and UUID.
OUT="$(cmux new-split "$DIRECTION" $WSARG --focus false --id-format both 2>&1)" || {
  echo "ERROR: new-split failed: $OUT" >&2; exit 1; }

# Extract a surface ref (surface:N) and/or UUID from output. cmux prints both.
SURFACE_REF="$(printf '%s\n' "$OUT" | grep -oE 'surface:[0-9]+' | head -n1 || true)"
SURFACE_UUID="$(printf '%s\n' "$OUT" | grep -oiE '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' | head -n1 || true)"
TARGET="${SURFACE_UUID:-$SURFACE_REF}"
if [ -z "$TARGET" ]; then
  echo "ERROR: could not determine new surface id from: $OUT" >&2; exit 1
fi

send() { cmux send $WSARG --surface "$TARGET" "$1"; cmux send-key $WSARG --surface "$TARGET" Enter; }

# settle [timeout]: poll until the TUI idles; auto-answer the first-run trust
# dialog (we deliberately launched in this cwd). Blind sleeps break on dialogs.
settle() {
  local t="${1:-90}" end=$(( $(date +%s) + ${1:-90} )) screen stable=0
  while [ "$(date +%s)" -lt "$end" ]; do
    screen="$(cmux read-screen $WSARG --surface "$TARGET" --lines 14 2>/dev/null || true)"
    case "$screen" in
      # claude: numbered ("1. Yes…"); agy: arrow-select preset on "Yes, I trust"
      # — send '1' then Enter to cover both (the extra key is a no-op for each).
      *"Do you trust"*|*"trust the contents"*)
        cmux send $WSARG --surface "$TARGET" "1"; cmux send-key $WSARG --surface "$TARGET" Enter; sleep 2; stable=0; continue ;;
      *"esc to interrupt"*|*"Thinking"*|*"Working"*|*"Running"*|*"Generating"*) stable=0 ;;
      *"? for shortcuts"*|*"waiting for input"*|*"╰"*"╯"*)
        stable=$((stable+1)); [ "$stable" -ge 2 ] && return 0 ;;
      *) stable=0 ;;
    esac
    sleep 2
  done
  echo "WARN: surface did not settle within ${t}s" >&2
  return 2
}

# cd into the project (the split may inherit a different cwd)
send "cd \"$CWD\""
sleep 1

# Launch the interactive CLI (with role launch_flags if any)
case "$ENGINE" in
  claude) send "claude${FLAGS:+ $FLAGS}" ;;
  agy)    send "agy${FLAGS:+ $FLAGS}" ;;
  *) echo "ERROR: unknown engine '$ENGINE'" >&2; exit 1 ;;
esac

# Wait for boot + trust dialog before issuing in-session commands.
settle 90 || true

# Switch model if requested (claude aliases; agy needs picker_index via layout.sh)
if [ -n "$MODEL" ]; then
  send "/model $MODEL"
  settle 30 || true
fi

# Load BMAD persona/skill if requested (a real turn; may pause on a §5 prompt)
if [ -n "$PERSONA" ]; then
  send "$PERSONA"
  settle 120 || true
fi

cmux set-status role "$ROLE" $WSARG --surface "$TARGET" 2>/dev/null || true

# Emit identity for the orchestrator to capture
echo "ROLE=$ROLE"
echo "SURFACE_REF=${SURFACE_REF:-}"
echo "SURFACE_UUID=${SURFACE_UUID:-}"
echo "TARGET=$TARGET"
