#!/usr/bin/env bash
# resolve_autonomy.sh [auto|supervised] [horizontal|vertical]
#                       [--layout horizontal|vertical] [project_dir]
#
# Resolve invocation options for this /bmad-run and persist them. Arguments may
# appear in any order, so `auto vertical` and `vertical auto` are equivalent.
#
#   - An explicit mode arg ("auto" or "supervised") wins — this is how
#     `/bmad-run auto` sets the mode. With no mode arg, falls back to
#     team.json#/autonomy/mode, else "supervised".
#   - Writes the resolved mode to:
#       .bmad/autonomy            (one-word file; the hook's cheap fallback read)
#       .bmad/run-state.json      (autonomy.mode + budget copy, if the file exists;
#                                  the orchestrator owns the rest of that object)
#   - Writes the resolved layout orientation to:
#       .bmad/layout               (one-word fallback before run-state exists)
#       .bmad/run-state.json      (layout.orientation, if the file exists)
#   - Prints a summary block the orchestrator parses:
#       AUTONOMY_MODE=auto
#       LAYOUT_ORIENTATION=vertical
#       GATE_POLICY=orchestrator_approves
#       STOP_TRIGGERS=cloud_infra,db_migration_remote,publish_push,secrets_spend,destructive_fs_outside_tree
#       MAX_AUTONOMOUS_MINUTES=120
#       MAX_TOTAL_REVIEW_CYCLES=20
#       HEARTBEAT_EVERY_MINUTES=10
#
# Idempotent. Safe to call at the top of every /bmad-run (including resume —
# resume passes no arg, so persisted settings are honored).
set -euo pipefail

ARG_MODE=""
ARG_LAYOUT=""
PROJECT="$PWD"
PROJECT_SET=0

while [ $# -gt 0 ]; do
  case "$1" in
    "") : ;;  # preserve historical calls that pass an empty mode placeholder
    auto|supervised)
      [ -z "$ARG_MODE" ] || { echo "ERROR: autonomy mode specified more than once" >&2; exit 2; }
      ARG_MODE="$1" ;;
    horizontal|vertical)
      [ -z "$ARG_LAYOUT" ] || { echo "ERROR: layout orientation specified more than once" >&2; exit 2; }
      ARG_LAYOUT="$1" ;;
    --layout)
      [ $# -ge 2 ] || { echo "ERROR: --layout requires horizontal or vertical" >&2; exit 2; }
      [ -z "$ARG_LAYOUT" ] || { echo "ERROR: layout orientation specified more than once" >&2; exit 2; }
      ARG_LAYOUT="$2"; shift ;;
    --layout=*)
      [ -z "$ARG_LAYOUT" ] || { echo "ERROR: layout orientation specified more than once" >&2; exit 2; }
      ARG_LAYOUT="${1#--layout=}" ;;
    --project)
      [ $# -ge 2 ] || { echo "ERROR: --project requires a directory" >&2; exit 2; }
      [ "$PROJECT_SET" -eq 0 ] || { echo "ERROR: project directory specified more than once" >&2; exit 2; }
      PROJECT="$2"; PROJECT_SET=1; shift ;;
    --project=*)
      [ "$PROJECT_SET" -eq 0 ] || { echo "ERROR: project directory specified more than once" >&2; exit 2; }
      PROJECT="${1#--project=}"; PROJECT_SET=1 ;;
    --*) echo "ERROR: unknown option '$1'" >&2; exit 2 ;;
    *)
      # Backward compatibility: the historical second positional argument was
      # the project directory (`resolve_autonomy.sh auto /path/to/project`).
      [ "$PROJECT_SET" -eq 0 ] || { echo "ERROR: unexpected argument '$1'" >&2; exit 2; }
      PROJECT="$1"; PROJECT_SET=1 ;;
  esac
  shift
done

case "$ARG_LAYOUT" in
  horizontal|vertical|"") : ;;
  *) echo "ERROR: layout must be 'horizontal' or 'vertical' (got '$ARG_LAYOUT')" >&2; exit 2 ;;
esac

TEAM="$PROJECT/.bmad/team.json"
STATE="$PROJECT/.bmad/run-state.json"
FLAG="$PROJECT/.bmad/autonomy"
LAYOUT_FLAG="$PROJECT/.bmad/layout"

mkdir -p "$PROJECT/.bmad"

# Validate an explicit mode arg.
case "$ARG_MODE" in
  auto|supervised|"") : ;;
  *) echo "ERROR: mode must be 'auto' or 'supervised' (got '$ARG_MODE')" >&2; exit 2 ;;
esac

python3 - "$ARG_MODE" "$ARG_LAYOUT" "$TEAM" "$STATE" "$FLAG" "$LAYOUT_FLAG" <<'PY'
import json, os, sys

arg_mode, arg_layout, team_path, state_path, flag_path, layout_flag_path = sys.argv[1:7]

def load(p):
    try:
        with open(p) as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except Exception:
        return {}

team = load(team_path)
ta = team.get("autonomy") or {}

# Resolve mode: explicit arg > persisted run-state > team.json > supervised.
state = load(state_path)
state_mode = (state.get("autonomy") or {}).get("mode")
mode = arg_mode or state_mode or ta.get("mode") or "supervised"

state_layout = (state.get("layout") or {}).get("orientation")
if state_layout not in ("horizontal", "vertical"):
    state_layout = ""
try:
    with open(layout_flag_path) as f:
        saved_layout = f.read().strip()
except Exception:
    saved_layout = ""
if saved_layout not in ("horizontal", "vertical"):
    saved_layout = ""
orientation = arg_layout or state_layout or saved_layout or "horizontal"

# Effective config (team.json defaults baked in).
gate_policy   = ta.get("gate_policy", "orchestrator_approves")
stop_triggers = ta.get("stop_triggers", ["cloud_infra", "db_migration_remote",
                "publish_push", "secrets_spend", "destructive_fs_outside_tree"])
max_min       = ta.get("max_autonomous_minutes", 120)
max_cycles    = ta.get("max_total_review_cycles", 20)
heartbeat     = ta.get("heartbeat_every_minutes", 10)

# Persist the one-word flag for the hook's cheap read.
with open(flag_path, "w") as f:
    f.write(mode + "\n")
with open(layout_flag_path, "w") as f:
    f.write(orientation + "\n")

# Patch run-state.json's autonomy.mode if the file already exists; never create
# a partial run-state here (the orchestrator owns its full shape).
if state:
    a = state.setdefault("autonomy", {})
    a["mode"] = mode
    a.setdefault("gate_policy", gate_policy)
    a.setdefault("minutes_budget", max_min)
    a.setdefault("review_cycles_total", a.get("review_cycles_total", 0))
    state.setdefault("layout", {})["orientation"] = orientation
    with open(state_path, "w") as f:
        json.dump(state, f, indent=2)
        f.write("\n")

print(f"AUTONOMY_MODE={mode}")
print(f"LAYOUT_ORIENTATION={orientation}")
print(f"GATE_POLICY={gate_policy}")
print("STOP_TRIGGERS=" + ",".join(stop_triggers))
print(f"MAX_AUTONOMOUS_MINUTES={max_min}")
print(f"MAX_TOTAL_REVIEW_CYCLES={max_cycles}")
print(f"HEARTBEAT_EVERY_MINUTES={heartbeat}")
PY
