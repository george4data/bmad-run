#!/usr/bin/env bash
# preflight.sh — verify the environment before /bmad-run starts.
# Exits non-zero and prints actionable guidance if something required is missing.
set -uo pipefail

ok()   { printf '  \033[32m✓\033[0m %s\n' "$1"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$1"; }
bad()  { printf '  \033[31m✗\033[0m %s\n' "$1"; }

FAIL=0
echo "BMAD-run preflight:"

# cmux (required)
if command -v cmux >/dev/null 2>&1; then
  ok "cmux found: $(cmux version 2>/dev/null | head -n1)"
else
  bad "cmux not found. Install cmux (https://cmux.com) and run inside a cmux terminal."
  FAIL=1
fi

# Must be running inside cmux so we can drive surfaces
if [ -n "${CMUX_WORKSPACE_ID:-}" ]; then
  ok "Inside cmux workspace: ${CMUX_WORKSPACE_ID}"
else
  warn "CMUX_WORKSPACE_ID not set. Launch this from a cmux terminal so the orchestrator can control surfaces."
fi
[ -n "${CMUX_SURFACE_ID:-}" ] && ok "Orchestrator surface: ${CMUX_SURFACE_ID}"

# claude (required if any role uses it)
if command -v claude >/dev/null 2>&1; then
  ok "claude (Claude Code) found"
else
  warn "claude not found. Needed for roles whose engine is 'claude'. Install: npm i -g @anthropic-ai/claude-code"
fi

# agy (required if any role uses it)
if command -v agy >/dev/null 2>&1; then
  ok "agy (Antigravity CLI) found: $(agy --version 2>/dev/null | head -n1)"
  warn "agy has NO cmux hook integration (no events/Feed/restore): agy roles run on screen-polling, and their permission prompts are answered via the TUI only."
  if ! ls .agy/skills/bmad-agent-* >/dev/null 2>&1 && ! ls .agy/skills/bmad-code-review >/dev/null 2>&1; then
    warn "BMAD skills not found under .agy/skills — agy roles may not resolve skills like bmad-code-review. Inline the full instructions in relay prompts for agy roles."
  fi
else
  warn "agy not found. Needed for roles whose engine is 'agy' (e.g. reviewer). Install the Antigravity CLI."
fi

# grok (required if any role uses it)
if command -v grok >/dev/null 2>&1; then
  ok "grok (Grok Build TUI) found: $(grok version 2>/dev/null | head -n1)"
  warn "grok has NO cmux hook/Feed integration: grok roles run on screen-polling. Grok reads .claude/settings.local.json (permissions + PreToolUse), so Layer A/B still apply."
  if grok models 2>/dev/null | grep -qi 'logged in'; then
    ok "grok is authenticated"
  else
    warn "grok may not be logged in. Run: grok login   (or set XAI_API_KEY)"
  fi
else
  warn "grok not found. Needed for roles whose engine is 'grok'. Install the Grok CLI (https://docs.x.ai/build/cli/reference)."
fi

# codex (required if any role uses it)
if command -v codex >/dev/null 2>&1; then
  ok "codex (OpenAI Codex CLI) found: $(codex --version 2>/dev/null | head -n1)"
  ok "codex emits cmux agent.hook.* events carrying surface_id: Codex roles get event-driven turn detection, same as Claude."
  warn "codex has no cmux Feed integration, so the orchestrator answers its TUI permission prompts itself (no human Feed card). Project PermissionRequest hooks still auto-approve safe orchestration commands."
  if codex login status 2>/dev/null | grep -qi 'logged in'; then
    ok "codex is authenticated"
  else
    warn "codex may not be logged in. Run: codex login"
  fi
  CODEX_SYNC_DIR="$(cd "$(dirname "$0")" && pwd)"
  if [ -f "$CODEX_SYNC_DIR/sync_codex_skills.sh" ]; then
    CODEX_SYNC_OUT="$(bash "$CODEX_SYNC_DIR/sync_codex_skills.sh" "$PWD" 2>/dev/null || true)"
    case "$CODEX_SYNC_OUT" in
      *"linked="[1-9]*) ok "linked BMAD persona/workflow skills into .agents/skills for Codex" ;;
    esac
  fi
  if ! ls .agents/skills/bmad-agent-* >/dev/null 2>&1 && ! ls .agents/skills/bmad-code-review >/dev/null 2>&1; then
    warn "BMAD persona/workflow skills not found under .agents/skills or a bridgeable provider skill tree — Codex roles need Codex-visible BMAD skills and invoke them as \$bmad-*."
  fi
else
  warn "codex not found. Needed for roles whose engine is 'codex'. Install the Codex CLI, then run: codex login"
