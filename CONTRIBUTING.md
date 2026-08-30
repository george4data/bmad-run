# Contributing to bmad-run

Thanks for your interest! bmad-run is a Claude Code / Codex / Grok / Antigravity **skill** —
mostly Markdown (the orchestrator's instructions) plus a handful of Bash + Python
helper scripts. There is no build step and no package to compile.

## Project shape

- [`bmad-run/SKILL.md`](bmad-run/SKILL.md) — the orchestrator's instructions (the
  prompt the CLI loads). Most behavior changes start here.
- [`bmad-run/references/`](bmad-run/references/) — authoritative docs the skill
  reads at runtime (cmux recipes, the phase map, JSON schemas, and
  `pause-triggers.json` — the single source of truth for what stops an `auto` run).
- [`bmad-run/scripts/`](bmad-run/scripts/) — Bash helpers the orchestrator calls
  (turn detection, sending prompts, layout, spawning roles) + the Python
  `PreToolUse` permission guard.

Two invariants worth knowing before you change anything:

1. **No headless agents.** Sub-agents are always interactive cmux sessions driven
   via `cmux send` / `read-screen`. Don't introduce `claude -p`, `codex exec`,
   `grok -p`, or `agy -p`.
2. **Two permission layers** (see [SKILL §0.6 / §5](bmad-run/SKILL.md)). Layer A is
   how the orchestrator answers a *sub-agent's* prompts (the project allow/ask/deny
   lists); Layer B is the orchestrator's *own* Bash guard
   ([`approve_cmux_loops.py`](bmad-run/scripts/approve_cmux_loops.py)). The
   consequential action classes in
   [`pause-triggers.json`](bmad-run/references/pause-triggers.json) must stay gated
   in **both** layers. If you add a class there, mirror it into the Layer-A `ask`
   list in `setup_project_hooks.sh` and the Layer-B `DANGER` regex.

## Prerequisites for local work

- `bash`, `python3` (3.8+) — preinstalled on macOS/Linux.
- Optional, only to exercise the live orchestration path: [cmux](https://cmux.com),
  `claude`, `codex`, `grok`, `agy`, and a project with `npx bmad-method install` run in it.

Most contributions (scripts, schemas, the guard) can be tested **without** cmux.

## Validate before opening a PR

```bash
# Bash syntax for every helper
for f in bmad-run/scripts/*.sh; do bash -n "$f" && echo "ok $f"; done

# Python syntax for the guard
python3 -m py_compile bmad-run/scripts/approve_cmux_loops.py

# JSON validity for the schemas + pause-triggers
for j in bmad-run/references/*.json; do
  python3 -c "import json,sys; json.load(open(sys.argv[1])); print('ok', sys.argv[1])" "$j"
done

# Mocked provider regression suite (no live cmux session required)
bash tests/regression.sh
```

### Testing the permission guard

`approve_cmux_loops.py` reads a tool-call JSON on stdin and prints an `allow`
decision only when a command is safe orchestration. Feed it a command to see what
it decides:

```bash
printf '%s' '{"tool_name":"Bash","tool_input":{"command":"cmux send --surface S x"}}' \
  | python3 bmad-run/scripts/approve_cmux_loops.py
# -> prints an "allow" decision (orchestration; no dangerous ops)

printf '%s' '{"tool_name":"Bash","tool_input":{"command":"terraform apply"}}' \
  | python3 bmad-run/scripts/approve_cmux_loops.py
# -> prints nothing (falls through to a normal permission prompt)
```

If you touch the guard, add cases on both sides of the boundary: a legitimate
orchestration command that must **allow**, and a dangerous variant (including one
smuggled through `$(...)`, a write redirect, or a helper-script argument) that
must **prompt**. The danger boundary must not widen in `auto` mode.

### Testing autonomy resolution

```bash
tmp="$(mktemp -d)"; mkdir -p "$tmp/.bmad"
echo '{"orchestrator":{"engine":"claude","model":"haiku"},"roles":{}}' > "$tmp/.bmad/team.json"
( cd "$tmp" && bash "$OLDPWD/bmad-run/scripts/resolve_autonomy.sh" auto )
cat "$tmp/.bmad/autonomy"   # -> auto
cat "$tmp/.bmad/layout"     # -> horizontal (backward-compatible default)
rm -rf "$tmp"
```

Also cover order-independent orientation parsing when changing invocation logic:

```bash
( cd "$tmp" && bash "$OLDPWD/bmad-run/scripts/resolve_autonomy.sh" vertical auto )
cat "$tmp/.bmad/layout"     # -> vertical
```

### Testing model flags (incl. grok)

```bash
bash bmad-run/scripts/model_flags.sh grok grok-4.6 xhigh
# -> --model 'grok-4.6' --effort xhigh
bash bmad-run/scripts/model_flags.sh grok grok-4.6 max 2>/dev/null
# -> --model 'grok-4.6' --effort xhigh   (max clamps)
bash bmad-run/scripts/model_flags.sh codex gpt-5.6-sol high
# -> --model 'gpt-5.6-sol' -c 'model_reasoning_effort="high"'
```

### Testing the installer

```bash
tmp="$(mktemp -d)"
( cd "$tmp" && bash "$OLDPWD/bmad-run/install.sh" --target claude )
ls "$tmp/.claude/skills/bmad-run"   # SKILL.md, references/, scripts/ (no events_probe.sh)
( cd "$tmp" && bash "$OLDPWD/bmad-run/install.sh" --target grok )
ls "$tmp/.grok/skills/bmad-run"     # same layout under .grok/skills
( cd "$tmp" && bash "$OLDPWD/bmad-run/install.sh" --target codex )
ls "$tmp/.agents/skills/bmad-run"   # Codex repo-scope skill location
rm -rf "$tmp"
```

## Conventions

- **Helper scripts, not inline loops.** The orchestrator must call the helper
  scripts (`await_idle.sh`, `read_reply.sh`, …) rather than inlining cmux poll
  loops — a single helper invocation is allowlistable; a compound loop is not.
  Keep one cmux verb per command where practical.
- **`--workspace` on every surface op.** cmux reuses `surface:N` refs across
  workspaces; omitting `--workspace` fails with a misleading error. The helpers add
  it automatically — keep it that way.
- **Keep docs in sync.** `SKILL.md`, `references/orchestration.md`, and the README
  describe the same system; if you change behavior, update all three. The schemas
  (`team`, `run-state`) and their examples should validate against real output.
- **Markdown style:** wrap prose near ~80 cols to match the existing files.

## Reporting issues

Include your cmux version (`cmux version`), which engines you're using
(`claude --version` / `codex --version` / `grok version` / `agy --version`), and — if it's a turn-detection or
permission issue — the relevant lines from `~/.cmuxterm/workstream.jsonl` and
whether the session is registered in `~/.cmuxterm/claude-hook-sessions.json`.

## License

By contributing, you agree that your contributions are licensed under the
project's [MIT License](LICENSE).
