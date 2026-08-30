#!/usr/bin/env bash
# layout.sh <mode> [cwd] [horizontal|vertical]
#   mode = grid | all          -> all 6 core agents (default)
#          brainstorm|design|dev -> grid of just that phase's agents (subset)
#   orientation = horizontal   -> orchestrator left, agents in a 3x2 grid (default)
#                 vertical     -> orchestrator top, agents in a 2x3 grid
#
# Topology: agents are built as visible split PANES in the ORCHESTRATOR'S CURRENT
# workspace (one workspace == one project; the sidebar lists projects, not phases).
# We never create a second workspace and never use `--layout`/`--command` to launch
# engines — those produce cmux "agent" surfaces and/or hit cross-workspace handle
# issues. Instead we make plain TERMINAL panes via `new-split` and TYPE the engine
# in with `cmux send` (the proven-drivable path), carrying `--workspace` on EVERY
# op so surface handles always resolve (a bare handle errors with the misleading
# "Surface is not a terminal").
#
# Horizontal grid: ≤3 columns, wrapping into rows (6 roles -> 3x2).
# Vertical grid: ≤2 columns, wrapping into rows (6 roles -> 2x3).
# Only the FIRST split touches the orchestrator pane; the rest subdivide the
# agent area.
#
# Requires: cmux (run inside it), python3, .bmad/team.json. Never headless (-p).
set -euo pipefail

MODE="${1:-grid}"
CWD="${2:-$PWD}"
ORIENTATION="${3:-}"
[ -n "$ORIENTATION" ] || ORIENTATION="$(sed -n '1p' "$CWD/.bmad/layout" 2>/dev/null || true)"
[ -n "$ORIENTATION" ] || ORIENTATION="horizontal"
TEAM=".bmad/team.json"
SELF_DIR="$(cd "$(dirname "$0")" && pwd)"   # for model_flags.sh
[ -f "$TEAM" ] || { echo "ERROR: $TEAM missing. Run init_team.sh first." >&2; exit 1; }

WS="${CMUX_WORKSPACE_ID:-}"
[ -n "$WS" ] || { echo "ERROR: CMUX_WORKSPACE_ID unset — run this inside a cmux terminal." >&2; exit 1; }
ORCH_SURF="${CMUX_SURFACE_ID:-}"      # orchestrator's own pane (don't launch into it)
case "$ORIENTATION" in
  horizontal) COLS=3; FIRST_DIR="right" ;;
  vertical)   COLS=2; FIRST_DIR="down" ;;
  *) echo "ERROR: unknown orientation '$ORIENTATION' (horizontal|vertical)" >&2; exit 1 ;;
esac

case "$MODE" in
  grid|all)   ROLES=(pm analyst architect ux dev reviewer) ;;
  brainstorm) ROLES=(pm analyst architect) ;;
  design)     ROLES=(architect ux) ;;
  dev)        ROLES=(scrummaster dev reviewer) ;;
  *) echo "ERROR: unknown mode '$MODE' (grid|all|brainstorm|design|dev)" >&2; exit 1 ;;
esac
N=${#ROLES[@]}

# --- helpers -----------------------------------------------------------------
role_field() {  # role_field <role> <field> [default]
  python3 - "$TEAM" "$1" "$2" "${3:-}" <<'PY'
import json,sys
team=json.load(open(sys.argv[1])); role=sys.argv[2]; field=sys.argv[3]; default=sys.argv[4]
print(team.get("roles",{}).get(role,{}).get(field, default) or default)
PY
}
role_flags() {  # role_flags <role> -> space-joined launch_flags ("" if none)
  python3 - "$TEAM" "$1" <<'PY'
import json,sys
team=json.load(open(sys.argv[1]))
print(" ".join(team.get("roles",{}).get(sys.argv[2],{}).get("launch_flags") or []))
PY
}
disp() { case "$1" in
  pm) echo "PM (John)";; analyst) echo "Analyst (Mary)";; architect) echo "Architect (Winston)";;
  ux) echo "UX (Sally)";; dev) echo "Dev (Amelia)";; reviewer) echo "Reviewer";;
  scrummaster) echo "ScrumMaster";; *) echo "$1";; esac; }
first_id()  { printf '%s\n' "$1" | grep -oiE '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' | head -n1; }
first_ref() { printf '%s\n' "$1" | grep -oE "$2:[0-9]+" | head -n1; }

# Every surface op carries --workspace so the handle resolves unambiguously.
c_send()  { cmux send     --workspace "$WS" --surface "$1" "$2"; }
c_key()   { cmux send-key --workspace "$WS" --surface "$1" "$2"; }

