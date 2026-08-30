#!/usr/bin/env bash
# init_team.sh [--max] [--engine auto|claude|grok|agy|codex]
# Write a sensible default .bmad/team.json if absent.
# Detects which engines are installed and assigns roles accordingly.
#
#   init_team.sh          BALANCED profile (default) — Opus only where it pays.
#   init_team.sh --max    MAX-CAPABILITY profile — Opus on every authoring role.
#
# The two differ ONLY in the model/effort per role; see the profile block below.
set -euo pipefail

PROFILE="balanced"
REQUESTED_ENGINE="auto"
while [ $# -gt 0 ]; do
  case "$1" in
    --max) PROFILE="max" ;;
    --balanced) PROFILE="balanced" ;;
    --engine) REQUESTED_ENGINE="${2:?--engine requires auto|claude|grok|agy|codex}"; shift ;;
    -h|--help) grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown arg: $1 (expected --max, --balanced, or --engine)" >&2; exit 1 ;;
  esac
  shift
done
case "$REQUESTED_ENGINE" in auto|claude|grok|agy|codex) ;;
  *) echo "bad --engine: $REQUESTED_ENGINE (auto|claude|grok|agy|codex)" >&2; exit 1 ;;
esac

mkdir -p .bmad
TARGET=".bmad/team.json"

if [ -f "$TARGET" ]; then
  echo "$TARGET already exists; leaving it untouched."
  exit 0
fi

HAS_CLAUDE=0; command -v claude >/dev/null 2>&1 && HAS_CLAUDE=1
HAS_AGY=0;    command -v agy    >/dev/null 2>&1 && HAS_AGY=1
HAS_GROK=0;   command -v grok   >/dev/null 2>&1 && HAS_GROK=1
HAS_CODEX=0;  command -v codex  >/dev/null 2>&1 && HAS_CODEX=1

# Orchestrator: prefer CLAUDE when available — cmux Feed + event-driven idle.
# grok is next: it reads .claude/settings.local.json (permissions + PreToolUse)
# so Layer B auto-approval still works, but idle is screen-polling. Preserve the
# existing agy fallback before adding Codex as the final automatic fallback.
# Keep it cheap: it only routes. (No/low effort — routing shouldn't reason hard.)
if [ "$REQUESTED_ENGINE" = "codex" ]; then
  ORCH_ENGINE="codex"; ORCH_MODEL="gpt-5.6-luna"; ORCH_EFFORT="low"
elif [ "$REQUESTED_ENGINE" = "claude" ]; then
  ORCH_ENGINE="claude"; ORCH_MODEL="claude-haiku-4-5"; ORCH_EFFORT=""
elif [ "$REQUESTED_ENGINE" = "grok" ]; then
  ORCH_ENGINE="grok"; ORCH_MODEL="grok-4.5"; ORCH_EFFORT="low"
elif [ "$REQUESTED_ENGINE" = "agy" ]; then
  ORCH_ENGINE="agy"; ORCH_MODEL="gemini-3.6-flash-low"; ORCH_EFFORT="low"
elif [ "$HAS_CLAUDE" -eq 1 ]; then
  ORCH_ENGINE="claude"; ORCH_MODEL="claude-haiku-4-5"; ORCH_EFFORT=""
elif [ "$HAS_GROK" -eq 1 ]; then
  ORCH_ENGINE="grok"; ORCH_MODEL="grok-4.5"; ORCH_EFFORT="low"
elif [ "$HAS_AGY" -eq 1 ]; then
  ORCH_ENGINE="agy"; ORCH_MODEL="gemini-3.6-flash-low"; ORCH_EFFORT="low"
elif [ "$HAS_CODEX" -eq 1 ]; then
  ORCH_ENGINE="codex"; ORCH_MODEL="gpt-5.6-luna"; ORCH_EFFORT="low"
else
  ORCH_ENGINE="claude"; ORCH_MODEL="claude-haiku-4-5"; ORCH_EFFORT=""
fi

# Dev prefers claude (event-driven idle + native BMAD skills); grok next
# (scans .claude/skills/ so BMAD personas work); preserve agy next, then Codex.
if [ "$REQUESTED_ENGINE" != "auto" ]; then
  DEV_ENGINE="$REQUESTED_ENGINE"
elif [ "$HAS_CLAUDE" -eq 1 ]; then
  DEV_ENGINE="claude"
elif [ "$HAS_GROK" -eq 1 ]; then
  DEV_ENGINE="grok"
elif [ "$HAS_AGY" -eq 1 ]; then
  DEV_ENGINE="agy"
elif [ "$HAS_CODEX" -eq 1 ]; then
  DEV_ENGINE="codex"
else
  DEV_ENGINE="claude"
fi

