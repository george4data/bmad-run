#!/usr/bin/env bash
# model_flags.sh <engine> [model] [effort]
#
# Resolves a role's model + reasoning effort into LAUNCH FLAGS for that engine's
# CLI, printed as one shell-ready line (empty if nothing is configured), e.g.
#
#   model_flags.sh claude 'claude-opus-5[1m]' xhigh
#     -> --model 'claude-opus-5[1m]' --effort xhigh
#   model_flags.sh agy gemini-3.6-flash high
#     -> --model 'gemini-3.6-flash-high' --effort high
#   model_flags.sh grok grok-4.6 xhigh
#     -> --model 'grok-4.6' --effort xhigh
#   model_flags.sh codex gpt-5.6-sol high
#     -> --model 'gpt-5.6-sol' -c 'model_reasoning_effort="high"'
#
# WHY LAUNCH FLAGS, NOT /model:
#   `claude`, `agy`, `grok`, and `codex` all accept `--model` at launch.
#   That path is deterministic (one command, no TUI dialog to race), it accepts
#   PINNED model IDs — the `/model` slash command is alias-only for claude — and
#   it is the ONLY deterministic way to set reasoning effort at spawn time. Codex
#   expresses effort as `-c model_reasoning_effort=...`; the other engines use
#   `--effort`. It also removes agy's old picker-index navigation entirely (agy
#   now has a real `--model`). To change either at RUNTIME in a live session,
#   send `/model` plus `/reasoning` (codex) or `/effort <level>` (other engines).
#
# EFFORT SUPPORT:
#   claude : low | medium | high | xhigh | max
#   grok   : low | medium | high | xhigh      (max is clamped to xhigh)
#   agy    : low | medium | high              (xhigh/max are clamped to high)
#   codex  : low | medium | high | xhigh | max | ultra
#   An effort a model doesn't support is ignored by the CLI, not an error, so
#   setting it on a non-reasoning model (e.g. haiku) is harmless.
set -uo pipefail

ENGINE="${1:?usage: model_flags.sh <engine> [model] [effort]}"
MODEL="${2:-}"
EFFORT="${3:-}"

# normalize: lowercase + strip whitespace
EFFORT="$(printf '%s' "$EFFORT" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
case "$EFFORT" in auto|unset|default) EFFORT="" ;; esac   # "let the CLI decide"

case "$ENGINE" in
  claude)
    case "$EFFORT" in
      ""|low|medium|high|xhigh|max) ;;
      *) echo "WARN: effort '$EFFORT' invalid for claude (low|medium|high|xhigh|max) — ignoring." >&2
         EFFORT="" ;;
    esac
    ;;
  agy)
    case "$EFFORT" in
      ""|low|medium|high) ;;
      xhigh|max)
        echo "WARN: agy supports low|medium|high only — clamping effort '$EFFORT' to 'high'." >&2
        EFFORT="high" ;;
      *) echo "WARN: effort '$EFFORT' invalid for agy (low|medium|high) — ignoring." >&2
         EFFORT="" ;;
    esac
    # agy model IDs BAKE the effort into the slug (`agy models` lists
    # gemini-3.6-flash-high, …-medium, …-low). If the configured model has no
    # effort suffix but an effort is set, append it so `--model` names a real ID.
    if [ -n "$MODEL" ] && [ -n "$EFFORT" ]; then
      case "$MODEL" in
        *-low|*-medium|*-high) ;;                 # already effort-qualified
        *-thinking|gpt-*|claude-*) ;;             # non-Gemini agy models: no suffix scheme
        *) MODEL="${MODEL}-${EFFORT}" ;;
      esac
    fi
    ;;
  grok)
    case "$EFFORT" in
      ""|low|medium|high|xhigh) ;;
      max)
        echo "WARN: grok supports low|medium|high|xhigh only — clamping effort 'max' to 'xhigh'." >&2
        EFFORT="xhigh" ;;
      *) echo "WARN: effort '$EFFORT' invalid for grok (low|medium|high|xhigh) — ignoring." >&2
         EFFORT="" ;;
    esac
    ;;
  codex)
    case "$EFFORT" in
      ""|low|medium|high|xhigh|max|ultra) ;;
      *) echo "WARN: effort '$EFFORT' invalid for codex (low|medium|high|xhigh|max|ultra) — ignoring." >&2
         EFFORT="" ;;
    esac
    ;;
  *) echo "ERROR: unknown engine '$ENGINE' (claude|agy|grok|codex)" >&2; exit 1 ;;
esac

OUT=""
# Single-quote the model: claude's 1M-context IDs contain brackets
# (`claude-opus-5[1m]`), which the shell would otherwise glob.
[ -n "$MODEL" ]  && OUT="--model '$MODEL'"
if [ -n "$EFFORT" ]; then
  if [ "$ENGINE" = "codex" ]; then
    OUT="${OUT:+$OUT }-c 'model_reasoning_effort=\"$EFFORT\"'"
  else
    OUT="${OUT:+$OUT }--effort $EFFORT"
  fi
fi
printf '%s\n' "$OUT"
