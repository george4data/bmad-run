#!/usr/bin/env bash
# read_reply.sh <surface> [lines]
# Reads the agent's latest reply from a surface.
#
# SENTINEL-AWARE: if the reply was produced under send_prompt.sh's output
# contract, the answer sits between <<<BMAD:REPLY>>> and <<<BMAD:DONE>>> marker
# lines — we extract the LAST such block (clean, no TUI chrome, no truncation
# guessing). A lone <<<BMAD:BLOCKED reason=...>>> line is returned as-is so the
# caller can react. With no markers on screen, falls back to the raw screen text
# (the orchestrator extracts the last message and ignores the input box).
#
# Defaults to scrollback when lines > 120 or SCROLLBACK=1. ALWAYS passes
# --workspace so the surface handle resolves.
set -euo pipefail

SURFACE="${1:?usage: read_reply.sh <surface> [lines]}"
LINES="${2:-200}"
WS="${CMUX_WORKSPACE_ID:-}"
WSARG=""; [ -n "$WS" ] && WSARG="--workspace $WS"

if [ "${SCROLLBACK:-0}" = "1" ] || [ "$LINES" -gt 120 ]; then
  RAW="$(cmux read-screen $WSARG --surface "$SURFACE" --scrollback --lines "$LINES")"
else
  RAW="$(cmux read-screen $WSARG --surface "$SURFACE" --lines "$LINES")"
fi

printf '%s\n' "$RAW" | python3 -c '
import sys, re
raw = sys.stdin.read()
lines = raw.splitlines()

# Markers are plain tokens (markdown-inert). Match them loosely: TUIs add
# prefixes like "⏺ " and may pad; require the token, not an exact line.
B = re.compile(r"\bBMAD_BLOCKED\b")
S = re.compile(r"\bBMAD_REPLY_BEGIN\b")
E = re.compile(r"\bBMAD_REPLY_END\b")
blocked = [i for i, l in enumerate(lines) if B.search(l)]
starts  = [i for i, l in enumerate(lines) if S.search(l)]
ends    = [i for i, l in enumerate(lines) if E.search(l)]

def emit(text):
    sys.stdout.write(text.rstrip() + "\n")

if blocked and (not ends or blocked[-1] > ends[-1]):
    emit(lines[blocked[-1]].strip())
    sys.exit(0)

if starts and ends:
    # last complete REPLY..DONE block
    e = ends[-1]
    s = max((i for i in starts if i < e), default=None)
    if s is not None:
        body = "\n".join(lines[s + 1 : e]).strip()
        if body:
            emit(body)
            sys.exit(0)

# Fallback: raw screen text (no sentinel found — agy, or contract disabled).
emit(raw)
'
