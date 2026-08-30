#!/usr/bin/env bash
# await_idle.sh <surface> [timeout_seconds] [engine]
# Blocks until the agent in <surface> finishes its turn, OR needs a permission
# answer, OR times out.
#
# Two detection paths:
#   EVENTS (claude, preferred — verified 2026-06-09): the cmux Claude wrapper
#     fires agent.hook.* events the instant state changes. We stream
#     `cmux events` filtered to Stop/PermissionRequest/SessionEnd and match our
#     session. Latency: ~instant (vs 2s polls). Heartbeats arrive every ~15s,
#     so the stream is never silent and deadline checks always run.
#     Routing: events carry session_id (surface_id is null); the session for a
#     surface comes from ~/.cmuxterm/claude-hook-sessions.json (surfaceId field).
#   POLLING (agy, grok, codex, + any Claude session not registered by the
#     wrapper): screen-marker heuristics. These engines are not in cmux's
#     Claude-wrapper matrix, so they always use polling.
#
# Exit codes:
#   0  idle        — turn complete, safe to read the reply (R4)
#   3  needs_input — agent paused on a permission/confirmation prompt. Caller MUST
#                    read the screen, classify (SKILL §5), send the keystroke
#                    (R5: characters via `cmux send`, NEVER pick "always allow"),
#                    then call await_idle again. Loop until 0.
#   4  crashed     — session ended / shell prompt where the TUI should be.
#                    Caller should respawn (respawn-pane) and replay the prompt.
#   2  timeout     — caller must surface to the human, NOT assume completion.
set -uo pipefail

SURFACE="${1:?usage: await_idle.sh <surface> [timeout] [engine]}"
TIMEOUT="${2:-600}"
ENGINE="${3:-}"

WS="${CMUX_WORKSPACE_ID:-}"
WSARG=""; [ -n "$WS" ] && WSARG="--workspace $WS"

START=$(date +%s)
DEADLINE=$(( START + TIMEOUT ))
SESSIONS_FILE="$HOME/.cmuxterm/claude-hook-sessions.json"

# --- resolve surface arg to a UUID (events/sessions are keyed by UUID) --------
SURFACE_UUID=""
case "$SURFACE" in
  *-*-*-*-*) SURFACE_UUID="$SURFACE" ;;        # already a UUID
  *) SURFACE_UUID="$(cmux list-pane-surfaces $WSARG --id-format both 2>/dev/null \
       | grep -i "$SURFACE" | grep -oiE '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' | head -n1 || true)" ;;
esac

# --- find the wrapped-claude session for this surface --------------------------
# Prints "<session_uuid> <lifecycle> <updated_at_epoch>" or nothing.
session_for_surface() {
  [ -f "$SESSIONS_FILE" ] || return 1
  python3 - "$SESSIONS_FILE" "$SURFACE_UUID" <<'PY' 2>/dev/null
import json, sys
data = json.load(open(sys.argv[1])); target = sys.argv[2].upper()
best = None
for sid, s in (data.get("sessions") or {}).items():
    if (s.get("surfaceId") or "").upper() == target:
        if best is None or s.get("updatedAt", 0) > best.get("updatedAt", 0):
            best = s
if best:
    print(best["sessionId"], best.get("agentLifecycle", "unknown"), int(best.get("updatedAt", 0)))
PY
}

# ==============================================================================
# EVENTS PATH (claude sessions registered by the cmux wrapper)
# ==============================================================================
await_via_events() {
  local sess="$1"
  # The event stream's session ids are prefixed, e.g. "claude-<uuid>".
  # Heartbeats (~15s) guarantee the read loop wakes to check the deadline and
  # re-check the lifecycle file (covers events that fired before we attached).
  #
  # IMPORTANT: `cmux events` ignores EPIPE (verified) — a plain pipeline leaves
  # an orphaned listener per call. So we run it against a FIFO with its PID
  # captured and kill it on exit, whatever the verdict.
  local fifo evpid
  fifo="$(mktemp -u "${TMPDIR:-/tmp}/bmad-await.XXXXXX")"
  mkfifo "$fifo" || { echo "mkfifo failed" >&2; return 2; }
  cmux events --category agent \
      --name agent.hook.Stop --name agent.hook.PermissionRequest \
      --name agent.hook.SessionEnd --no-ack >"$fifo" 2>/dev/null &
  evpid=$!
  trap '{ kill "$evpid"; wait "$evpid"; } 2>/dev/null; rm -f "$fifo"' EXIT
  while IFS= read -r line; do
    if [[ "$line" == *'"type":"heartbeat"'* ]]; then
      [ "$(date +%s)" -ge "$DEADLINE" ] && { echo "timeout after ${TIMEOUT}s — DO NOT assume completion" >&2; exit 2; }
      # Belt-and-suspenders: lifecycle recorded AFTER we started counts as truth.
      local info; info="$(session_for_surface)" || true
      if [ -n "${info:-}" ]; then
        set -- $info
        local lc="$2" up="$3"
        if [ "$up" -gt "$START" ]; then
          [ "$lc" = "idle" ] && { echo "idle"; exit 0; }
          [ "$lc" = "needsInput" ] && { echo "needs_input"; exit 3; }
        fi
      fi
      continue
    fi
    [[ "$line" == *"$sess"* ]] || continue
    case "$line" in
      *'"name":"agent.hook.Stop"'*)              echo "idle"; exit 0 ;;
      *'"name":"agent.hook.PermissionRequest"'*) echo "needs_input"; exit 3 ;;
      *'"name":"agent.hook.SessionEnd"'*)        echo "crashed (session ended)"; exit 4 ;;
    esac
  done < "$fifo"
  # EOF: the stream closed (cmux restart etc.) — treat as timeout, caller decides.
  echo "event stream closed" >&2; exit 2
}

