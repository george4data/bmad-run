#!/usr/bin/env bash
# Provider regression suite. Runs without live cmux or provider sessions.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TEST_TMP="$(mktemp -d "${TMPDIR:-/tmp}/bmad-run-test.XXXXXX")"
trap 'rm -rf "$TEST_TMP"' EXIT
PASS=0

pass() { PASS=$((PASS + 1)); printf 'ok %s\n' "$1"; }
fail() { printf 'not ok %s: %s\n' "$1" "$2" >&2; exit 1; }
assert_eq() {
  local name="$1" expected="$2" actual="$3"
  [ "$actual" = "$expected" ] || fail "$name" "expected <$expected>, got <$actual>"
  pass "$name"
}
assert_contains() {
  local name="$1" haystack="$2" needle="$3"
  case "$haystack" in *"$needle"*) pass "$name" ;; *) fail "$name" "missing <$needle>" ;; esac
}

# Existing flag output is a compatibility contract.
assert_eq "claude model flags" \
  "--model 'claude-opus-5[1m]' --effort xhigh" \
  "$(bash "$ROOT/bmad-run/scripts/model_flags.sh" claude 'claude-opus-5[1m]' xhigh)"
assert_eq "grok effort clamp" \
  "--model 'grok-4.6' --effort xhigh" \
  "$(bash "$ROOT/bmad-run/scripts/model_flags.sh" grok grok-4.6 max 2>/dev/null)"
assert_eq "agy effort resolution" \
  "--model 'gemini-3.6-flash-high' --effort high" \
  "$(bash "$ROOT/bmad-run/scripts/model_flags.sh" agy gemini-3.6-flash xhigh 2>/dev/null)"
assert_eq "codex reasoning config" \
  "--model 'gpt-5.6-sol' -c 'model_reasoning_effort=\"high\"'" \
  "$(bash "$ROOT/bmad-run/scripts/model_flags.sh" codex gpt-5.6-sol high)"

# Invocation options are order-independent, persisted, and default to the
# historical horizontal layout.
INVOCATION_PROJECT="$TEST_TMP/invocation"
mkdir -p "$INVOCATION_PROJECT/.bmad"
printf '%s\n' '{"autonomy":{"mode":"supervised"}}' > "$INVOCATION_PROJECT/.bmad/team.json"
printf '%s\n' '{"project_type":"greenfield","workspace":"W","roles":{},"current_phase":"analysis.brainstorm"}' > "$INVOCATION_PROJECT/.bmad/run-state.json"
INVOCATION_OUT="$(bash "$ROOT/bmad-run/scripts/resolve_autonomy.sh" vertical auto --project "$INVOCATION_PROJECT")"
assert_contains "orientation keyword order" "$INVOCATION_OUT" "AUTONOMY_MODE=auto"
assert_contains "vertical orientation resolved" "$INVOCATION_OUT" "LAYOUT_ORIENTATION=vertical"
python3 - "$INVOCATION_PROJECT/.bmad/run-state.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
assert d["autonomy"]["mode"] == "auto"
assert d["layout"]["orientation"] == "vertical"
PY
pass "orientation persisted in run state"
INVOCATION_OUT="$(bash "$ROOT/bmad-run/scripts/resolve_autonomy.sh" supervised --layout horizontal --project "$INVOCATION_PROJECT")"
assert_contains "layout flag form" "$INVOCATION_OUT" "LAYOUT_ORIENTATION=horizontal"

DEFAULT_PROJECT="$TEST_TMP/invocation-default"
mkdir -p "$DEFAULT_PROJECT"
DEFAULT_OUT="$(bash "$ROOT/bmad-run/scripts/resolve_autonomy.sh" --project "$DEFAULT_PROJECT")"
assert_contains "horizontal orientation default" "$DEFAULT_OUT" "LAYOUT_ORIENTATION=horizontal"
set +e
bash "$ROOT/bmad-run/scripts/resolve_autonomy.sh" --layout diagonal --project "$DEFAULT_PROJECT" >/dev/null 2>&1
BAD_LAYOUT_RC=$?
set -e
assert_eq "invalid orientation rejected" "2" "$BAD_LAYOUT_RC"