fi

# cmux Claude-wrapper hook liveness (drives event-based turn detection).
# A session resumed after a cmux app relaunch can come back WITHOUT hook wiring;
# await_idle then silently degrades to polling — surface that here.
SESSIONS_FILE="$HOME/.cmuxterm/claude-hook-sessions.json"
if [ -n "${CMUX_SURFACE_ID:-}" ] && [ -f "$SESSIONS_FILE" ]; then
  if grep -qi "${CMUX_SURFACE_ID}" "$SESSIONS_FILE" 2>/dev/null; then
    ok "cmux Claude wrapper active (this session is hook-registered: event-driven turn detection available)"
  else
    warn "This session is NOT in $SESSIONS_FILE — hooks not wired (bare resume?). Turn detection falls back to polling. Relaunch the pane with a fresh 'claude' to restore events."
  fi
elif [ -n "${CMUX_SURFACE_ID:-}" ]; then
  warn "$SESSIONS_FILE missing — cmux Claude Code integration may be disabled (Settings). Event-driven detection unavailable; polling fallback will be used."
fi

# BMAD install (required) — look for .bmad or installed bmad skills
if [ -d ".bmad" ] || ls .claude/skills/bmad-* >/dev/null 2>&1 || ls .agy/skills/bmad-* >/dev/null 2>&1 || ls .grok/skills/bmad-* >/dev/null 2>&1 || ls .agents/skills/bmad-* >/dev/null 2>&1; then
  ok "BMAD method appears installed in this project"
else
  bad "BMAD not detected. Run:  npx bmad-method install   (in this project) before invoking bmad-run."
  FAIL=1
fi

# team.json (soft — init_team.sh can create it) + model/effort sanity.
# A bad model ID does NOT fail a launch (the CLI boots and runs on something
# else), so validating here is what keeps a whole run off the wrong model.
if [ -f ".bmad/team.json" ]; then
  ok ".bmad/team.json present"
  PF_DIR="$(cd "$(dirname "$0")" && pwd)"
  [ -f "$PF_DIR/check_models.sh" ] && bash "$PF_DIR/check_models.sh" ".bmad/team.json" || true
else
  warn ".bmad/team.json missing — will offer to create a default (init_team.sh)."
fi

# Autonomy mode report. The mode is resolved by resolve_autonomy.sh at /bmad-run
# start (and persisted to .bmad/autonomy); here we just surface what's on disk so
# the human sees, during preflight, whether this will be an unattended run. The
# one-time "Proceed?" confirmation for auto lives in SKILL §0.6 (orchestrator).
AUTON="supervised"
if [ -f ".bmad/autonomy" ]; then
  AUTON="$(tr -d '[:space:]' < .bmad/autonomy 2>/dev/null || echo supervised)"
elif [ -f ".bmad/team.json" ]; then
  AUTON="$(python3 -c 'import json,sys
try:
  print((json.load(open(".bmad/team.json")).get("autonomy") or {}).get("mode","supervised"))
except Exception:
  print("supervised")' 2>/dev/null || echo supervised)"
fi
if [ "$AUTON" = "auto" ]; then
  warn "AUTONOMY = auto: orchestrator will run UNATTENDED and self-approve PRD/architecture/UX/readiness gates on your behalf."
  warn "It will STOP and ask you ONLY for: cloud/infra, publish/push, secrets/spend, destructive-fs (references/pause-triggers.json)."
else
  ok "AUTONOMY = supervised (gates require your approval). Use /bmad-run auto for an unattended run."
fi

# cmux auto-approval hook + allowlist (idempotent). Ensures the orchestrator
# doesn't stall on permission prompts for cmux control/query (incl. poll loops).
SELF_DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$SELF_DIR/setup_project_hooks.sh" ]; then
  HOOK_OUT="$(bash "$SELF_DIR/setup_project_hooks.sh" "$PWD" 2>/dev/null || true)"
  case "$HOOK_OUT" in
    *"hook_added=True"*|*"grok_hook_added=True"*|*"codex_hook_added=True"*|*"allow+="[1-9]*|*"ask+="[1-9]*|*"deny+="[1-9]*|*"pruned="[1-9]*)
      warn "Updated auto-approval hooks / allowlist / gated-ops — open /hooks once (or restart this CLI) so it loads. Grok also needs /hooks-trust the first time; Codex requires trusting the project hook in /hooks." ;;
    *CHANGED*) ok "cmux auto-approval hook + allow/ask lists present" ;;
  esac
fi

echo
if [ "$FAIL" -ne 0 ]; then
  echo "Preflight FAILED. Resolve the ✗ items above, then re-run bmad-run."
  exit 1
fi
echo "Preflight OK."
