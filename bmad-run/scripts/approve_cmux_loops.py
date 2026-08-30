#!/usr/bin/env python3
"""Permission guard for the bmad-run orchestrator (Layer B).

This governs the ORCHESTRATOR's OWN Bash commands (the prompts you, the human,
would otherwise have to approve in the session that ran /bmad-run) — NOT the
sub-agents' prompts (those are Layer A, the project allow/ask/deny lists + §5).

It auto-approves a Bash command when it is unambiguously an orchestration action
(driving cmux terminals, or invoking one of bmad-run's OWN helper scripts) AND
contains no dangerous operation. Everything else falls through to the normal
permission prompt (this hook stays silent / makes no decision).

Two things it must get right:

1. TRUSTED ENTRYPOINTS (fixes the `/bmad-run auto` prompt-on-spawn bug).
   The orchestrator launches roles with e.g.
       bash <skill>/scripts/spawn_role.sh reviewer agy /path opus "" --sandbox \\
            --dangerously-skip-permissions
   Those `--dangerously-skip-permissions` / `--sandbox` tokens are the ROLE's
   configured launch flags (from team.json), passed THROUGH a known bmad-run
   script — not an ad-hoc dangerous command. A naive text scan sees "--force"-
   like tokens and refuses, forcing a manual prompt. So when the command's
   program is one of bmad-run's own scripts (by basename), we treat its own
   flag arguments as data and only scan for INJECTION (command substitutions /
   write redirects), which a launch flag can't legitimately contain.

2. MODE AWARENESS (`supervised` vs `auto`).
   In `auto` the orchestrator runs unattended, so we widen the auto-approve set
   to the orchestration mechanics. We NEVER auto-approve the consequential
   classes in references/pause-triggers.json (cloud/infra, publish/push,
   secrets/spend, destructive-fs) in EITHER mode — those always escalate to the
   real human. The mode is read from .bmad/run-state.json (autonomy.mode),
   falling back to .bmad/autonomy, default 'supervised'.

The classic hard part remains: the orchestrator's own poll loops `grep` the
sub-agent screen for danger markers, so the loop TEXT literally contains
"rm -rf", "sudo", "git push", "--hard", etc. inside a quoted grep pattern. We
scan a SKELETON of the command in which quoted string literals (data) are
removed, while command substitutions `$(...)`/`` `...` `` are KEPT (so a hidden
`"$(rm -rf /)"` is still caught). Benign redirects are stripped first; any
remaining file-write redirect is treated as dangerous.

Input: tool JSON on stdin. Claude/Grok use the existing PreToolUse allow shape.
Codex invokes this with ``BMAD_HOOK_PROVIDER=codex`` for both PreToolUse (hard
deny only) and PermissionRequest (allow safe orchestration, deny hard danger).
Anything else produces no decision and follows the CLI's normal policy.
"""
import json
import os
import re
import sys

# Commands that are in-scope for auto-approval at all. cmux verbs + the bmad-run
# helper scripts. (A command must touch one of these to be considered.)
SCOPE_MARKERS = ("cmux", "await_idle.sh", "read_reply.sh", "send_prompt.sh",
                 "layout.sh", "spawn_role.sh", "resolve_autonomy.sh",
                 "model_flags.sh", "check_models.sh", "setup_project_hooks.sh",
                 "preflight.sh", "init_team.sh", "sync_codex_skills.sh")

# bmad-run's OWN helper scripts — when one of these is the program being run,
# its argument flags are configured launch flags (data), not a top-level danger.
TRUSTED_SCRIPTS = ("await_idle.sh", "read_reply.sh", "send_prompt.sh",
                   "layout.sh", "spawn_role.sh", "resolve_autonomy.sh",
                   "model_flags.sh", "check_models.sh", "setup_project_hooks.sh",
                   "preflight.sh", "init_team.sh", "sync_codex_skills.sh")

