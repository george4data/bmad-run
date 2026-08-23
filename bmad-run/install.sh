#!/usr/bin/env bash
# install.sh — install the bmad-run skill into Claude Code, Antigravity, and/or Grok.
#
#   ./install.sh                # auto-detect; install to whatever's present, project scope
#   ./install.sh --global       # install to user scope (~) instead of ./project
#   ./install.sh --target claude # force one target (claude|agy|grok|both|all)
#
# Skill layout: a directory named bmad-run/ containing SKILL.md (+ scripts/, references/).
set -euo pipefail

SCOPE="project"   # project | global
TARGET="auto"     # auto | claude | agy | grok | both | all

while [ $# -gt 0 ]; do
  case "$1" in
    --global) SCOPE="global" ;;
    --project) SCOPE="project" ;;
    --target) TARGET="${2:?}"; shift ;;
    -h|--help) grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown arg: $1" >&2; exit 1 ;;
  esac
  shift
done

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
SKILL_NAME="bmad-run"

claude_dir() { [ "$SCOPE" = "global" ] && echo "$HOME/.claude/skills" || echo "$PWD/.claude/skills"; }
agy_dir()    { [ "$SCOPE" = "global" ] && echo "$HOME/.agy/skills"    || echo "$PWD/.agy/skills"; }
grok_dir()   { [ "$SCOPE" = "global" ] && echo "$HOME/.grok/skills"   || echo "$PWD/.grok/skills"; }

want_claude=0; want_agy=0; want_grok=0
case "$TARGET" in
  auto) command -v claude >/dev/null 2>&1 && want_claude=1
        command -v agy    >/dev/null 2>&1 && want_agy=1
        command -v grok   >/dev/null 2>&1 && want_grok=1 ;;
  claude) want_claude=1 ;;
  agy) want_agy=1 ;;
  grok) want_grok=1 ;;
  both) want_claude=1; want_agy=1 ;;
  all)  want_claude=1; want_agy=1; want_grok=1 ;;
  *) echo "bad --target: $TARGET (claude|agy|grok|both|all)" >&2; exit 1 ;;
esac

if [ "$want_claude" -eq 0 ] && [ "$want_agy" -eq 0 ] && [ "$want_grok" -eq 0 ]; then
  echo "No target CLI detected/selected. Install claude, grok, and/or agy, or pass --target." >&2
  exit 1
fi

# Dev-only files that must NOT ship inside the installed skill (diagnostics,
# not part of the runtime). Matched by basename under scripts/.
DEV_ONLY="events_probe.sh"

install_to() {
  local base="$1" dest="$1/$SKILL_NAME"
  mkdir -p "$base"
  rm -rf "$dest"
  mkdir -p "$dest/scripts" "$dest/references"
  cp "$SRC_DIR/SKILL.md" "$dest/"
  # Copy runtime scripts, skipping directories (__pycache__) and dev-only diagnostics.
  for f in "$SRC_DIR"/scripts/*; do
    [ -f "$f" ] || continue
    case "$(basename "$f")" in
      $DEV_ONLY) continue ;;
    esac
    cp "$f" "$dest/scripts/"
  done
  cp -R "$SRC_DIR"/references/. "$dest/references/"
  chmod +x "$dest"/scripts/*.sh 2>/dev/null || true
  echo "  installed -> $dest"
}

echo "Installing '$SKILL_NAME' ($SCOPE scope):"
[ "$want_claude" -eq 1 ] && install_to "$(claude_dir)"
[ "$want_agy"    -eq 1 ] && install_to "$(agy_dir)"
[ "$want_grok"   -eq 1 ] && install_to "$(grok_dir)"

# For a project-scope install, pre-configure this project's
# .claude/settings.local.json (claude + grok both read it) and .grok/hooks/
# with the cmux auto-approval hook + allowlist so the orchestrator never stalls
# on permission prompts. (Global installs do this at first /bmad-run via
# preflight, since the project isn't known at install time.)
if [ "$SCOPE" = "project" ]; then
  HOOK_SETUP=""
  [ "$want_claude" -eq 1 ] && HOOK_SETUP="$(claude_dir)/$SKILL_NAME/scripts/setup_project_hooks.sh"
  [ -z "$HOOK_SETUP" ] && [ "$want_grok" -eq 1 ] && HOOK_SETUP="$(grok_dir)/$SKILL_NAME/scripts/setup_project_hooks.sh"
  [ -z "$HOOK_SETUP" ] && [ "$want_agy" -eq 1 ] && HOOK_SETUP="$(agy_dir)/$SKILL_NAME/scripts/setup_project_hooks.sh"
  if [ -n "$HOOK_SETUP" ] && [ -f "$HOOK_SETUP" ]; then
    echo "Configuring project auto-approval (hook + cmux allowlist):"
    bash "$HOOK_SETUP" "$PWD" | sed 's/^/  /' || echo "  (skipped: $HOOK_SETUP failed)"
  fi
fi

cat <<EOF

Done. Next:
  1) Ensure BMAD is installed in your project:  npx bmad-method install
  2) (optional) create .bmad/team.json or let /bmad-run scaffold it
  3) cd into your project, launch your orchestrator CLI (claude, grok, or agy)
  4) run:  /bmad-run        (supervised — confirms gates with you)
      or:  /bmad-run auto   (unattended — self-approves gates; pauses only for
                             cloud/infra, publish/push, secrets, destructive ops)

Some CLIs require enabling skills in settings and/or a window reload before
new skills appear.
EOF
