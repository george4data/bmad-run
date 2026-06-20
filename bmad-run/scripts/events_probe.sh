#!/usr/bin/env bash
# events_probe.sh [timeout_seconds]
#
# DEV / DIAGNOSTIC TOOL — NOT part of the runtime and NOT shipped by install.sh.
# Used to inspect cmux agent-hook events while developing await_idle.sh. Safe to
# run by hand; the orchestrator never calls it.
#
# Verification probe for event-driven turn detection. Listens for the next
# agent.hook.Stop / agent.hook.PermissionRequest event and prints its routing
# fields (surface_id, workspace_id, session_id, cwd, tool_name) so we can
# decide which field await_idle should match on per role.
#
# Run this in one cmux pane, then send any prompt to a `claude` pane and wait
# for the turn to finish. Heartbeats print every ~15s while listening.
set -uo pipefail

TIMEOUT="${1:-120}"
DEADLINE=$(( $(date +%s) + TIMEOUT ))
CURSOR="$(mktemp /tmp/bmad-probe-cursor.XXXXXX)"
trap 'rm -f "$CURSOR"' EXIT

echo "Listening for agent.hook.Stop / agent.hook.PermissionRequest (timeout ${TIMEOUT}s)..."
echo "Now send a prompt to a claude pane."

cmux events --cursor-file "$CURSOR" --category agent \
    --name agent.hook.Stop --name agent.hook.PermissionRequest --no-ack 2>/dev/null |
while IFS= read -r line; do
  case "$line" in
    *'"type":"heartbeat"'*)
      if [ "$(date +%s)" -ge "$DEADLINE" ]; then
        echo "TIMEOUT: no agent events in ${TIMEOUT}s" >&2
        exit 2
      fi
      echo "(heartbeat - still listening)"
      ;;
    *'"type":"event"'*)
      printf '%s' "$line" | python3 -c '
import json, sys
e = json.load(sys.stdin)
p = e.get("payload") or {}
print("=== event received ===")
print("name        :", e.get("name"))
print("surface_id  :", e.get("surface_id"))
print("workspace_id:", e.get("workspace_id"))
print("session_id  :", p.get("session_id"))
print("cwd         :", p.get("cwd"))
print("tool_name   :", p.get("tool_name"))
'
      exit 0
      ;;
  esac
done