LEGACY_PROJECT="$TEST_TMP/invocation-legacy"
LEGACY_OUT="$(bash "$ROOT/bmad-run/scripts/resolve_autonomy.sh" auto "$LEGACY_PROJECT")"
assert_contains "legacy autonomy invocation" "$LEGACY_OUT" "AUTONOMY_MODE=auto"
LEGACY_OUT="$(bash "$ROOT/bmad-run/scripts/resolve_autonomy.sh" "" "$LEGACY_PROJECT")"
assert_contains "empty legacy mode placeholder" "$LEGACY_OUT" "LAYOUT_ORIENTATION=horizontal"

# Schemas remain valid and every runtime engine enum includes all providers.
python3 - "$ROOT" <<'PY'
import json, os, sys
root = sys.argv[1]
for name in ("team.schema.json", "run-state.schema.json", "pause-triggers.json"):
    with open(os.path.join(root, "bmad-run", "references", name)) as f:
        json.load(f)
team = json.load(open(os.path.join(root, "bmad-run", "references", "team.schema.json")))
state = json.load(open(os.path.join(root, "bmad-run", "references", "run-state.schema.json")))
want = {"claude", "agy", "grok", "codex"}
assert set(team["properties"]["orchestrator"]["properties"]["engine"]["enum"]) == want
assert set(team["$defs"]["role"]["properties"]["engine"]["enum"]) == want
assert set(state["properties"]["roles"]["additionalProperties"]["properties"]["engine"]["enum"]) == want
assert set(state["properties"]["layout"]["properties"]["orientation"]["enum"]) == {"horizontal", "vertical"}
PY
pass "schemas and provider enums"

# Legacy Claude/Grok PreToolUse output remains unchanged; Codex gets its native
# PermissionRequest envelope and a hard deny at PreToolUse.
LEGACY_SAFE="$(printf '%s' '{"tool_name":"Bash","tool_input":{"command":"cmux send --surface S x"}}' | python3 "$ROOT/bmad-run/scripts/approve_cmux_loops.py")"
assert_contains "legacy guard event" "$LEGACY_SAFE" '"hookEventName": "PreToolUse"'
assert_contains "legacy guard allow" "$LEGACY_SAFE" '"permissionDecision": "allow"'
LEGACY_RISKY="$(printf '%s' '{"tool_name":"Bash","tool_input":{"command":"terraform apply"}}' | python3 "$ROOT/bmad-run/scripts/approve_cmux_loops.py")"
assert_eq "legacy risky falls through" "" "$LEGACY_RISKY"
LEGACY_REVIEWER="$(printf '%s' '{"tool_name":"Bash","tool_input":{"command":"bash /skill/scripts/spawn_role.sh reviewer grok /project grok-4.6 x --sandbox --dangerously-skip-permissions"}}' | python3 "$ROOT/bmad-run/scripts/approve_cmux_loops.py")"
assert_contains "legacy trusted reviewer launch" "$LEGACY_REVIEWER" '"permissionDecision": "allow"'
CODEX_SAFE="$(printf '%s' '{"hook_event_name":"PermissionRequest","tool_name":"Bash","tool_input":{"command":"cmux send --surface S x"}}' | BMAD_HOOK_PROVIDER=codex python3 "$ROOT/bmad-run/scripts/approve_cmux_loops.py")"
assert_contains "codex permission event" "$CODEX_SAFE" '"hookEventName": "PermissionRequest"'
assert_contains "codex permission allow" "$CODEX_SAFE" '"behavior": "allow"'
CODEX_PREFLIGHT="$(printf '%s' '{"hook_event_name":"PermissionRequest","tool_name":"Bash","tool_input":{"command":"bash /skill/scripts/preflight.sh"}}' | BMAD_HOOK_PROVIDER=codex python3 "$ROOT/bmad-run/scripts/approve_cmux_loops.py")"
assert_contains "codex helper allow" "$CODEX_PREFLIGHT" '"behavior": "allow"'
CODEX_PRE_SAFE="$(printf '%s' '{"hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"cmux send --surface S x"}}' | BMAD_HOOK_PROVIDER=codex python3 "$ROOT/bmad-run/scripts/approve_cmux_loops.py")"
assert_eq "codex safe PreToolUse is advisory" "" "$CODEX_PRE_SAFE"
CODEX_DENY="$(printf '%s' '{"hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"rm -rf build"}}' | BMAD_HOOK_PROVIDER=codex python3 "$ROOT/bmad-run/scripts/approve_cmux_loops.py")"
assert_contains "codex hard deny" "$CODEX_DENY" '"permissionDecision": "deny"'
CODEX_INJECT="$(printf '%s' '{"hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"cmux send \"$(rm -rf /)\""}}' | BMAD_HOOK_PROVIDER=codex python3 "$ROOT/bmad-run/scripts/approve_cmux_loops.py")"
assert_contains "codex substitution deny" "$CODEX_INJECT" '"permissionDecision": "deny"'