# ==============================================================================
# POLLING PATH (agy/grok/codex, or Claude sessions the wrapper didn't register)
# ==============================================================================
needs_input() {
  case "$1" in
    *"Do you want to proceed"*|*"and don't ask again"*|*"No, and tell"* \
    |*"Allow access"*|*"Allow this"*|*"allow this tool"*|*"Tab to amend"* \
    |*"Would you like"*|*"Do you trust"*|*"❯ 1. Yes"*|*"❯ 1."* \
    |*"Allow once"*|*"Always allow"*|*"Reject once"* \
    |*"Trust this folder"*|*"Trust this project"* \
    |*"Yes, proceed"*|*"Do you want to run this command"* \
    |*"Press enter to confirm"*) return 0 ;;
  esac
  return 1
}
is_idle() {
  local screen="$1"
  case "$ENGINE" in
    claude) case "$screen" in *"esc to interrupt"*) return 1 ;; esac ;;
    # grok keeps the composer box (╰╯) on screen WHILE generating. The live
    # chrome for a turn is "Waiting for response…" + "Esc:cancel" — verified
    # 2026-08-22 against grok 1.0.5. Do NOT treat the box as idle until those
    # are gone. (The status-bar word "always-approve" is mode, not a prompt.)
    grok)   case "$screen" in
              *"Waiting for response"*|*"Esc:cancel"*|*"esc to interrupt"*|*"esc to stop"*) return 1 ;;
            esac ;;
    agy)    case "$screen" in *"esc to cancel"*|*"Cancel"*) return 1 ;; esac ;;
    codex)  case "$screen" in
              *"esc to interrupt"*|*"Working"*|*"Thinking"*|*"Running"*|*"Compacting"*) return 1 ;;
            esac ;;
  esac
  case "$screen" in
    *"esc to interrupt"*|*"Waiting for response"*|*"Thinking"*|*"Working"* \
    |*"Running"*|*"Generating"*|*"Compacting"*) return 1 ;;
  esac
  case "$screen" in
    *"? for shortcuts"*|*"waiting for input"*|*"Press up"*|*"Type a message"* \
    |*"╰"*"╯"*) return 0 ;;
  esac
  if [ "$ENGINE" = "codex" ]; then
    case "$screen" in *"›"*) return 0 ;; esac
  fi
  return 1
}
# Bare shell prompt = the agent process is GONE (crash/exit), not idle.
is_shell() { case "$1" in *"\$ "*|*"% "*|*"# ") return 0 ;; esac; return 1; }

await_via_polling() {
  local stable=0 screen
  while :; do
    [ "$(date +%s)" -ge "$DEADLINE" ] && {
      echo "timeout after ${TIMEOUT}s — DO NOT assume completion" >&2; exit 2; }
    screen="$(cmux read-screen $WSARG --surface "$SURFACE" --lines 14 2>/dev/null || true)"
    if needs_input "$screen"; then echo "needs_input"; exit 3; fi
    if is_idle "$screen"; then
      stable=$((stable+1))
      [ "$stable" -ge 2 ] && { echo "idle"; exit 0; }
    elif is_shell "$screen"; then
      stable=$((stable+1))
      [ "$stable" -ge 2 ] && { echo "crashed (shell prompt)"; exit 4; }
    else
      stable=0
    fi
    sleep 2
  done
}

# --- dispatch -----------------------------------------------------------------
# Only Claude participates in cmux's Claude-wrapper event stream. An empty
# engine preserves the historical auto-detect behavior for older callers.
if { [ -z "$ENGINE" ] || [ "$ENGINE" = "claude" ]; } && [ -n "$SURFACE_UUID" ]; then
  INFO="$(session_for_surface)" || true
  if [ -n "${INFO:-}" ]; then
    set -- $INFO
    await_via_events "$1"
    exit $?              # propagate the events-path verdict (pipeline subshell)
  fi
fi
await_via_polling