# Reviewer prefers a *different* vendor from Dev for adversarial review.
# When Dev is claude, prefer grok over agy: grok still loads bmad-* skills
# from .claude/skills/ (compat scan), so `bmad-code-review` works as a skill
# name; agy cannot resolve them and needs an inlined brief.
pick_reviewer() {
  local other="$1"
  if [ "$other" != "grok" ] && [ "$HAS_GROK" -eq 1 ]; then
    REVIEW_ENGINE="grok"; REVIEW_MODEL="grok-4.6"; REVIEW_EFFORT="high"
  elif [ "$other" != "agy" ] && [ "$HAS_AGY" -eq 1 ]; then
    REVIEW_ENGINE="agy"; REVIEW_MODEL="gemini-3.6-flash-high"; REVIEW_EFFORT="high"
  elif [ "$other" != "claude" ] && [ "$HAS_CLAUDE" -eq 1 ]; then
    REVIEW_ENGINE="claude"; REVIEW_MODEL="claude-opus-5"; REVIEW_EFFORT="high"
  elif [ "$other" != "codex" ] && [ "$HAS_CODEX" -eq 1 ]; then
    REVIEW_ENGINE="codex"; REVIEW_MODEL="gpt-5.6-sol"; REVIEW_EFFORT="high"
  else
    REVIEW_ENGINE="$DEV_ENGINE"
    case "$DEV_ENGINE" in
      grok)   REVIEW_MODEL="grok-4.6"; REVIEW_EFFORT="high" ;;
      claude) REVIEW_MODEL="claude-opus-5"; REVIEW_EFFORT="high" ;;
      codex)  REVIEW_MODEL="gpt-5.6-sol"; REVIEW_EFFORT="high" ;;
      *)      REVIEW_MODEL=""; REVIEW_EFFORT="" ;;
    esac
  fi
}
pick_reviewer "$DEV_ENGINE"

# Per-role model + reasoning effort for claude roles. Both are applied as LAUNCH
# FLAGS (--model/--effort), so PINNED ids are safe here (the /model slash command
# is alias-only; the flag is not). Effort is what actually buys depth per dollar.
# Add "[1m]" to a model id (e.g. claude-opus-5[1m]) for the 1M-context variant.
#
# Shared by both profiles — these roles are never the place to save money:
#   architect -> opus/xhigh  one-shot decisions everything downstream inherits
#   dev       -> opus/high   many turns per story; xhigh is slow+costly there
#   pm        -> opus/high   PRD quality gates the whole run
#
# BALANCED (default) vs MAX differ on the rest:
#   analyst/ux  balanced sonnet/medium — elicitation is dialogue-bound, so the
#               model spends most turns asking, not reasoning.
#               max      analyst opus/high, ux opus/xhigh — worth it when the
#               domain is unfamiliar or the UX *is* the product (UX gets the
#               higher effort because its output is a spec others build from,
#               while the analyst's is a conversation with the human).
#   scrummaster balanced sonnet/medium, max sonnet/high. NOT a cheap role either
#               way: it runs bmad-create-story, which assembles the context the
#               Dev implements from. Only its sprint-status updates are trivial.
# The orchestrator stays cheap in BOTH — it only routes.
if [ "$DEV_ENGINE" = "claude" ]; then
  M_ARCH='"model": "claude-opus-5", "effort": "xhigh", '
  M_DEV='"model": "claude-opus-5", "effort": "high", '
  M_PM='"model": "claude-opus-5", "effort": "high", '
  if [ "$PROFILE" = "max" ]; then
    M_ANALYST='"model": "claude-opus-5", "effort": "high", '
    M_UX='"model": "claude-opus-5", "effort": "xhigh", '
    M_SM='"model": "claude-sonnet-5", "effort": "high", '
  else
    M_ANALYST='"model": "claude-sonnet-5", "effort": "medium", '
    M_UX='"model": "claude-sonnet-5", "effort": "medium", '
    M_SM='"model": "claude-sonnet-5", "effort": "medium", '
  fi
elif [ "$DEV_ENGINE" = "grok" ]; then
  # grok-4.6 is the capable authoring model; grok-4.5 is the cheaper tier
  # (analyst/ux in balanced — same split as sonnet vs opus).
  M_ARCH='"model": "grok-4.6", "effort": "xhigh", '
  M_DEV='"model": "grok-4.6", "effort": "high", '
  M_PM='"model": "grok-4.6", "effort": "high", '
  if [ "$PROFILE" = "max" ]; then
    M_ANALYST='"model": "grok-4.6", "effort": "high", '
    M_UX='"model": "grok-4.6", "effort": "xhigh", '
    M_SM='"model": "grok-4.6", "effort": "high", '
  else
    M_ANALYST='"model": "grok-4.5", "effort": "medium", '
    M_UX='"model": "grok-4.5", "effort": "medium", '
    M_SM='"model": "grok-4.6", "effort": "medium", '
  fi