# Installer paths and hook setup for all providers.
for target in claude grok agy codex; do
  project="$TEST_TMP/install-$target"
  mkdir -p "$project"
  if [ "$target" = "codex" ]; then
    mkdir -p "$project/.codex"
    printf '%s\n' '{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"true"}]}],"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"BMAD_HOOK_PROVIDER=codex python3 /stale/approve_cmux_loops.py"}]}]}}' > "$project/.codex/hooks.json"
  fi
  (cd "$project" && bash "$ROOT/bmad-run/install.sh" --target "$target" >/dev/null)
done
[ -f "$TEST_TMP/install-claude/.claude/skills/bmad-run/SKILL.md" ] || fail "claude install" "skill missing"
pass "claude install"
[ -f "$TEST_TMP/install-grok/.grok/skills/bmad-run/SKILL.md" ] || fail "grok install" "skill missing"
pass "grok install"
[ -f "$TEST_TMP/install-agy/.agy/skills/bmad-run/SKILL.md" ] || fail "agy install" "skill missing"
pass "agy install"
[ -f "$TEST_TMP/install-claude/.claude/settings.local.json" ] || fail "claude hooks" "settings missing"
python3 - "$TEST_TMP/install-claude/.claude/settings.local.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
assert "Bash(cmux:*)" in d["permissions"]["allow"]
assert any("approve_cmux_loops.py" in h.get("command", "")
           for g in d["hooks"]["PreToolUse"] for h in g.get("hooks", []))
PY
pass "claude hooks preserved"
[ -f "$TEST_TMP/install-grok/.grok/hooks/bmad-run-pretooluse.json" ] || fail "grok hooks" "native hook missing"
python3 - "$TEST_TMP/install-grok/.grok/hooks/bmad-run-pretooluse.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
groups = d["hooks"]["PreToolUse"]
assert any(g.get("matcher") == "Bash|run_terminal_command" for g in groups)
PY
pass "grok hooks preserved"
[ -f "$TEST_TMP/install-codex/.agents/skills/bmad-run/SKILL.md" ] || fail "codex install" "skill missing"
pass "codex install"
[ ! -f "$TEST_TMP/install-codex/.agents/skills/bmad-run/scripts/events_probe.sh" ] || fail "dev-only exclusion" "events_probe shipped"
pass "dev-only exclusion"
python3 - "$TEST_TMP/install-codex/.codex/hooks.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))["hooks"]
assert "PreToolUse" in d and "PermissionRequest" in d
assert "Stop" in d
for event in ("PreToolUse", "PermissionRequest"):
    commands = [h.get("command", "") for g in d[event] for h in g.get("hooks", [])
                if "BMAD_HOOK_PROVIDER=codex" in h.get("command", "")]
    assert len(commands) == 1
    assert ".agents/skills/bmad-run/scripts/approve_cmux_loops.py" in commands[0]