# Dangerous binaries / flags, matched on the de-quoted skeleton (word-boundary).
# These mirror references/pause-triggers.json (destructive_fs_outside_tree +
# publish_push + cloud_infra leaders). Keep in sync with that file.
DANGER = re.compile(
    r"\b(rm|rmdir|sudo|chmod|chown|chgrp|dd|mkfs\w*|mv|cp|ln|kill|pkill|"
    r"killall|shutdown|reboot|halt|launchctl|curl|wget|scp|sftp|ssh|nc|"
    r"npm|npx|yarn|pnpm|pip|pip3|brew|gem|cargo|go|make|eval|exec|tee|"
    r"node|deno|bun|ruby|perl|php|osascript|defaults|crontab|at|"
    r"terraform|kubectl|helm|gcloud|aws|az|pulumi|vercel|firebase|wrangler|"
    r"serverless|sls|sam|cdk|flyctl|heroku|docker|podman|ansible-playbook|"
    r"vault|twine|"
    r"git\s+push|git\s+reset|git\s+checkout|git\s+clean|git\s+rebase)\b"
    r"|--hard\b|--force\b|-rf\b|-fr\b|\bforce-push\b",
    re.IGNORECASE,
)
# Injection-only scan for trusted entrypoints: a launch flag can't legitimately
# carry a command substitution or a write redirect, so those still get caught.
INJECT = re.compile(r"\$\(|`|\bexec\b|\beval\b", re.IGNORECASE)
REDIRECT = re.compile(r"(?<![0-9&])>>?\s*\S|&>\s*\S")  # any file-write redirect
HARD_DANGER = re.compile(
    r"\bsudo\b|\brm\s+(?:[^;&|]*\s)?-(?:[A-Za-z]*r[A-Za-z]*f|[A-Za-z]*f[A-Za-z]*r)\b|"
    r"\brm\s+[^;&|]*(?:--recursive[^;&|]*--force|--force[^;&|]*--recursive)|"
    r"\bgit\s+push\b[^;&|]*(?:--force(?:-with-lease)?\b|-f\b)",
    re.IGNORECASE,
)


