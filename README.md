# bmad-run

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A skill that runs the [BMAD Method](https://github.com/bmad-code-org/BMAD-METHOD)
from idea to reviewed code with several live CLI agents: Claude Code, Codex, Grok
Build and Antigravity. Each agent works in its own visible
[cmux](https://cmux.com) pane. You can watch, type into, or take over any of them.

## Which branch

| Your project uses | Use branch |
|---|---|
| BMAD 6.12 or later 6.x | `v6` |
| BMAD 7.x | `v7` |

`check` tells you when the branch and the project do not match. bmad-run never
migrates a project from one version to the other.

## How it works

You start one CLI as the coordinator and run `/bmad-run`. A script does the
routine work, so the coordinator spends tokens only on decisions:

1. **Independent views.** Analyst, product manager and architect each answer
   your idea without seeing the others, on different vendors when possible. One
   of them then settles only the points where they disagree.
2. **Documents.** PRD, UX and architecture, each with your approval.
3. **Schedule.** The product manager ranks the stories. The architect turns them
   into a graph: what each one needs, which files it changes, and which pod takes
   it. A pod is one builder and one reviewer that own an area, such as backend or
   UI. A script checks the graph, and you approve it.
4. **Stories.** For each story: build in a fresh session, review by another
   vendor, fix, check the fixes, done.

When a story is blocked, it goes to another vendor or a higher effort. The same
attempt is never repeated. The failed work stays on its own branch, and only the
stories that need the blocked one wait for it.

Pods can work at the same time, each in its own copy of the project. A finished
story is first joined with the others and tested there, one at a time, so the
shared branch never breaks. One lane is the default; choose more when you
approve the schedule.

`.bmad/schedule.md` shows the graph, the pods, the longest chain and how much a
second or third lane would save. Open it with `cmux markdown open`; it follows
the run.

Agents hand over to each other on cmux events, not on a timer. When a builder
stops, its result is read from a file and the reviewer, whose pane is already
open, gets the work at once. The coordinator is woken only for a decision. A
check every few seconds is the safety net for a lost event or a CLI without
hooks.

## Requirements

- macOS with cmux 0.65 or later, `git`, `python3` 3.8+, and
  [`uv`](https://docs.astral.sh/uv/)
- At least one signed-in agent CLI. Two vendors make the review worth more
- BMAD installed in the project for every CLI you use

## Install

```bash
git clone -b v6 https://github.com/george4data/bmad-run.git ~/bmad-run   # or -b v7
cd your-project
bash ~/bmad-run/bmad-run/install.sh          # every CLI found, this project
```

`--target claude|codex|grok|agy|all` picks one CLI, and `--global` installs for
all projects.

## Use

Start your CLI inside cmux, in the project:

```
/bmad-run                    ask me at every gate
/bmad-run auto               approve documents and stories for me
/bmad-run auto vertical      for a portrait screen
```

In Codex, write `$bmad-run`. Running it again continues where it stopped.

Open each CLI once in a new project yourself. Its "Trust this folder?" question
is yours to answer, and bmad-run will not answer it.

Roles, models and fallbacks are in `.bmad/team.json`; see
[team.md](bmad-run/references/team.md).

## Safety

- **No hidden agents.** Nothing runs with `claude -p`, `codex exec` or similar.
- **Only you approve** deploys, publishing, pushes, remote database changes,
  secrets, spending and destructive commands, in both modes. The list is in
  [pause-triggers.json](bmad-run/references/pause-triggers.json).
- Permission dialogs are answered for one time only, never "always allow".
- Passwords, sign-ins and trust questions are left to you.
- Work happens on a local branch. bmad-run never pushes.
- A review does not count if the reviewer changed the code.
- Your uncommitted files are never touched. The run stops and names them.

Installing merges permission rules and a hook into `.claude/settings.local.json`,
`.codex/hooks.json`, `.codex/rules/bmad-run.rules` and `.grok/hooks/`. Your own entries stay.

## Files in your project

Everything is under `.bmad/`, hidden from git through `.git/info/exclude`:
`run.json` (state), `team.json`, `prompts/`, `replies/`, and logs of messages,
approvals and permission answers. Delete the folder to start over.

## Known limits

- Grok's events and dialogs are covered by the screen fallback but were not
  tested with a signed-in Grok.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Licensed under [MIT](LICENSE).