PY
pass "codex project hooks"
mkdir -p "$TEST_TMP/install-codex/.claude/skills/bmad-agent-pm" \
         "$TEST_TMP/install-codex/.claude/skills/bmad-agent-dev" \
         "$TEST_TMP/install-codex/.agents/skills/bmad-agent-dev"
printf '%s\n' '---' 'name: bmad-agent-pm' '---' > "$TEST_TMP/install-codex/.claude/skills/bmad-agent-pm/SKILL.md"
printf '%s\n' '---' 'name: bmad-agent-dev' '---' > "$TEST_TMP/install-codex/.claude/skills/bmad-agent-dev/SKILL.md"
printf '%s\n' '---' 'name: native-codex-dev' '---' > "$TEST_TMP/install-codex/.agents/skills/bmad-agent-dev/SKILL.md"
(cd "$TEST_TMP/install-codex" && bash ".agents/skills/bmad-run/scripts/sync_codex_skills.sh" "$PWD" >/dev/null)
[ -L "$TEST_TMP/install-codex/.agents/skills/bmad-agent-pm" ] || fail "codex skill bridge" "persona link missing"
[ ! -L "$TEST_TMP/install-codex/.agents/skills/bmad-agent-dev" ] || fail "codex native skill precedence" "native skill replaced"
pass "codex BMAD skill bridge"
(cd "$TEST_TMP/install-codex" && bash ".agents/skills/bmad-run/scripts/setup_project_hooks.sh" "$PWD" >/dev/null)
python3 - "$TEST_TMP/install-codex/.codex/hooks.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))["hooks"]
for event in ("PreToolUse", "PermissionRequest"):
    matches = [h for g in d[event] for h in g.get("hooks", [])
               if "approve_cmux_loops.py" in h.get("command", "")]
    assert len(matches) == 1
PY
pass "codex hooks idempotent"

# Fake provider binaries let us prove the old auto profile remains
# Claude-authored/Grok-reviewed while explicit Codex scaffolding is valid JSON.
FAKEBIN="$TEST_TMP/fakebin"
mkdir -p "$FAKEBIN"
for tool in claude grok agy codex; do
  printf '#!/usr/bin/env sh\nexit 0\n' > "$FAKEBIN/$tool"
  chmod +x "$FAKEBIN/$tool"
done
printf '%s\n' \
  '#!/usr/bin/env sh' \
  'if [ "$1 $2 $3" = "debug models --bundled" ]; then' \
  '  printf '\''%s\n'\'' '\''{"models":[{"slug":"gpt-5.6-sol","supported_reasoning_levels":[{"effort":"high"},{"effort":"xhigh"}]},{"slug":"gpt-5.6-terra","supported_reasoning_levels":[{"effort":"medium"},{"effort":"high"}]},{"slug":"gpt-5.6-luna","supported_reasoning_levels":[{"effort":"low"}]}]}'\''' \
  'fi' > "$FAKEBIN/codex"
chmod +x "$FAKEBIN/codex"
AUTO_TEAM="$TEST_TMP/team-auto"
mkdir -p "$AUTO_TEAM"
(cd "$AUTO_TEAM" && PATH="$FAKEBIN:/usr/bin:/bin" bash "$ROOT/bmad-run/scripts/init_team.sh" --max >/dev/null)
python3 - "$AUTO_TEAM/.bmad/team.json" <<'PY'
import json, sys
t = json.load(open(sys.argv[1]))
assert t["orchestrator"]["engine"] == "claude"
assert t["roles"]["dev"]["engine"] == "claude"
assert t["roles"]["reviewer"]["engine"] == "grok"
assert t["roles"]["ux"]["engine"] == "grok"
PY
pass "legacy auto team preference"

