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

1. TRUSTED ENTRYPOINTS. When the program is one of bmad-run's own scripts, in
   bmad-run's own folder, its arguments are data. They are scanned only for
   injection (command substitutions and write redirects). bmad_run.py applies
   references/pause-triggers.json itself before it answers any agent's dialog.

2. MODE. `auto` never widens what this hook approves. The mode is only named in
   the reason, so the transcript shows which kind of run it was.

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
SCOPE_MARKERS = ("cmux", "bmad_run.py", "setup_project_hooks.sh")

# bmad-run's OWN helper scripts — when one of these is the program being run,
# its argument flags are configured launch flags (data), not a top-level danger.
TRUSTED_SCRIPTS = ("bmad_run.py", "setup_project_hooks.sh")
# What a poll loop around cmux may run besides cmux itself. Anything else, such
# as an interpreter, awk, or an unknown script, goes to the normal prompt.
LOOP_PROGRAMS = {"cmux", "grep", "rg", "sed", "jq", "sleep", "echo", "printf", "cat",
                 "head", "tail", "wc", "tr", "cut", "sort", "uniq", "date", "seq", "true",
                 "false", "test", "[", "[[", "break", "continue", "exit", "read"}
KEYWORDS = {"do", "done", "then", "else", "fi", "if", "elif", "while", "until", "!", "time"}
INTERPRETERS = ("bash", "sh", "zsh", "python3", "python")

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
    """The run's mode, from .bmad/autonomy. Default: supervised."""
    try:
        with open(os.path.join(".bmad", "autonomy")) as f:
            m = f.read().strip()
            if m in ("supervised", "auto"):
                return m
    except Exception:
        pass
    return "supervised"


def programs(skeleton: str) -> list:
    """The program each command segment runs. `bash X/foo.sh` yields X/foo.sh.
    A newline separates commands just as `;` does."""
    names = []
    for seg in re.split(r"[;|&\n]+", skeleton):
        toks = seg.split()
        if not toks:
            continue
        first = toks[0]
        if os.path.basename(first) in INTERPRETERS and len(toks) > 1:
            first = toks[1]
        names.append(first)
    return names


def only_loop_programs(skeleton: str) -> bool:
    for seg in re.split(r"[;|&\n(){}`]+|\$(?=\()", skeleton):
        toks = seg.split()
        while toks and (toks[0] in KEYWORDS or re.match(r"^\w+=", toks[0])):
            toks.pop(0)
        if not toks or toks[0] == "for":
            continue
        if toks[0] == "sed" and any(t.startswith("-i") or t == "--in-place" for t in toks):
            return False
        ours = toks[0] in INTERPRETERS and len(toks) > 1 and is_our_script(toks[1])
        if not (ours or toks[0] in LOOP_PROGRAMS or is_our_script(toks[0])):
            return False
    return True


def is_our_script(program: str) -> bool:
    """A known name is not enough: it must also be in a bmad-run folder."""
    folder, name = os.path.split(os.path.expanduser(program))
    if name not in TRUSTED_SCRIPTS or not folder:
        return False
    if os.path.realpath(folder) == os.path.dirname(os.path.realpath(__file__)):
        return True
    return ".." not in folder.split(os.sep) and any(
        os.path.normpath(folder) == os.path.join(base, skills, "bmad-run", "scripts")
        for base in ("", os.getcwd(), os.path.expanduser("~"))
        for skills in (".claude/skills", ".agents/skills", ".grok/skills",
                       ".codex/skills", ".agy/skills"))


def drop_literal_heredocs(cmd: str) -> str:
    """Remove bodies of <<'EOF' heredocs: the shell never expands them."""
    return re.sub(r"<<-?\s*(['\"])(\w+)\1([^\n]*)\n.*?\n\s*\2(?=\n|$)", r"\3",
                  cmd, flags=re.DOTALL)


def is_trusted_entrypoint(skeleton: str) -> bool:
    """True iff EVERY command segment's program is a bmad-run helper script or
    cmux. (If any segment is something else, we don't get the entrypoint pass —
    fall back to the normal danger scan.)"""
    names = programs(skeleton)
    return bool(names) and all(n == "cmux" or is_our_script(n) for n in names)


def is_safe(cmd: str, mode: str) -> bool:
    if not any(m in cmd for m in SCOPE_MARKERS):
        return False
    skeleton = strip_benign_redirects(strip_quotes_keep_subs(cmd))

    # A prompt piped in as a quoted heredoc is data for our script, so it is left
    # out here, and only here: `bash <<'EOF'` still gets the full scan below.
    plain = strip_benign_redirects(strip_quotes_keep_subs(drop_literal_heredocs(cmd)))
    if is_trusted_entrypoint(plain):
        return not (INJECT.search(plain) or REDIRECT.search(plain))

    # A poll loop around cmux: full danger scan, and only read-only programs.
    if DANGER.search(skeleton) or REDIRECT.search(skeleton):
        return False
    return only_loop_programs(skeleton)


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