# settle <surface> [timeout] [engine]: poll until the TUI is idle at its prompt.
# Blind sleeps break on first-run dialogs — a fresh project ALWAYS shows
# "Do you trust the files in this folder?" and anything typed before answering
# lands inside the dialog. We answer trust ourselves (we deliberately launched
# in this cwd); any OTHER prompt is left for the orchestrator (§5).
settle() {
  local surf="$1" t="${2:-90}" engine="${3:-}" end=$(( $(date +%s) + ${2:-90} )) screen stable=0
  while [ "$(date +%s)" -lt "$end" ]; do
    screen="$(cmux read-screen --workspace "$WS" --surface "$surf" --lines 14 2>/dev/null || true)"
    case "$screen" in
      # claude: numbered ("1. Yes…"); agy/grok/codex: interactive selection.
      # — send '1' then Enter to cover both (the extra key is a no-op for each).
      *"Do you trust"*|*"trust the contents"*|*"Trust this folder"*|*"Trust this project"*)
        c_send "$surf" "1"; c_key "$surf" Enter; sleep 2; stable=0; continue ;;
      # grok keeps the composer box visible while generating; "Waiting for
      # response" / "Esc:cancel" are the live busy chrome (not the ╰╯ box).
      *"esc to interrupt"*|*"Waiting for response"*|*"Esc:cancel"* \
      |*"Thinking"*|*"Working"*|*"Running"*|*"Generating"*) stable=0 ;;
      *"? for shortcuts"*|*"waiting for input"*|*"Type a message"*|*"╰"*"╯"*)
        stable=$((stable+1)); [ "$stable" -ge 2 ] && return 0 ;;
      *"›"*)
        if [ "$engine" = "codex" ]; then
          stable=$((stable+1)); [ "$stable" -ge 2 ] && return 0
        else
          stable=0
        fi ;;
      *) stable=0 ;;
    esac
    sleep 2
  done
  echo "WARN: surface $surf did not settle within ${t}s" >&2
  return 2
}

split_from() {  # split_from <dir> <from-surface-ref> -> echoes new surface ref
  local dir="$1" from="$2" out sref
  out="$(cmux new-split "$dir" --workspace "$WS" --surface "$from" --focus false --id-format both 2>&1)" \
    || { echo "ERROR: new-split $dir from $from failed: $out" >&2; return 1; }
  sref="$(first_ref "$out" surface)"; [ -n "$sref" ] || sref="$(first_id "$out")"
  [ -n "$sref" ] || { echo "ERROR: no surface id from split: $out" >&2; return 1; }
  printf '%s' "$sref"
}