GROK_TEAM="$TEST_TMP/team-grok"
mkdir -p "$GROK_TEAM"
(cd "$GROK_TEAM" && PATH="$FAKEBIN:/usr/bin:/bin" bash "$ROOT/bmad-run/scripts/init_team.sh" --engine grok >/dev/null)
python3 - "$GROK_TEAM/.bmad/team.json" <<'PY'
import json, sys
t = json.load(open(sys.argv[1]))
assert t["orchestrator"] == {"engine": "grok", "model": "grok-4.5", "effort": "low", "switch_model_in_session": True}
assert t["roles"]["dev"]["engine"] == "grok"
PY
pass "grok team JSON"

CODEX_TEAM="$TEST_TMP/team-codex"
mkdir -p "$CODEX_TEAM"
(cd "$CODEX_TEAM" && PATH="$FAKEBIN:/usr/bin:/bin" bash "$ROOT/bmad-run/scripts/init_team.sh" --engine codex --max >/dev/null)
python3 - "$CODEX_TEAM/.bmad/team.json" <<'PY'
import json, sys
t = json.load(open(sys.argv[1]))
assert t["orchestrator"]["engine"] == "codex"
assert t["orchestrator"]["model"] == "gpt-5.6-luna"
assert t["orchestrator"]["effort"] == "low"
assert all(t["roles"][r]["engine"] == "codex" for r in ("analyst", "pm", "architect", "ux", "scrummaster", "dev"))
assert t["roles"]["dev"]["launch_flags"] == ["--sandbox", "workspace-write", "--ask-for-approval", "on-request"]
PY
pass "codex team JSON"
MODEL_CHECK="$(PATH="$FAKEBIN:/usr/bin:/bin" bash "$ROOT/bmad-run/scripts/check_models.sh" "$CODEX_TEAM/.bmad/team.json")"
assert_contains "codex catalog validation" "$MODEL_CHECK" "team.json models + effort levels look valid"

CODEX_ONLY_BIN="$TEST_TMP/codex-only-bin"
mkdir -p "$CODEX_ONLY_BIN"
printf '#!/usr/bin/env sh\nexit 0\n' > "$CODEX_ONLY_BIN/codex"
chmod +x "$CODEX_ONLY_BIN/codex"
CODEX_ONLY_TEAM="$TEST_TMP/team-codex-only"
mkdir -p "$CODEX_ONLY_TEAM"
(cd "$CODEX_ONLY_TEAM" && PATH="$CODEX_ONLY_BIN:/usr/bin:/bin" bash "$ROOT/bmad-run/scripts/init_team.sh" --engine codex >/dev/null)
python3 - "$CODEX_ONLY_TEAM/.bmad/team.json" <<'PY'
import json, sys
t = json.load(open(sys.argv[1]))
r = t["roles"]["reviewer"]
assert r["engine"] == "codex"
assert r["launch_flags"] == ["--sandbox", "read-only", "--ask-for-approval", "never"]
assert "yolo" not in r
PY
pass "codex read-only reviewer"

# Mock cmux to verify the exact interactive launch strings without opening panes.
CMUX_LOG="$TEST_TMP/cmux.log"
printf '%s\n' \
  '#!/usr/bin/env sh' \
  'case "$1" in' \
  "  new-split) printf '%s\\n' 'surface:9 11111111-1111-1111-1111-111111111111' ;;" \
  "  read-screen) printf '%s\\n' \"\${CMUX_SCREEN:-? for shortcuts}\" ;;" \
  "  *) printf '%s\\n' \"\$*\" >> \"\$CMUX_TEST_LOG\" ;;" \
  'esac' > "$FAKEBIN/cmux"
printf '%s\n' '#!/usr/bin/env sh' 'exit 0' > "$FAKEBIN/sleep"
chmod +x "$FAKEBIN/cmux" "$FAKEBIN/sleep"
: > "$CMUX_LOG"
CMUX_WORKSPACE_ID=workspace:1 CMUX_TEST_LOG="$CMUX_LOG" PATH="$FAKEBIN:/usr/bin:/bin" \
  bash "$ROOT/bmad-run/scripts/spawn_role.sh" dev claude "$TEST_TMP" claude-opus-5 bmad-agent-dev "" high >/dev/null