elif [ "$DEV_ENGINE" = "codex" ]; then
  # Codex uses model_reasoning_effort (model_flags.sh maps the shared field).
  # Keep authoring roles in workspace-write/on-request; the reviewer below is
  # separately contained in read-only/never.
  C_AUTHOR='"launch_flags": ["--sandbox", "workspace-write", "--ask-for-approval", "on-request"], '
  M_ARCH='"model": "gpt-5.6-sol", "effort": "xhigh", '"$C_AUTHOR"
  M_DEV='"model": "gpt-5.6-sol", "effort": "high", '"$C_AUTHOR"
  M_PM='"model": "gpt-5.6-sol", "effort": "high", '"$C_AUTHOR"
  if [ "$PROFILE" = "max" ]; then
    M_ANALYST='"model": "gpt-5.6-sol", "effort": "high", '"$C_AUTHOR"
    M_UX='"model": "gpt-5.6-sol", "effort": "xhigh", '"$C_AUTHOR"
    M_SM='"model": "gpt-5.6-terra", "effort": "high", '"$C_AUTHOR"
  else
    M_ANALYST='"model": "gpt-5.6-terra", "effort": "medium", '"$C_AUTHOR"
    M_UX='"model": "gpt-5.6-terra", "effort": "medium", '"$C_AUTHOR"
    M_SM='"model": "gpt-5.6-terra", "effort": "medium", '"$C_AUTHOR"
  fi
else
  M_ARCH=''; M_DEV=''; M_PM=''; M_ANALYST=''; M_UX=''; M_SM=''
fi

# --max puts the UX designer on grok when it's installed (a different vendor
# from Dev, at xhigh — the UX spec is built from). Balanced keeps UX on the
# cheaper authoring engine. Overridden below only when Dev isn't already grok.
UX_ENGINE="$DEV_ENGINE"
if [ "$REQUESTED_ENGINE" = "auto" ] && [ "$HAS_GROK" -eq 1 ] && [ "$DEV_ENGINE" != "grok" ] && [ "$PROFILE" = "max" ]; then
  UX_ENGINE="grok"
  M_UX='"model": "grok-4.6", "effort": "xhigh", '
fi

# agy reviewer policy: agy has no cmux hook/Feed integration, so babysitting its
# permission prompts is the slowest, most error-prone path in the system. The
# reviewer only READS code and writes findings, so we contain it instead:
# --sandbox (terminal restrictions) + skip-permissions (no prompts). The
# orchestrator warns the human once at startup (SKILL §5 YOLO rule).
AGY_REVIEW_FLAGS='"launch_flags": ["--sandbox", "--dangerously-skip-permissions"], "yolo": true'
# grok reviewer: read-only sandbox + always-approve. grok's --sandbox needs a
# profile (unlike agy's bare --sandbox). --always-approve is the native YOLO
# flag; --dangerously-skip-permissions is accepted as a Claude-compat alias.
GROK_REVIEW_FLAGS='"launch_flags": ["--sandbox", "read-only", "--always-approve"], "yolo": true'
# Codex reviewer: never prompts, but remains in the read-only sandbox. This is
# intentionally NOT Codex's dangerous bypass flag.
CODEX_REVIEW_FLAGS='"launch_flags": ["--sandbox", "read-only", "--ask-for-approval", "never"]'
review_block() {
  if [ "$REVIEW_ENGINE" = "agy" ] && [ -n "$REVIEW_MODEL" ]; then
    printf '{ "engine": "agy", "model": "%s", "effort": "%s", %s }' "$REVIEW_MODEL" "$REVIEW_EFFORT" "$AGY_REVIEW_FLAGS"
  elif [ "$REVIEW_ENGINE" = "agy" ]; then
    printf '{ "engine": "agy", %s }' "$AGY_REVIEW_FLAGS"
  elif [ "$REVIEW_ENGINE" = "grok" ] && [ -n "$REVIEW_MODEL" ]; then
    printf '{ "engine": "grok", "model": "%s", "effort": "%s", %s }' "$REVIEW_MODEL" "$REVIEW_EFFORT" "$GROK_REVIEW_FLAGS"
  elif [ "$REVIEW_ENGINE" = "grok" ]; then
    printf '{ "engine": "grok", %s }' "$GROK_REVIEW_FLAGS"
  elif [ "$REVIEW_ENGINE" = "codex" ] && [ -n "$REVIEW_MODEL" ]; then
    printf '{ "engine": "codex", "model": "%s", "effort": "%s", %s }' "$REVIEW_MODEL" "$REVIEW_EFFORT" "$CODEX_REVIEW_FLAGS"
  elif [ "$REVIEW_ENGINE" = "codex" ]; then
    printf '{ "engine": "codex", %s }' "$CODEX_REVIEW_FLAGS"
  elif [ -n "$REVIEW_MODEL" ]; then
    printf '{ "engine": "%s", "model": "%s", "effort": "%s" }' "$REVIEW_ENGINE" "$REVIEW_MODEL" "$REVIEW_EFFORT"
  else
    printf '{ "engine": "%s" }' "$REVIEW_ENGINE"
  fi
}

