#!/usr/bin/env bash
# resolve_autonomy.sh [auto|supervised] [project_dir]
#
# Resolve the autonomy mode for this /bmad-run and persist it where BOTH the
# orchestrator and the Layer-B hook (approve_cmux_loops.py) can read it.
#
#   - An explicit first arg ("auto" or "supervised") wins — this is how
#     `/bmad-run auto` sets the mode. With no arg, falls back to
#     team.json#/autonomy/mode, else "supervised".
#   - Writes the resolved mode to:
#       .bmad/autonomy            (one-word file; the hook's cheap fallback read)
#       .bmad/run-state.json      (autonomy.mode + budget copy, if the file exists;
#                                  the orchestrator owns the rest of that object)
#   - Prints a summary block the orchestrator parses:
#       AUTONOMY_MODE=auto
#       GATE_POLICY=orchestrator_approves
#       STOP_TRIGGERS=cloud_infra,db_migration_remote,publish_push,secrets_spend,destructive_fs_outside_tree
#       MAX_AUTONOMOUS_MINUTES=120
#       MAX_TOTAL_REVIEW_CYCLES=20
#       HEARTBEAT_EVERY_MINUTES=10
#
# Idempotent. Safe to call at the top of every /bmad-run (including resume —
# resume passes no arg, so the persisted/team mode is honored).
set -euo pipefail

ARG_MODE="${1:-}"
PROJECT="${2:-$PWD}"
TEAM="$PROJECT/.bmad/team.json"
STATE="$PROJECT/.bmad/run-state.json"
FLAG="$PROJECT/.bmad/autonomy"

mkdir -p "$PROJECT/.bmad"

# Validate an explicit mode arg.
case "$ARG_MODE" in
  auto|supervised|"") : ;;
  *) echo "ERROR: mode must be 'auto' or 'supervised' (got '$ARG_MODE')" >&2; exit 2 ;;
esac

python3 - "$ARG_MODE" "$TEAM" "$STATE" "$FLAG" <<'PY'
import json, os, sys

arg_mode, team_path, state_path, flag_path = sys.argv[1:5]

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

# Patch run-state.json's autonomy.mode if the file already exists; never create
# a partial run-state here (the orchestrator owns its full shape).
if state:
    a = state.setdefault("autonomy", {})
    a["mode"] = mode
    a.setdefault("gate_policy", gate_policy)
    a.setdefault("minutes_budget", max_min)
    a.setdefault("review_cycles_total", a.get("review_cycles_total", 0))
    with open(state_path, "w") as f:
        json.dump(state, f, indent=2)
        f.write("\n")

print(f"AUTONOMY_MODE={mode}")
print(f"GATE_POLICY={gate_policy}")
print("STOP_TRIGGERS=" + ",".join(stop_triggers))
print(f"MAX_AUTONOMOUS_MINUTES={max_min}")
print(f"MAX_TOTAL_REVIEW_CYCLES={max_cycles}")
print(f"HEARTBEAT_EVERY_MINUTES={heartbeat}")
PY