CMUX_WORKSPACE_ID=workspace:1 CMUX_TEST_LOG="$CMUX_LOG" PATH="$FAKEBIN:/usr/bin:/bin" \
  bash "$ROOT/bmad-run/scripts/spawn_role.sh" reviewer grok "$TEST_TMP" grok-4.6 bmad-agent-dev "--sandbox read-only --always-approve" high >/dev/null
CMUX_WORKSPACE_ID=workspace:1 CMUX_TEST_LOG="$CMUX_LOG" PATH="$FAKEBIN:/usr/bin:/bin" \
  bash "$ROOT/bmad-run/scripts/spawn_role.sh" dev codex "$TEST_TMP" gpt-5.6-sol bmad-agent-dev "--sandbox workspace-write --ask-for-approval on-request" high >/dev/null
LOG_TEXT="$(<"$CMUX_LOG")"
assert_contains "claude interactive launch" "$LOG_TEXT" "claude --model 'claude-opus-5' --effort high"
assert_contains "grok interactive launch" "$LOG_TEXT" "GROK_DEFAULT_SELECTED_PERMISSION=allow_once grok --model 'grok-4.6' --effort high --sandbox read-only --always-approve"
assert_contains "codex interactive launch" "$LOG_TEXT" "codex --no-alt-screen --model 'gpt-5.6-sol' -c 'model_reasoning_effort=\"high\"' --sandbox workspace-write --ask-for-approval on-request"
assert_contains "codex persona prefix" "$LOG_TEXT" '$bmad-agent-dev'

# Mock a full layout build and verify both direction and parent surface. The
# horizontal sequence is the existing compatibility contract. Vertical first
# splits down from the orchestrator and then builds a two-column agent area.
LAYOUT_BIN="$TEST_TMP/layout-bin"
LAYOUT_PROJECT="$TEST_TMP/layout-project"
LAYOUT_LOG="$TEST_TMP/layout.log"
LAYOUT_COUNTER="$TEST_TMP/layout.counter"
mkdir -p "$LAYOUT_BIN" "$LAYOUT_PROJECT/.bmad"
printf '%s\n' \
  '#!/usr/bin/env sh' \
  'case "$1" in' \
  '  new-split)' \
  '    n=9; [ ! -f "$CMUX_COUNTER_FILE" ] || n=$(sed -n "1p" "$CMUX_COUNTER_FILE")' \
  '    n=$((n + 1)); printf "%s\\n" "$n" > "$CMUX_COUNTER_FILE"' \
  '    printf "%s\\n" "$*" >> "$CMUX_LAYOUT_LOG"' \
  '    printf "surface:%s\\n" "$n" ;;' \
  '  read-screen) printf "%s\\n" "? for shortcuts" ;;' \
  '  *) printf "%s\\n" "$*" >> "$CMUX_LAYOUT_LOG" ;;' \
  'esac' > "$LAYOUT_BIN/cmux"
printf '%s\n' '#!/usr/bin/env sh' 'exit 0' > "$LAYOUT_BIN/sleep"
chmod +x "$LAYOUT_BIN/cmux" "$LAYOUT_BIN/sleep"
printf '%s\n' '{"roles":{"pm":{"engine":"claude"},"analyst":{"engine":"claude"},"architect":{"engine":"claude"},"ux":{"engine":"claude"},"scrummaster":{"engine":"claude"},"dev":{"engine":"claude"},"reviewer":{"engine":"claude"}}}' > "$LAYOUT_PROJECT/.bmad/team.json"

: > "$LAYOUT_LOG"
printf '%s\n' '9' > "$LAYOUT_COUNTER"
(cd "$LAYOUT_PROJECT" && CMUX_WORKSPACE_ID=workspace:1 CMUX_SURFACE_ID=surface:1 \
  CMUX_LAYOUT_LOG="$LAYOUT_LOG" CMUX_COUNTER_FILE="$LAYOUT_COUNTER" \
  PATH="$LAYOUT_BIN:/usr/bin:/bin" \
  bash "$ROOT/bmad-run/scripts/layout.sh" grid "$PWD" >/dev/null)
