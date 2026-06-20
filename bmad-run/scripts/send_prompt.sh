#!/usr/bin/env bash
# send_prompt.sh <surface> <text | @file | @->
#   <text>   : send inline (used when short & single-line)
#   @FILE    : tell the agent to read FILE
#   @-       : read prompt body from stdin, write to a tempfile, tell agent to read it
#
# Picks inline vs file mode automatically for the <text> form:
#   - multi-line OR longer than 400 chars  -> file mode (safer for TUIs)
#   - otherwise                            -> inline
#
# SENTINEL PROTOCOL (default ON; set BMAD_NO_SENTINEL=1 to disable):
# every prompt gets an output contract appended telling the agent to wrap its
# final answer between <<<BMAD:REPLY>>> and <<<BMAD:DONE>>> marker lines (or
# print <<<BMAD:BLOCKED reason=...>>> if stuck). This makes reply extraction
# (read_reply.sh) engine-agnostic and immune to TUI chrome — the screen stays
# the human-visible bus; the markers just make it machine-parseable.
set -euo pipefail

SURFACE="${1:?usage: send_prompt.sh <surface> <text|@file|@->}"
shift
ARG="${1:?prompt required}"

# ALWAYS pass --workspace (from $CMUX_WORKSPACE_ID) so the surface handle resolves.
WS="${CMUX_WORKSPACE_ID:-}"
WSARG=""; [ -n "$WS" ] && WSARG="--workspace $WS"

# Write prompt files IN-TREE (project's .bmad/prompts/) — not /tmp — so sub-agents
# don't hit an "outside workspace" read prompt. NO suffix after the X's (macOS
# (BSD) mktemp returns a template like `…XXXXXX.md` LITERALLY).
PDIR="${BMAD_PROMPT_DIR:-.bmad/prompts}"
mkdir -p "$PDIR" 2>/dev/null || PDIR="${TMPDIR:-/tmp}"
mkprompt() { mktemp "$PDIR/bmad-prompt.XXXXXX"; }

# Markers are plain tokens on their own lines — angle-bracket markers like
# <<<BMAD:DONE>>> get mangled by the TUI's markdown renderer (verified: rendered
# as <<BMAD:DONE>>), which breaks extraction. Plain words are markdown-inert.
SENTINEL_CONTRACT='
---
Output contract (bmad-run): when you are COMPLETELY finished, print your final
answer between two marker lines, each on its own line, exactly:
BMAD_REPLY_BEGIN
(your full answer here)
BMAD_REPLY_END
If you are blocked and cannot finish, print a single line
BMAD_BLOCKED: <one-line reason> instead. Do not use these markers anywhere else.'

append_contract() {  # append_contract <file>
  [ "${BMAD_NO_SENTINEL:-0}" = "1" ] && return 0
  printf '%s\n' "$SENTINEL_CONTRACT" >> "$1"
}

send_line() { cmux send $WSARG --surface "$SURFACE" "$1"; cmux send-key $WSARG --surface "$SURFACE" Enter; }

abspath() {  # the agent pane may have a DIFFERENT cwd — relative paths break
  case "$1" in
    /*) printf '%s' "$1" ;;
    *)  printf '%s/%s' "$(cd "$(dirname "$1")" && pwd)" "$(basename "$1")" ;;
  esac
}

tell_to_read() {
  local f; f="$(abspath "$1")"
  send_line "Read the instructions in $f and act on them. Do not ask me to paste them again."
}

case "$ARG" in
  @-)
    F="$(mkprompt)"
    cat > "$F"
    append_contract "$F"
    tell_to_read "$F"
    echo "PROMPT_FILE=$F"
    ;;
  @*)
    F="${ARG#@}"
    [ -f "$F" ] || { echo "ERROR: file not found: $F" >&2; exit 1; }
    # Don't mutate the caller's file; wrap it so the contract still applies.
    if [ "${BMAD_NO_SENTINEL:-0}" = "1" ]; then
      tell_to_read "$F"
    else
      W="$(mkprompt)"
      { printf 'Read and follow the instructions in %s.\n' "$F"; printf '%s\n' "$SENTINEL_CONTRACT"; } > "$W"
      tell_to_read "$W"
      echo "PROMPT_FILE=$W"
    fi
    ;;
  *)
    # decide inline vs file (sentinel contract forces file mode so the markers
    # arrive intact — inline only when sentinels are disabled and text is short)
    LEN=${#ARG}
    if [ "${BMAD_NO_SENTINEL:-0}" = "1" ] && ! printf '%s' "$ARG" | grep -q $'\n' && [ "$LEN" -le 400 ]; then
      send_line "$ARG"
    else
      F="$(mkprompt)"
      printf '%s\n' "$ARG" > "$F"
      append_contract "$F"
      tell_to_read "$F"
      echo "PROMPT_FILE=$F"
    fi
    ;;
esac
