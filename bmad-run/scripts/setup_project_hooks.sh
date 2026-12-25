#!/usr/bin/env bash
# setup_project_hooks.sh [project_dir]
#
# Idempotently merge the bmad-run auto-approval config into
# <project>/.claude/settings.local.json (claude AND grok both read this) and
# <project>/.grok/hooks/bmad-run-pretooluse.json (grok-native), and
# <project>/.codex/hooks.json (Codex-native) so the
# orchestrator never stalls on permission prompts for cmux terminal control/query:
#   - permissions.allow: "Bash(cmux:*)" + the bmad_run.py
#   - Claude/Grok PreToolUse(Bash): approve_cmux_loops.py auto-approves
#     compound cmux poll loops (which allow-list patterns can't match) while still
#     letting anything dangerous fall through to a normal prompt.
#   - Codex PermissionRequest(Bash): the same policy returns Codex's native allow
#     envelope; a Codex PreToolUse hook separately hard-denies the destructive set.
#   - Codex rules: .codex/rules/bmad-run.rules forbids what only the human may do.
#
# Safe to run repeatedly: it dedupes allow entries and won't add the hook twice.
# Prints "CHANGED ..." with what (if anything) it modified.
set -euo pipefail

PROJECT="${1:-$PWD}"
SCRIPTS_DIR="$(cd "$(dirname "$0")" && pwd)"
GUARD="$SCRIPTS_DIR/approve_cmux_loops.py"
SETTINGS_DIR="$PROJECT/.claude"
TARGET="$SETTINGS_DIR/settings.local.json"

[ -f "$GUARD" ] || { echo "ERROR: guard not found: $GUARD" >&2; exit 1; }
mkdir -p "$SETTINGS_DIR"
[ -f "$TARGET" ] || printf '{}\n' > "$TARGET"

python3 - "$TARGET" "$GUARD" "$SCRIPTS_DIR" <<'PY'
import json, os, shlex, sys

target, guard, scripts_dir = sys.argv[1], sys.argv[2], sys.argv[3]
project = os.path.dirname(os.path.dirname(target))  # target = <project>/.claude/settings.local.json
try:
    with open(target) as f:
        data = json.load(f)
    if not isinstance(data, dict):
        data = {}
except Exception:
    data = {}

# --- permissions.allow ------------------------------------------------------
allow = data.setdefault("permissions", {}).setdefault("allow", [])
want = ["Bash(cmux:*)"]
for folder in (scripts_dir, ".claude/skills/bmad-run/scripts", ".agents/skills/bmad-run/scripts",
               ".grok/skills/bmad-run/scripts"):
    want.append(f"Bash(python3 {os.path.join(folder, 'bmad_run.py')}:*)")

# BMAD's own in-tree scripts.
# BMAD runs them through uv. The prefix is a path inside _bmad/,
# so it cannot be used to run anything else.
for folder in ("_bmad/scripts/", "_bmad/method/scripts/"):
    for base in ("", project + "/"):
        want.append(f"Bash(uv run {base}{folder}:*)")
        want.append(f'Bash(uv run "{base}{folder}:*)')

# Conservative "safe dev" ops so SUB-AGENTS using the Claude-compatible
# settings path (Claude and Grok; Grok loads .claude/settings.local.json)
# don't prompt the orchestrator for routine
# read-only / in-tree work. Per SKILL §5 auto-approve list. Deliberately EXCLUDES
# git push/reset/checkout/branch/clean/restore/rebase, rm, sudo — those stay gated.
want += [
    "Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)", "Bash(git show:*)",
    "Bash(git add:*)", "Bash(git commit:*)", "Bash(git rev-parse:*)",
    "Bash(git ls-files:*)", "Bash(git stash list:*)",
    # common test / lint / build runners (harmless prefixes if the stack is different)
    "Bash(npm test:*)", "Bash(npm run test:*)", "Bash(npm run lint:*)",
    "Bash(npm run build:*)", "Bash(npm run typecheck:*)",
    "Bash(pnpm test:*)", "Bash(pnpm run test:*)", "Bash(pnpm run lint:*)", "Bash(pnpm run build:*)",
    "Bash(yarn test:*)",
    "Bash(pytest:*)", "Bash(python -m pytest:*)", "Bash(python3 -m pytest:*)",
    "Bash(ruff:*)", "Bash(mypy:*)", "Bash(go test:*)", "Bash(cargo test:*)", "Bash(make test:*)",
]
added_allow = 0
for w in want:
    if w not in allow:
        allow.append(w)
        added_allow += 1

