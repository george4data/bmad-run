#!/usr/bin/env bash
# init_team.sh — write a sensible default .bmad/team.json if absent.
# Detects which engines are installed and assigns roles accordingly.
set -euo pipefail

mkdir -p .bmad
TARGET=".bmad/team.json"

if [ -f "$TARGET" ]; then
  echo "$TARGET already exists; leaving it untouched."
  exit 0
fi

HAS_CLAUDE=0; command -v claude >/dev/null 2>&1 && HAS_CLAUDE=1
HAS_AGY=0;    command -v agy    >/dev/null 2>&1 && HAS_AGY=1

# Orchestrator: prefer CLAUDE when available — the auto-approval hook lives in
# .claude/settings.local.json and only applies to a claude orchestrator. Use the
# `haiku` ALIAS (cheap, and aliases reliably switch via /model; pinned ids may not).
if [ "$HAS_CLAUDE" -eq 1 ]; then
  ORCH_ENGINE="claude"; ORCH_MODEL="haiku"
elif [ "$HAS_AGY" -eq 1 ]; then
  ORCH_ENGINE="agy"; ORCH_MODEL="gemini-3.5-flash"
else
  ORCH_ENGINE="claude"; ORCH_MODEL="haiku"
fi

# Dev prefers claude; reviewer prefers the *other* engine for cross-vendor review.
DEV_ENGINE="claude"; [ "$HAS_CLAUDE" -eq 0 ] && DEV_ENGINE="agy"
REVIEW_PICKER=""   # agy has no model flag — selected via /model picker by index
if [ "$DEV_ENGINE" = "claude" ] && [ "$HAS_AGY" -eq 1 ]; then
  # agy reviewer: "model" is the picker LABEL (documentation); picker_index
  # (1-based from the top of agy's /model list) is what actually selects it.
  REVIEW_ENGINE="agy"; REVIEW_MODEL="Gemini 3.5 Flash (Medium)"; REVIEW_PICKER=1
elif [ "$DEV_ENGINE" = "agy" ] && [ "$HAS_CLAUDE" -eq 1 ]; then
  REVIEW_ENGINE="claude"; REVIEW_MODEL="opus"
else
  REVIEW_ENGINE="$DEV_ENGINE"; REVIEW_MODEL=""   # only one engine available
fi

# Per-role models for claude roles (aliases switch reliably via /model). Heavy
# roles get opus; the rest sonnet/haiku. Empty for agy roles (use agy's default).
# Bump these to "opus" everywhere if you want max capability over cost.
if [ "$DEV_ENGINE" = "claude" ]; then
  M_HEAVY='"model": "opus", '; M_MID='"model": "sonnet", '; M_LIGHT='"model": "haiku", '
else
  M_HEAVY=''; M_MID=''; M_LIGHT=''
fi

# agy reviewer policy: agy has no cmux hook/Feed integration, so babysitting its
# permission prompts is the slowest, most error-prone path in the system. The
# reviewer only READS code and writes findings, so we contain it instead:
# --sandbox (terminal restrictions) + skip-permissions (no prompts). The
# orchestrator warns the human once at startup (SKILL §5 YOLO rule).
AGY_REVIEW_FLAGS='"launch_flags": ["--sandbox", "--dangerously-skip-permissions"], "yolo": true'
review_block() {
  if [ -n "$REVIEW_PICKER" ]; then
    printf '{ "engine": "%s", "model": "%s", "picker_index": %s, %s }' "$REVIEW_ENGINE" "$REVIEW_MODEL" "$REVIEW_PICKER" "$AGY_REVIEW_FLAGS"
  elif [ "$REVIEW_ENGINE" = "agy" ]; then
    printf '{ "engine": "agy", %s }' "$AGY_REVIEW_FLAGS"
  elif [ -n "$REVIEW_MODEL" ]; then
    printf '{ "engine": "%s", "model": "%s" }' "$REVIEW_ENGINE" "$REVIEW_MODEL"
  else
    printf '{ "engine": "%s" }' "$REVIEW_ENGINE"
  fi
}

cat > "$TARGET" <<EOF
{
  "orchestrator": { "engine": "$ORCH_ENGINE", "model": "$ORCH_MODEL", "switch_model_in_session": true },
  "roles": {
    "analyst":   { "engine": "$DEV_ENGINE", ${M_MID}"persona_skill": "bmad-agent-analyst" },
    "pm":        { "engine": "$DEV_ENGINE", ${M_MID}"persona_skill": "bmad-agent-pm" },
    "architect": { "engine": "$DEV_ENGINE", ${M_HEAVY}"persona_skill": "bmad-agent-architect" },
    "ux":        { "engine": "$DEV_ENGINE", ${M_MID}"persona_skill": "bmad-agent-ux-designer" },
    "scrummaster": { "engine": "$DEV_ENGINE", ${M_LIGHT}"persona_skill": "bmad-agent-dev" },
    "dev":       { "engine": "$DEV_ENGINE", ${M_HEAVY}"persona_skill": "bmad-agent-dev" },
    "reviewer":  $(review_block)
  },
  "max_review_cycles": 3,
  "brainstorm_rounds": 3,
  "turn_detection": "hooks_with_polling",
  "permission_policy": "orchestrator_answers",
  "autonomy": {
    "mode": "supervised",
    "stop_triggers": ["cloud_infra", "db_migration_remote", "publish_push", "secrets_spend", "destructive_fs_outside_tree"],
    "gate_policy": "orchestrator_approves",
    "max_autonomous_minutes": 120,
    "max_total_review_cycles": 20,
    "heartbeat_every_minutes": 10
  },
  "await_idle_timeout_seconds": 600
}
EOF

echo "Wrote default $TARGET:"
cat "$TARGET"
echo
echo "Review/edit it, then continue /bmad-run."
echo "Autonomy defaults to 'supervised'. Run /bmad-run auto for an unattended run"
echo "(orchestrator self-approves PRD/architecture/UX gates; pauses ONLY for"
echo "cloud/infra, publish/push, secrets/spend, and destructive-fs ops)."