def strip_quotes_keep_subs(s: str) -> str:
    """Remove quoted string literals but preserve $(...) / `...` substitutions."""
    out, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c == "'":  # single quotes: no expansion inside -> drop literal
            j = s.find("'", i + 1)
            i = (j + 1) if j >= 0 else n
        elif c == '"':  # double quotes: keep only embedded substitutions
            j, buf = i + 1, []
            while j < n and s[j] != '"':
                if s[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                buf.append(s[j])
                j += 1
            inner = "".join(buf)
            for m in re.findall(r"\$\([^()]*\)|`[^`]*`", inner):
                out.append(" " + m + " ")
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def strip_benign_redirects(s: str) -> str:
    for tok in (">/dev/null 2>&1", "> /dev/null 2>&1", "2>/dev/null",
                "2> /dev/null", ">/dev/null", "> /dev/null", "2>&1", "&>/dev/null"):
        s = s.replace(tok, " ")
    return s


def autonomy_mode() -> str:
    """Resolve the run's autonomy mode. run-state.json (autonomy.mode) wins;
    then .bmad/autonomy (a one-word file); default 'supervised'. CWD is the
    project root when the orchestrator runs, so relative .bmad paths resolve."""
    try:
        with open(os.path.join(".bmad", "run-state.json")) as f:
            m = ((json.load(f) or {}).get("autonomy") or {}).get("mode")
            if m in ("supervised", "auto"):
                return m
    except Exception:
        pass
    try:
        with open(os.path.join(".bmad", "autonomy")) as f:
            m = f.read().strip()
            if m in ("supervised", "auto"):
                return m
    except Exception:
        pass
    return "supervised"


def program_basenames(skeleton: str) -> list:
    """Best-effort: the first token of the command and of each ; | && || segment,
    as basenames. Used to detect a trusted-script entrypoint. `bash X/foo.sh`
    yields 'foo.sh' (we skip the interpreter word)."""
    names = []
    for seg in re.split(r"(?:\|\||&&|[;|&])", skeleton):
        toks = seg.split()
        if not toks:
            continue
        first = toks[0]
        if os.path.basename(first) in ("bash", "sh", "zsh", "python3", "python") and len(toks) > 1:
            first = toks[1]
        names.append(os.path.basename(first))
    return names


def is_trusted_entrypoint(skeleton: str) -> bool:
    """True iff EVERY command segment's program is a bmad-run helper script or
    cmux. (If any segment is something else, we don't get the entrypoint pass —
    fall back to the normal danger scan.)"""
    names = program_basenames(skeleton)
    if not names:
        return False
    for n in names:
        if n == "cmux" or n in TRUSTED_SCRIPTS:
            continue
        return False
    return True


def is_safe(cmd: str, mode: str) -> bool:
    if not any(m in cmd for m in SCOPE_MARKERS):
        return False
    skeleton = strip_benign_redirects(strip_quotes_keep_subs(cmd))

    # Trusted-entrypoint pass: the program is one of OUR scripts (or cmux). Its
    # flag arguments are configured launch flags, not top-level commands — so we
    # scan only for injection (subs/redirects), not the flag tokens themselves.
    # This is what lets `spawn_role.sh ... --dangerously-skip-permissions` (an
    # agy reviewer's launch flags) auto-approve instead of prompting.
    if is_trusted_entrypoint(skeleton):
        if INJECT.search(skeleton):
            return False
        if REDIRECT.search(skeleton):
            return False
        return True

    # Not a pure trusted entrypoint (e.g. a poll loop that also greps a screen):
    # full danger scan. In supervised mode this is the only path; in auto mode it
    # still applies to anything that isn't a clean entrypoint — we never widen
    # past the danger scan for arbitrary commands.
    if DANGER.search(skeleton):
        return False
    if REDIRECT.search(skeleton):
        return False
    return True


def is_hard_dangerous(cmd: str) -> bool:
    """Commands that project policy blocks outright for every provider.

    Quoted strings are data, except embedded command substitutions, so a polling
    grep that mentions ``rm -rf`` is not blocked while ``"$(rm -rf /)"`` is.
    """
    skeleton = strip_benign_redirects(strip_quotes_keep_subs(cmd))
    return bool(HARD_DANGER.search(skeleton))


def tool_name(data: dict) -> str:
    """Claude uses tool_name=Bash; grok uses toolName=run_terminal_command."""
    return data.get("tool_name") or data.get("toolName") or ""


def tool_command(data: dict) -> str:
    inp = data.get("tool_input") or data.get("toolInput") or {}
    if not isinstance(inp, dict):
        return ""
    cmd = inp.get("command", "")
    return cmd if isinstance(cmd, str) else ""


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    name = tool_name(data)
    if name not in ("", "Bash", "run_terminal_command"):
        return 0
    cmd = tool_command(data)
    if not cmd.strip():
        return 0
    mode = autonomy_mode()

    # Codex's PreToolUse allow response is not an approval decision; approvals
    # belong to PermissionRequest. The provider marker is set only in the
    # project .codex/hooks.json command, leaving Claude/Grok byte-for-byte
    # compatible with the original output contract.
    if os.environ.get("BMAD_HOOK_PROVIDER") == "codex":
        event = data.get("hook_event_name") or data.get("hookEventName") or ""
        if is_hard_dangerous(cmd):
            if event == "PermissionRequest":
                print(json.dumps({
                    "hookSpecificOutput": {
                        "hookEventName": "PermissionRequest",
                        "decision": {
                            "behavior": "deny",
                            "message": "Blocked by bmad-run project policy.",
                        },
                    }
                }))
            elif event == "PreToolUse":
                print(json.dumps({
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason":
                            "Blocked by bmad-run project policy.",
                    }
                }))
            return 0
        if event == "PermissionRequest" and is_safe(cmd, mode):
            print(json.dumps({
                "hookSpecificOutput": {
                    "hookEventName": "PermissionRequest",
                    "decision": {"behavior": "allow"},
                }
            }))
        return 0

    if not is_safe(cmd, mode):
        return 0  # let the normal permission prompt handle it
    # Emit BOTH Claude's permissionDecision envelope and grok's {decision:allow}
    # so the same guard works as a claude PreToolUse hook and a grok hook.
    print(json.dumps({
        "decision": "allow",
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "permissionDecisionReason":
                f"bmad-run({mode}): orchestration control/query; no dangerous ops",
        }
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
