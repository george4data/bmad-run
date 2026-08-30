#!/usr/bin/env bash
# spawn_role.sh <role> <engine> [cwd] [model] [persona_skill] [launch_flags] [effort]
# Creates a cmux split in the current/working workspace, launches the engine's
# interactive CLI in it ON THE ROLE'S MODEL + REASONING EFFORT, loads the BMAD
# persona if given, and prints the new surface UUID (so the orchestrator can
# record it in run-state).
#
# [model]  : engine model ID/alias, e.g. claude-opus-5, 'claude-opus-5[1m]',
#            gemini-3.6-flash-high, grok-4.6, gpt-5.6-sol.
# [effort] : reasoning effort — claude low|medium|high|xhigh|max,
#            grok low|medium|high|xhigh, agy low|medium|high,
#            codex low|medium|high|xhigh|max|ultra.
#            Also via SPAWN_EFFORT env. Both are passed as LAUNCH FLAGS
#            (--model/--effort) by model_flags.sh, NOT via the /model slash
#            command: that is deterministic and is the only way to pin effort at
#            spawn time. See model_flags.sh for the rationale.
# [launch_flags]: extra CLI flags appended to the engine command (also via
#            SPAWN_FLAGS env), e.g. for the agy reviewer:
#            "--sandbox --dangerously-skip-permissions"
#            grok reviewer: "--sandbox read-only --always-approve"
#
# This launches a LIVE INTERACTIVE session (never -p / headless).
set -euo pipefail

ROLE="${1:?usage: spawn_role.sh <role> <engine> [cwd] [model] [persona_skill] [launch_flags] [effort]}"
ENGINE="${2:?engine required (claude|agy|grok|codex)}"
CWD="${3:-$PWD}"
MODEL="${4:-${SPAWN_MODEL:-}}"
PERSONA="${5:-}"
FLAGS="${6:-${SPAWN_FLAGS:-}}"
EFFORT="${7:-${SPAWN_EFFORT:-}}"
DIRECTION="${SPAWN_DIRECTION:-right}"   # left|right|up|down

SELF_DIR="$(cd "$(dirname "$0")" && pwd)"
# --model/--effort flags for this engine ("" if neither is configured).
MFLAGS="$(bash "$SELF_DIR/model_flags.sh" "$ENGINE" "$MODEL" "$EFFORT")"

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
      # claude: numbered ("1. Yes…"); agy/grok/codex: interactive selection.
      # — send '1' then Enter to cover both (the extra key is a no-op for each).
      *"Do you trust"*|*"trust the contents"*|*"Trust this folder"*|*"Trust this project"*)
        cmux send $WSARG --surface "$TARGET" "1"; cmux send-key $WSARG --surface "$TARGET" Enter; sleep 2; stable=0; continue ;;
      # grok keeps the composer box visible while generating; "Waiting for
      # response" / "Esc:cancel" are the live busy chrome (not the ╰╯ box).
      *"esc to interrupt"*|*"Waiting for response"*|*"Esc:cancel"* \
      |*"Thinking"*|*"Working"*|*"Running"*|*"Generating"*) stable=0 ;;
      *"? for shortcuts"*|*"waiting for input"*|*"Type a message"*|*"╰"*"╯"*)
        stable=$((stable+1)); [ "$stable" -ge 2 ] && return 0 ;;
      *"›"*)
        if [ "$ENGINE" = "codex" ]; then
          stable=$((stable+1)); [ "$stable" -ge 2 ] && return 0
        else
          stable=0
        fi ;;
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

# Launch the interactive CLI on the role's model + effort (plus role launch_flags).
# grok's default permission-prompt highlight is "Always allow on all sessions"
# — pin allow-once so an orchestrator Enter never grants persist. See SKILL §5.
case "$ENGINE" in
  claude) send "claude${MFLAGS:+ $MFLAGS}${FLAGS:+ $FLAGS}" ;;
  agy)    send "agy${MFLAGS:+ $MFLAGS}${FLAGS:+ $FLAGS}" ;;
  grok)   send "GROK_DEFAULT_SELECTED_PERMISSION=allow_once grok${MFLAGS:+ $MFLAGS}${FLAGS:+ $FLAGS}" ;;
  codex)  send "codex --no-alt-screen${MFLAGS:+ $MFLAGS}${FLAGS:+ $FLAGS}" ;;
  *) echo "ERROR: unknown engine '$ENGINE' (claude|agy|grok|codex)" >&2; exit 1 ;;
esac

# Wait for boot + trust dialog before issuing in-session commands.
settle 90 || true

# A bad model ID doesn't fail the launch — the TUI boots and complains on screen.
# Surface it rather than letting the role silently run on the wrong model.
if [ -n "$MODEL" ]; then
  SCR="$(cmux read-screen $WSARG --surface "$TARGET" --lines 30 2>/dev/null || true)"
  case "$SCR" in
    *"issue with the selected model"*|*"may not exist"*|*"unknown flag"*|*"Unknown model"*|*"invalid model"*|*"unsupported reasoning effort"*)
      echo "WARN: '$ENGINE' rejected model '$MODEL' (effort='${EFFORT:-default}') for role '$ROLE'. Check .bmad/team.json." >&2 ;;
  esac
fi

# Load BMAD persona/skill if requested (a real turn; may pause on a §5 prompt)
if [ -n "$PERSONA" ]; then
  if [ "$ENGINE" = "codex" ]; then
    case "$PERSONA" in \$*) ;; *) PERSONA="\$$PERSONA" ;; esac
  fi
  send "$PERSONA"
  settle 120 || true
fi

cmux set-status role "$ROLE" $WSARG --surface "$TARGET" 2>/dev/null || true

# Emit identity for the orchestrator to capture
echo "ROLE=$ROLE"
echo "SURFACE_REF=${SURFACE_REF:-}"
echo "SURFACE_UUID=${SURFACE_UUID:-}"
echo "TARGET=$TARGET"
echo "MODEL=${MODEL:-default}"
echo "EFFORT=${EFFORT:-default}"