# Prune footgun blanket allows that nullify §5 gating — both git blankets and
# interpreter/launcher blankets (e.g. "Bash(python3 *)" lets an agent run
# arbitrary code: python3 -c 'shutil.rmtree(...)'). These accumulate when a
# human clicks "don't ask again" — re-pruned on every preflight.
PRUNE = {
    "Bash(git *)", "Bash(git:*)", "Bash(git)", "Bash(git *:*)",
    "Bash(python *)", "Bash(python:*)", "Bash(python3 *)", "Bash(python3:*)",
    "Bash(node *)", "Bash(node:*)", "Bash(bash *)", "Bash(bash:*)",
    "Bash(sh *)", "Bash(sh:*)", "Bash(zsh *)", "Bash(zsh:*)",
    "Bash(open *)", "Bash(open:*)", "Bash(npx *)", "Bash(npx:*)",
    "Bash(curl *)", "Bash(curl:*)", "Bash(perl *)", "Bash(ruby *)",
    "Bash(osascript *)", "Bash(osascript:*)", "Bash(eval *)", "Bash(xargs *)",
}
before = len(allow)
allow[:] = [x for x in allow if x not in PRUNE]
pruned = before - len(allow)

# Hard deny for the truly destructive set: deny outranks allow AND ask, and no
# keystroke (orchestrator or Feed) can approve it in-session. A sub-agent that
# needs one of these must propose an alternative, or the human runs it manually
# in that pane (the pane is a real terminal — that's the designed escape hatch).
deny = data["permissions"].setdefault("deny", [])
want_deny = [
    "Bash(sudo:*)",
    "Bash(rm -rf:*)", "Bash(rm -fr:*)",
    "Bash(git push --force:*)", "Bash(git push -f:*)", "Bash(git push --force-with-lease:*)",
]
added_deny = 0
for w in want_deny:
    if w not in deny:
        deny.append(w)
        added_deny += 1

