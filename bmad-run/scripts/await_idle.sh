#!/usr/bin/env bash
# await_idle.sh <surface> [timeout_seconds] [engine]
# Blocks until the agent in <surface> finishes its turn, OR needs a permission
# answer, OR times out.
#
# Two detection paths:
#   EVENTS (claude + codex, preferred): the agent fires agent.hook.* events the
#     instant state changes. We stream `cmux events` filtered to
#     Stop/PermissionRequest/SessionEnd. Latency: ~instant (vs 2s polls).
#     Heartbeats arrive every ~15s, so the stream is never silent and deadline
#     checks always run.
#     Routing: events DO carry surface_id (re-verified 2026-09-11 — an earlier
#     note here claiming it is null was stale, and routing through the
#     Claude-only session registry in ~/.cmuxterm/claude-hook-sessions.json was
#     an unnecessary second failure point). We match surface_id first and fall
#     back to session_id. Each heartbeat also samples the screen, so a turn that
#     ended before we attached, or an engine that turns out not to emit, still
#     resolves instead of hanging to the deadline.
#   POLLING (agy, grok): screen-marker heuristics at 2s. These emit no hook
#     events today. `cmux hooks grok install` exists if that changes.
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
# `cmux list-pane-surfaces` lists only the CALLER'S OWN pane, so it can never see
# a sibling agent pane — it returned 1 line here while the workspace held 4 agents
# (verified 2026-09-11). That silently produced an empty UUID, which skipped the
# events path and dropped every sibling surface into polling. `cmux tree` is
# workspace-wide and is the correct source. Match the ref with a word boundary so
# `surface:1` cannot swallow `surface:13`.
SURFACE_UUID=""
case "$SURFACE" in
  *-*-*-*-*) SURFACE_UUID="$SURFACE" ;;        # already a UUID
  *) SURFACE_UUID="$(cmux tree $WSARG --id-format both 2>/dev/null \
       | grep -wE "$SURFACE" | grep -oiE '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' | head -n1 || true)"
     # Fall back to the old pane-scoped lookup (covers the caller's own surface).
     [ -n "$SURFACE_UUID" ] || SURFACE_UUID="$(cmux list-pane-surfaces $WSARG --id-format both 2>/dev/null \
       | grep -wE "$SURFACE" | grep -oiE '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' | head -n1 || true)" ;;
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
  # Cheap pre-check: if the pane is ALREADY settled at call time there is no
  # event still to come, and waiting for the first ~15s heartbeat to notice is
  # pure latency.
  #
  # RACE: callers send a prompt and immediately await. The agent takes a beat to
  # pick it up, so a single read can catch the PREVIOUS turn's idle screen and
  # report the new turn already done. Require TWO idle reads a few seconds apart,
  # which a just-started turn cannot satisfy. needs_input is exempt: a prompt on
  # screen is unambiguous and cannot be left over from a turn we just ended.
  local pre pre2
  pre="$(cmux read-screen $WSARG --surface "$SURFACE" --lines 14 2>/dev/null || true)"
  if [ -n "$pre" ]; then
    needs_input "$pre" && { echo "needs_input"; exit 3; }
    if is_idle "$pre"; then
      sleep 4
      pre2="$(cmux read-screen $WSARG --surface "$SURFACE" --lines 14 2>/dev/null || true)"
      needs_input "$pre2" && { echo "needs_input"; exit 3; }
      if [ -n "$pre2" ] && is_idle "$pre2"; then echo "idle"; exit 0; fi
    fi
  fi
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
      # Second belt: read the screen too. An engine can emit hook events without
      # being in the Claude-only registry (codex does — verified 2026-09-11), and
      # a turn that ended before we attached leaves no event to catch. Screen
      # evidence is only ever allowed to conclude idle/needs_input here; a crash
      # verdict stays with SessionEnd, which cannot be misread.
      local hb_screen
      hb_screen="$(cmux read-screen $WSARG --surface "$SURFACE" --lines 14 2>/dev/null || true)"
      if [ -n "$hb_screen" ]; then
        needs_input "$hb_screen" && { echo "needs_input"; exit 3; }
        is_idle "$hb_screen" && { echo "idle"; exit 0; }
      fi
      continue
    fi
    # Route by surface_id FIRST (events carry it — verified 2026-09-11), falling
    # back to the session id. Either identifies this pane; requiring the session
    # alone made the path depend on the Claude-only registry.
    matched=1
    [ -n "$SURFACE_UUID" ] && [[ "$line" == *"$SURFACE_UUID"* ]] && matched=0
    [ -n "$sess" ] && [[ "$line" == *"$sess"* ]] && matched=0
    [ "$matched" -eq 0 ] || continue
    # A hook fires twice: phase "received" then "completed". Ignore the tail so a
    # stale completed-frame for the PREVIOUS turn cannot report this one done.
    [[ "$line" == *'"phase":"completed"'* ]] && continue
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
  # Idle markers. The busy checks above have already returned, so anything that
  # reliably identifies the composer/status bar means "turn over".
  # NOTE: current Claude Code renders its idle status bar as
  #   ⏵⏵ auto mode on (shift+tab to cycle) · ← for agents
  # which matched NONE of the historical markers below, so an idle Claude pane
  # was never recognised as idle and every wait ran to its deadline
  # (verified 2026-09-11). "shift+tab to cycle" is present in every permission
  # mode (auto / plan / accept-edits), so it is the stable one.
  case "$screen" in
    *"shift+tab to cycle"*|*"auto mode on"*|*"plan mode on"*|*"accept edits on"* \
    |*"? for shortcuts"*|*"waiting for input"*|*"Press up"*|*"Type a message"* \
    |*"╰"*"╯"*) return 0 ;;
  esac
  # codex: do NOT treat the composer placeholder "Ask Codex to do anything" as an
  # idle marker — it is visible while working too. And the braille dots around it
  # are an AMBIENT background animation present when idle as well, so they are not
  # a busy signal either (both were tried on 2026-09-11 and both misreported).
  # Codex's only reliable screen tells are the busy strings already checked above
  # ("Working", "esc to interrupt", "Thinking", …). Codex is on the events path
  # anyway; this branch is the fallback, and it stays deliberately conservative:
  # an explicit engine hint is required before a bare prompt marker means idle.
  if [ "$ENGINE" = "codex" ]; then
    case "$screen" in *"›"*) return 0 ;; esac
  fi
  return 1
}
# Bare shell prompt = the agent process is GONE (crash/exit), not idle.
# Must be judged on the LAST non-empty line only, and only when no TUI chrome is
# present anywhere on screen. The old form matched "$ " / "% " ANYWHERE in the
# 14-line capture, so ordinary agent output containing a percentage or a shell
# snippet was reported as a crashed pane — the false "crashed (shell prompt)"
# verdict seen repeatedly on healthy panes (2026-09-11).
is_shell() {
  local screen="$1" last
  # Any TUI chrome at all means the agent is alive, whatever the last line says.
  case "$screen" in
    *"esc to interrupt"*|*"? for shortcuts"*|*"Type a message"*|*"auto mode on"* \
    |*"for agents"*|*"Ask Codex"*|*"╰"*|*"╭"*|*"│"*) return 1 ;;
  esac
  last="$(printf '%s\n' "$screen" | sed -e 's/[[:space:]]*$//' -e '/^$/d' | tail -n1)"
  [ -n "$last" ] || return 1
  case "$last" in
    *'$'|*'%'|*'#'|*'$ '|*'% '|*'# ') return 0 ;;
  esac
  return 1
}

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
# claude and codex both emit agent.hook.* carrying surface_id (verified
# 2026-09-11: source="codex", surface_id set, while the Claude-only session
# registry knows nothing about it). So the events path no longer requires a
# registry hit — the surface UUID is enough, and the heartbeat screen-check makes
# it self-healing if this particular session turns out not to emit.
# grok and agy emit nothing today, so they keep the 2s polling path. If grok hooks
# are installed later (`cmux hooks grok install`), add it to this list.
if [ -n "$SURFACE_UUID" ] && { [ -z "$ENGINE" ] || [ "$ENGINE" = "claude" ] || [ "$ENGINE" = "codex" ]; }; then
  INFO="$(session_for_surface)" || true
  SESS=""
  [ -n "${INFO:-}" ] && { set -- $INFO; SESS="$1"; }
  await_via_events "$SESS"
  exit $?                # propagate the events-path verdict (pipeline subshell)
fi
await_via_polling