ORCH_EFFORT_FIELD=""
[ -n "$ORCH_EFFORT" ] && ORCH_EFFORT_FIELD=" \"effort\": \"$ORCH_EFFORT\","

cat > "$TARGET" <<EOF
{
  "orchestrator": { "engine": "$ORCH_ENGINE", "model": "$ORCH_MODEL",${ORCH_EFFORT_FIELD} "switch_model_in_session": true },
  "roles": {
    "analyst":   { "engine": "$DEV_ENGINE", ${M_ANALYST}"persona_skill": "bmad-agent-analyst" },
    "pm":        { "engine": "$DEV_ENGINE", ${M_PM}"persona_skill": "bmad-agent-pm" },
    "architect": { "engine": "$DEV_ENGINE", ${M_ARCH}"persona_skill": "bmad-agent-architect" },
    "ux":        { "engine": "$UX_ENGINE", ${M_UX}"persona_skill": "bmad-agent-ux-designer" },
    "scrummaster": { "engine": "$DEV_ENGINE", ${M_SM}"persona_skill": "bmad-agent-dev" },
    "dev":       { "engine": "$DEV_ENGINE", ${M_DEV}"persona_skill": "bmad-agent-dev" },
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

echo "Wrote $TARGET (profile: $PROFILE, engine: $REQUESTED_ENGINE):"
cat "$TARGET"
echo
if [ "$ORCH_ENGINE" = "codex" ]; then
  echo 'Review/edit it, then continue $bmad-run.'
else
  echo "Review/edit it, then continue /bmad-run."
fi
echo
if [ "$DEV_ENGINE" = "codex" ]; then
  if [ "$PROFILE" = "balanced" ]; then
    echo "Profile 'balanced': gpt-5.6-sol on pm/architect/dev, gpt-5.6-terra on analyst/ux/scrummaster."
    echo "For gpt-5.6-sol on every authoring role: remove $TARGET and rerun with --max --engine codex"
  else
    echo "Profile 'max': gpt-5.6-sol on all primary authoring roles; gpt-5.6-terra/high on scrummaster."
  fi
elif [ "$DEV_ENGINE" = "grok" ]; then
  if [ "$PROFILE" = "balanced" ]; then
    echo "Profile 'balanced': grok-4.6 on pm/architect/dev/scrummaster, grok-4.5 on analyst/ux."
    echo "For grok-4.6 on every authoring role: rm $TARGET && init_team.sh --max"
  else
    echo "Profile 'max': grok-4.6 on every authoring role (architect/ux at xhigh too)."
    echo "For the cheaper mix: rm $TARGET && init_team.sh --balanced"
  fi
elif [ "$PROFILE" = "balanced" ]; then
  echo "Profile 'balanced': Opus on pm/architect/dev, Sonnet on analyst/ux/scrummaster."
  echo "For Opus on every authoring role: rm $TARGET && init_team.sh --max"
else
  if [ "$UX_ENGINE" = "grok" ]; then
    echo "Profile 'max': Opus on pm/architect/dev/analyst, grok-4.6/xhigh on ux, Sonnet/high on scrummaster."
  else
    echo "Profile 'max': Opus on every authoring role (analyst/ux at xhigh too)."
  fi
  echo "For the cheaper mix: rm $TARGET && init_team.sh --balanced"
fi
echo
echo "Model + effort are applied as launch configuration, so pinned IDs work."
echo "Effort: claude low|medium|high|xhigh|max, grok low|medium|high|xhigh,"
echo "agy low|medium|high, codex low|medium|high|xhigh|max|ultra."
echo "Raise a role's depth by bumping its 'effort' (e.g. dev -> xhigh); use the"
echo "'[1m]' suffix (claude-opus-5[1m]) for the 1M-context variant."
if [ "$ORCH_ENGINE" = "codex" ]; then
  echo 'Autonomy defaults to supervised. Run $bmad-run auto for an unattended run'
else
  echo "Autonomy defaults to 'supervised'. Run /bmad-run auto for an unattended run"
fi
echo "(orchestrator self-approves PRD/architecture/UX gates; pauses ONLY for"
echo "cloud/infra, publish/push, secrets/spend, and destructive-fs ops)."