# Escalate (always PROMPT) the dangerous ops. `ask` takes precedence over `allow`,
# so these stay gated even if a broad allow sneaks back in (SKILL §5 escalate list).
# These mirror references/pause-triggers.json — the SAME consequential classes the
# orchestrator (Layer B) refuses to self-approve, applied here to SUB-AGENTS
# (Layer A) so a sub-agent that tries to deploy/publish/touch secrets is escalated
# to the human even in an `auto` run. Keep in sync with pause-triggers.json.
ask = data["permissions"].setdefault("ask", [])
want_ask = [
    # destructive fs / history
    "Bash(git push:*)", "Bash(git checkout:*)", "Bash(git clean:*)", "Bash(git rebase:*)",
    # Only the forms that delete, rename or overwrite. BMAD's builder unstages files
    # and prints the current branch in every story, and each question stops the run.
    "Bash(git reset --hard:*)", "Bash(git reset --merge:*)", "Bash(git reset --keep:*)",
    "Bash(git reset * --hard*)", "Bash(git reset * --merge*)", "Bash(git reset * --keep*)",
    "Bash(git branch -d:*)", "Bash(git branch -D:*)", "Bash(git branch --delete:*)",
    "Bash(git branch -m:*)", "Bash(git branch -M:*)", "Bash(git branch --move:*)",
    "Bash(git branch -f:*)", "Bash(git branch --force:*)",
    "Bash(git restore:*)", "Bash(rm:*)", "Bash(sudo:*)",
    # cloud / infra mutation (pause-triggers: cloud_infra)
    "Bash(terraform:*)", "Bash(pulumi:*)", "Bash(kubectl:*)", "Bash(helm:*)",
    "Bash(gcloud:*)", "Bash(aws:*)", "Bash(az:*)",
    "Bash(firebase deploy:*)", "Bash(vercel:*)", "Bash(netlify:*)",
    "Bash(wrangler:*)", "Bash(serverless:*)", "Bash(sls:*)", "Bash(sam deploy:*)",
    "Bash(cdk:*)", "Bash(fly:*)", "Bash(flyctl:*)", "Bash(heroku:*)",
    "Bash(ansible-playbook:*)",
    # external publish / push (pause-triggers: publish_push)
    "Bash(npm publish:*)", "Bash(pnpm publish:*)", "Bash(yarn publish:*)",
    "Bash(docker push:*)", "Bash(podman push:*)", "Bash(docker login:*)",
    "Bash(gh release:*)", "Bash(gh pr merge:*)", "Bash(gh auth:*)",
    "Bash(cargo publish:*)", "Bash(gem push:*)", "Bash(twine upload:*)",
    "Bash(mvn deploy:*)", "Bash(gradle publish:*)",
    # secrets / spend (pause-triggers: secrets_spend)
    "Bash(vault:*)", "Bash(op read:*)", "Bash(op item:*)", "Bash(doppler:*)",
    "Bash(security find-generic-password:*)", "Bash(security find-internet-password:*)",
    # remote db migrations (pause-triggers: db_migration_remote)
    "Bash(prisma migrate deploy:*)", "Bash(prisma db push:*)",
    "Bash(alembic upgrade:*)", "Bash(flyway migrate:*)",
]
for old in ("Bash(git branch:*)", "Bash(git reset:*)"):   # from earlier versions of this script
    if old in ask:
        ask.remove(old)
added_ask = 0
for w in want_ask:
    if w not in ask:
        ask.append(w)
        added_ask += 1

# --- hooks.PreToolUse(Bash) -------------------------------------------------
pre = data.setdefault("hooks", {}).setdefault("PreToolUse", [])
def has_guard():
    for entry in pre:
        if entry.get("matcher") == "Bash":
            for h in entry.get("hooks", []):
                if h.get("type") == "command" and "approve_cmux_loops.py" in h.get("command", ""):
                    return True
    return False

added_hook = False
if not has_guard():
    hook = {"type": "command", "command": f"python3 {guard}", "timeout": 10}
    bash_entry = next((e for e in pre if e.get("matcher") == "Bash"), None)
    if bash_entry is None:
        pre.append({"matcher": "Bash", "hooks": [hook]})
    else:
        bash_entry.setdefault("hooks", []).append(hook)
    added_hook = True

with open(target, "w") as f:
    json.dump(data, f, indent=2)
    f.write("\n")

# --- grok-native PreToolUse hook -------------------------------------------
# Grok also reads .claude/settings.local.json, but project hooks there require
# folder trust. A native .grok/hooks/*.json is the grok-first path and is
# merged with the Claude-compat hook (identical handlers are deduped).
grok_hooks_dir = os.path.join(project, ".grok", "hooks")
os.makedirs(grok_hooks_dir, exist_ok=True)
grok_hook_path = os.path.join(grok_hooks_dir, "bmad-run-pretooluse.json")
grok_payload = {
    "hooks": {
        "PreToolUse": [
            {
                "matcher": "Bash|run_terminal_command",
                "hooks": [
                    {"type": "command", "command": f"python3 {guard}", "timeout": 10}
                ],
            }
        ]
    }
}
grok_hook_added = False
try:
    with open(grok_hook_path) as f:
        existing = json.load(f)
except Exception:
    existing = None