python3 - "$LAYOUT_LOG" <<'PY'
import sys
rows = []
for line in open(sys.argv[1]):
    parts = line.split()
    if parts and parts[0] == "new-split":
        rows.append((parts[1], parts[parts.index("--surface") + 1]))
assert rows == [
    ("right", "surface:1"),
    ("right", "surface:10"),
    ("right", "surface:11"),
    ("down", "surface:10"),
    ("down", "surface:11"),
    ("down", "surface:12"),
], rows
PY
pass "horizontal layout topology unchanged"

: > "$LAYOUT_LOG"
printf '%s\n' '19' > "$LAYOUT_COUNTER"
(cd "$LAYOUT_PROJECT" && CMUX_WORKSPACE_ID=workspace:1 CMUX_SURFACE_ID=surface:1 \
  CMUX_LAYOUT_LOG="$LAYOUT_LOG" CMUX_COUNTER_FILE="$LAYOUT_COUNTER" \
  PATH="$LAYOUT_BIN:/usr/bin:/bin" \
  bash "$ROOT/bmad-run/scripts/layout.sh" grid "$PWD" vertical >/dev/null)
python3 - "$LAYOUT_LOG" <<'PY'
import sys
rows = []
for line in open(sys.argv[1]):
    parts = line.split()
    if parts and parts[0] == "new-split":
        rows.append((parts[1], parts[parts.index("--surface") + 1]))
assert rows == [
    ("down", "surface:1"),
    ("right", "surface:20"),
    ("down", "surface:20"),
    ("down", "surface:21"),
    ("down", "surface:22"),
    ("down", "surface:23"),
], rows
PY
pass "vertical layout topology"

: > "$LAYOUT_LOG"
printf '%s\n' '29' > "$LAYOUT_COUNTER"
printf '%s\n' 'vertical' > "$LAYOUT_PROJECT/.bmad/layout"
(cd "$LAYOUT_PROJECT" && CMUX_WORKSPACE_ID=workspace:1 CMUX_SURFACE_ID=surface:1 \
  CMUX_LAYOUT_LOG="$LAYOUT_LOG" CMUX_COUNTER_FILE="$LAYOUT_COUNTER" \
  PATH="$LAYOUT_BIN:/usr/bin:/bin" \
  bash "$ROOT/bmad-run/scripts/layout.sh" brainstorm "$PWD" >/dev/null)
python3 - "$LAYOUT_LOG" <<'PY'
import sys
rows = []
for line in open(sys.argv[1]):
    parts = line.split()
    if parts and parts[0] == "new-split":
        rows.append((parts[1], parts[parts.index("--surface") + 1]))
assert rows == [
    ("down", "surface:1"),
    ("right", "surface:30"),
    ("down", "surface:30"),
], rows
PY
pass "persisted vertical phase subset topology"

# Polling markers: each provider still reaches idle; Codex approval is detected.
for engine in claude grok codex; do
  screen='? for shortcuts'
  [ "$engine" = "grok" ] && screen='╰ prompt ╯'
  [ "$engine" = "codex" ] && screen='›'
  CMUX_SCREEN="$screen" CMUX_TEST_LOG="$CMUX_LOG" PATH="$FAKEBIN:/usr/bin:/bin" \
    bash "$ROOT/bmad-run/scripts/await_idle.sh" surface:9 5 "$engine" >/dev/null
done
pass "provider polling idle markers"
set +e
CMUX_SCREEN='Do you want to run this command? Yes, proceed' CMUX_TEST_LOG="$CMUX_LOG" PATH="$FAKEBIN:/usr/bin:/bin" \
  bash "$ROOT/bmad-run/scripts/await_idle.sh" surface:9 5 codex >/dev/null
RC=$?
set -e
assert_eq "codex approval marker" "3" "$RC"

printf 'PASS %s checks\n' "$PASS"