launch_in() {  # launch_in <surface-ref> <role>
  local surf="$1" role="$2" engine model effort persona flags mflags scr
  engine="$(role_field "$role" engine claude)"
  model="$(role_field "$role" model "")"
  effort="$(role_field "$role" effort "")"
  persona="$(role_field "$role" persona_skill "")"
  flags="$(role_flags "$role")"   # e.g. agy reviewer: --sandbox --dangerously-skip-permissions
  # Model + effort are launch configuration. Codex uses
  # `-c model_reasoning_effort=...`; the existing engines use --effort.
  mflags="$(bash "$SELF_DIR/model_flags.sh" "$engine" "$model" "$effort")"
  c_send "$surf" "cd \"$CWD\""; c_key "$surf" Enter; sleep 1
  # grok's default permission highlight is "Always allow on all sessions" —
  # pin allow-once so an orchestrator Enter never grants persist (SKILL §5).
  case "$engine" in
    grok)
      c_send "$surf" "GROK_DEFAULT_SELECTED_PERMISSION=allow_once grok${mflags:+ $mflags}${flags:+ $flags}" ;;
    codex)
      # Inline mode preserves scrollback, which read_reply.sh needs for sentinels.
      c_send "$surf" "codex --no-alt-screen${mflags:+ $mflags}${flags:+ $flags}" ;;
    claude|agy)
      c_send "$surf" "$engine${mflags:+ $mflags}${flags:+ $flags}" ;;
    *) echo "ERROR: unknown engine '$engine' (claude|agy|grok|codex)" >&2; return 1 ;;
  esac
  c_key "$surf" Enter
  settle "$surf" 90 "$engine" || true     # TUI boot + first-run trust dialog
  # A bad model ID does NOT fail the launch — the TUI boots and complains on
  # screen. Surface that instead of silently running the role on the wrong model.
  if [ -n "$model" ]; then
    scr="$(cmux read-screen --workspace "$WS" --surface "$surf" --lines 30 2>/dev/null || true)"
    case "$scr" in
      *"issue with the selected model"*|*"may not exist"*|*"unknown flag"*|*"Unknown model"*|*"invalid model"*|*"unsupported reasoning effort"*)
        echo "WARN: $engine rejected model '$model' for role '$role' — check .bmad/team.json" >&2 ;;
    esac
  fi
  # LEGACY fallback: an old agy config that carries ONLY picker_index (no model).
  # agy now has a real --model, so this path exists purely for back-compat.
  # Navigate by index from the TOP (Up clamps, then Down to target) so it's
  # deterministic regardless of the current selection.
  if [ -z "$model" ] && [ "$engine" = "agy" ] && [ -n "$(role_field "$role" picker_index "")" ]; then
    local pidx k; pidx="$(role_field "$role" picker_index 1)"
    c_send "$surf" "/model"; c_key "$surf" Enter; sleep 1
    for ((k=0; k<12; k++)); do c_key "$surf" Up; done            # clamp to top item
    for ((k=1; k<pidx; k++)); do c_key "$surf" Down; done        # step to target
    c_key "$surf" Enter; sleep 1
  fi
  if [ -n "$persona" ]; then
    # Codex explicit skill invocation uses `$skill-name`; the other CLIs accept
    # the existing bare BMAD skill name.
    if [ "$engine" = "codex" ]; then
      case "$persona" in \$*) ;; *) persona="\$$persona" ;; esac
    fi
    c_send "$surf" "$persona"; c_key "$surf" Enter
    settle "$surf" 120 "$engine" || true  # persona load is a real turn; may hit a §5 prompt (left to orchestrator)
  fi
  cmux rename-tab --workspace "$WS" --surface "$surf" "$(disp "$role")" 2>/dev/null || true
  cmux set-status role "$role" --workspace "$WS" --surface "$surf" 2>/dev/null || true
  echo "ROLE=$role SURFACE=$surf ENGINE=$engine MODEL=${model:-default} EFFORT=${effort:-default}"
}

# --- determine the seed surface to anchor the grid ---------------------------
SEED="$ORCH_SURF"
if [ -z "$SEED" ]; then
  SEED="$(cmux list-pane-surfaces --workspace "$WS" --id-format both 2>/dev/null \
          | grep -oE 'surface:[0-9]+' | head -n1 || true)"
fi
[ -n "$SEED" ] || { echo "ERROR: no seed surface (CMUX_SURFACE_ID unset and workspace empty)" >&2; exit 1; }
echo "WORKSPACE=$WS SEED=$SEED MODE=$MODE ORIENTATION=$ORIENTATION ROLES=${ROLES[*]}"

# --- build the grid of plain-terminal panes ----------------------------------
# The first agent splits from the orchestrator: RIGHT for horizontal screens,
# DOWN for vertical screens. Later top-row columns split RIGHT from the previous
# agent, so only ONE split ever shrinks the orchestrator pane.
declare -a SURF BOTTOM
ncols0=$(( N < COLS ? N : COLS ))
s="$(split_from "$FIRST_DIR" "$SEED")" || exit 1
SURF[0]="$s"; BOTTOM[0]="$s"; prev="$s"
for ((c=1; c<ncols0; c++)); do
  s="$(split_from right "$prev")" || exit 1
  SURF[c]="$s"; BOTTOM[c]="$s"; prev="$s"
done
# Remaining rows: split DOWN from each column's current bottom pane (row-major).
idx=$ncols0
rows=$(( (N + COLS - 1) / COLS ))
for ((r=1; r<rows; r++)); do
  for ((c=0; c<COLS && idx<N; c++)); do
    s="$(split_from down "${BOTTOM[c]}")" || exit 1
    BOTTOM[c]="$s"; SURF[idx]="$s"; idx=$((idx+1))
  done
done

# --- launch each role's engine into its pane ---------------------------------
for ((i=0; i<N; i++)); do
  launch_in "${SURF[i]}" "${ROLES[i]}"
done

echo "LAYOUT_DONE mode=$MODE orientation=$ORIENTATION workspace=$WS roles=${ROLES[*]} grid=${COLS}cols"
echo "NOTE: store WORKSPACE=$WS and each ROLE=/SURFACE= in .bmad/run-state.json."
echo "NOTE: ALWAYS address these surfaces with --workspace $WS --surface <ref>."