if existing != grok_payload:
    with open(grok_hook_path, "w") as f:
        json.dump(grok_payload, f, indent=2)
        f.write("\n")
    grok_hook_added = True

# --- Codex-native hooks ------------------------------------------------------
# Codex approval hooks use PermissionRequest, not a PreToolUse "allow". The
# provider env marker makes the shared guard emit the right event-specific JSON.
# A paired PreToolUse hook only hard-denies sudo/rm-rf/force-push; ordinary tools
# remain governed by Codex's sandbox + approval policy.
codex_dir = os.path.join(project, ".codex")
os.makedirs(codex_dir, exist_ok=True)
codex_hook_path = os.path.join(codex_dir, "hooks.json")
try:
    with open(codex_hook_path) as f:
        codex_data = json.load(f)
    if not isinstance(codex_data, dict):
        codex_data = {}
except Exception:
    codex_data = {}
codex_data.setdefault("description", "bmad-run project orchestration policy")
codex_hooks = codex_data.setdefault("hooks", {})
codex_command = f"BMAD_HOOK_PROVIDER=codex python3 {shlex.quote(guard)}"
codex_hook_added = False

for event in ("PreToolUse", "PermissionRequest"):
    groups = codex_hooks.setdefault(event, [])
    desired = {
        "type": "command",
        "command": codex_command,
        "timeout": 10,
        "statusMessage": "Checking bmad-run command policy",
    }
    present = False
    for group in groups:
        if group.get("matcher") != "Bash":
            continue
        kept = []
        for handler in group.get("hooks", []):
            is_ours = (
                handler.get("type") == "command"
                and "approve_cmux_loops.py" in handler.get("command", "")
                and "BMAD_HOOK_PROVIDER=codex" in handler.get("command", "")
            )
            if not is_ours:
                kept.append(handler)
            elif not present:
                kept.append(desired)
                present = True
                if handler != desired:
                    codex_hook_added = True
            else:
                codex_hook_added = True  # remove duplicate bmad-run handlers
        group["hooks"] = kept
    if not present:
        groups.append({
            "matcher": "Bash",
            "hooks": [desired],
        })
        codex_hook_added = True

if codex_hook_added or not os.path.exists(codex_hook_path):
    with open(codex_hook_path, "w") as f:
        json.dump(codex_data, f, indent=2)
        f.write("\n")

# --- Codex rules -------------------------------------------------------------
# Codex runs project hooks only after the user has trusted them one by one, and a
# personal rule such as `allow git push` would win over its normal question. In
# rule files the strictest decision wins, so these hold whatever the user allows.
# Local clean-up stays out: Codex's sandbox already keeps it inside the project.
LOCAL = ("rm -r ", "rmdir", "git branch -D", "git branch -d", "drop ", "truncate ")
with open(os.path.join(os.path.dirname(scripts_dir), "references", "pause-triggers.json")) as f:
    classes = json.load(f)["classes"]
lines = ["# Written by bmad-run from pause-triggers.json. Do not edit; it is replaced."]
for cls in classes.values():
    for pattern in cls["patterns"]:
        if not pattern.startswith(LOCAL):
            lines.append("prefix_rule(pattern=%s, decision=\"forbidden\", justification=%s)" % (
                json.dumps(pattern.split()),
                json.dumps("Only the human runs this (%s). Report it and go on without it."
                           % cls["label"])))
rules_path = os.path.join(codex_dir, "rules", "bmad-run.rules")
os.makedirs(os.path.dirname(rules_path), exist_ok=True)
with open(rules_path, "w") as f:
    f.write("\n".join(lines) + "\n")

print(
    f"CHANGED allow+={added_allow} ask+={added_ask} deny+={added_deny} "
    f"pruned={pruned} hook_added={added_hook} grok_hook_added={grok_hook_added} "
    f"codex_hook_added={codex_hook_added} target={target} codex_target={codex_hook_path}"
)
PY
