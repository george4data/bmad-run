#!/usr/bin/env python3
"""PreToolUse(Bash) guard for the bmad-run orchestrator.

Auto-approves a Bash command ONLY when it drives cmux terminals (incl. compound
poll loops that Claude Code can't statically analyze) AND contains no dangerous
operation. Everything else falls through to the normal permission prompt (this
hook stays silent / makes no decision).

The hard part: the orchestrator's own poll loops `grep` the sub-agent screen for
danger markers, so the loop TEXT literally contains "rm -rf", "sudo", "git push",
"--hard", etc. — inside a quoted grep pattern. A plain text scan would both
wrongly reject those loops and be unsafe.

So we scan a SKELETON of the command in which quoted string literals (data) are
removed, while command substitutions `$(...)`/`` `...` `` are KEPT (so a hidden
`"$(rm -rf /)"` is still caught). Benign redirects (`2>&1`, `>/dev/null`) are
stripped first; any remaining file-write redirect is treated as dangerous.

Input: tool JSON on stdin. Output: a PreToolUse "allow" decision (JSON), or
nothing (no decision -> normal prompt).
"""
import json
import re
import sys

SCOPE_MARKERS = ("cmux", "await_idle.sh", "read_reply.sh", "send_prompt.sh",
                 "layout.sh", "spawn_role.sh")

# Dangerous binaries / flags, matched on the de-quoted skeleton (word-boundary).
DANGER = re.compile(
    r"\b(rm|rmdir|sudo|chmod|chown|chgrp|dd|mkfs\w*|mv|cp|ln|kill|pkill|"
    r"killall|shutdown|reboot|halt|launchctl|curl|wget|scp|sftp|ssh|nc|"
    r"npm|npx|yarn|pnpm|pip|pip3|brew|gem|cargo|go|make|eval|exec|tee|"
    r"node|deno|bun|ruby|perl|php|osascript|defaults|crontab|at|"
    r"git\s+push|git\s+reset|git\s+checkout|git\s+clean|git\s+rebase)\b"
    r"|--hard\b|--force\b|-rf\b|-fr\b|\bforce-push\b",
    re.IGNORECASE,
)
REDIRECT = re.compile(r"(?<![0-9&])>>?\s*\S|&>\s*\S")  # any file-write redirect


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


def is_safe(cmd: str) -> bool:
    if not any(m in cmd for m in SCOPE_MARKERS):
        return False
    skeleton = strip_quotes_keep_subs(cmd)
    # Remove benign redirects before checking for dangerous ones.
    for tok in (">/dev/null 2>&1", "> /dev/null 2>&1", "2>/dev/null",
                "2> /dev/null", ">/dev/null", "> /dev/null", "2>&1", "&>/dev/null"):
        skeleton = skeleton.replace(tok, " ")
    if DANGER.search(skeleton):
        return False
    if REDIRECT.search(skeleton):
        return False
    return True


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    if data.get("tool_name") not in (None, "Bash"):
        return 0
    cmd = (data.get("tool_input") or {}).get("command", "")
    if not isinstance(cmd, str) or not cmd.strip():
        return 0
    if not is_safe(cmd):
        return 0  # let the normal permission prompt handle it
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "permissionDecisionReason":
                "bmad-run: cmux terminal control/query; no dangerous ops",
        }
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
