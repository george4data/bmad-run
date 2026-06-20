# bmad-run — a BMAD orchestrator over cmux

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A single installable skill that drives the **entire [BMAD Method](https://bmad-method.org)**
software-development lifecycle by coordinating several **live, interactive** CLI
agent sessions (Claude Code `claude` and Antigravity `agy`) inside
**[cmux](https://cmux.com)**.

You `cd` into a project, launch `claude` or `agy`, type `/bmad-run`, and a cheap
orchestrator model takes over: it spawns each BMAD role (Analyst, PM, Architect,
UX, ScrumMaster, Dev, Reviewer) as its own visible cmux pane, runs a multi-agent
brainstorming round-table, gates PRD/architecture/UX on your approval, and runs
the dev→review loop — all while you can watch and take over any pane.

> **Status:** works end-to-end against cmux 0.64.x with `claude` (Claude Code) and
> `agy` (Antigravity). Idle-detection markers are TUI-version-sensitive (see
> [Caveats](#caveats)). Contributions welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).

---

## Table of contents

- [The key design choice: no headless agents](#the-key-design-choice-no-headless-agents)
- [Two run modes: supervised and auto](#two-run-modes-supervised-and-auto)
- [Layout](#layout--one-workspace-per-project-agents-as-a-pane-grid)
- [What it orchestrates](#what-it-orchestrates)
- [Requirements](#requirements)
- [Install](#install)
- [Setup & first run](#setup--first-run)
- [Configure roles — `.bmad/team.json`](#configure-roles--bmadteamjson)
- [Safety model](#safety-model)
- [Resumption & human takeover](#resumption--human-takeover)
- [Troubleshooting](#troubleshooting)
- [Repository layout](#repository-layout)
- [Caveats](#caveats)
- [Contributing](#contributing)
- [License](#license)

---

## The key design choice: no headless agents

The orchestrator never runs `claude -p` / `agy -p`. Every sub-agent is a normal
interactive TUI session. The orchestrator drives them purely through cmux:

- types prompts with `cmux send` + `cmux send-key`
- reads replies with `cmux read-screen`
- detects "turn finished" with cmux **hooks/events** (preferred) and
  **screen polling** (fallback) — whichever fires first
- answers each agent's own permission prompts itself (no YOLO by default),
  auto-approving safe actions and escalating risky ones to you

So there is exactly one reasoning loop (the orchestrator). Every other agent is a
session it *talks to*. Everything stays visible and steerable — the terminal
screen is the message bus.

## Two run modes: supervised and auto

| Invocation | Mode | Behavior |
|---|---|---|
| `/bmad-run` | **supervised** (default) | The orchestrator confirms the PRD / architecture / UX / readiness gates **with you** and asks at decision points. |
| `/bmad-run auto` | **auto** (unattended) | The orchestrator runs the whole pipeline on its own and **approves the BMAD gates on your behalf** (acting as your proxy — sub-agents never self-approve). It stops and escalates to you **only** for consequential, hard-to-reverse actions. |

In `auto` mode the **only** things that pause the run and ask the real you are the
action classes in [`bmad-run/references/pause-triggers.json`](bmad-run/references/pause-triggers.json):

1. **cloud/infra mutation** — `terraform`/`pulumi`/`kubectl`/`helm`/`firebase deploy`/`vercel`/`aws`/`gcloud`/`az`/`cdk`…
2. **remote DB migration** — schema/data migrations against a non-local host
3. **publish / push** — `git push`, `npm publish`, `docker push`, `gh release`, registry uploads
4. **secrets / spend** — reading real secret stores; creating billable resources / paid external calls
5. **destructive filesystem** — `rm -rf`, writes outside the project tree, branch deletes, `sudo`

Everything else — spawning roles, sending prompts, advancing phases, the dev→review
loop, retrospectives — runs without interrupting you. Auto runs are bounded by
budgets (`max_autonomous_minutes`, `max_total_review_cycles`) and post a periodic
heartbeat so the run stays observable without being interactive. See
[SKILL §0.6](bmad-run/SKILL.md#06-autonomy-mode--bmad-run-supervised-vs-bmad-run-auto)
for the full contract.

## Layout — one workspace per project, agents as a pane grid

**One workspace == one project** (the cmux sidebar lists projects, not phases —
run multiple projects in parallel as separate workspaces). All agents are
visible split panes in the orchestrator's own workspace, laid out as a 3×2 grid:

```
Workspace: <project>
┌────────────┬───────┬─────────┬───────────┐
│ orchestr.  │ PM    │ Analyst │ Architect │
│ (you)      ├───────┼─────────┼───────────┤
│            │ UX    │ Dev     │ Reviewer  │
└────────────┴───────┴─────────┴───────────┘
```

Each agent is a visible pane running its own live CLI; panes idle between phases
and keep their session context. `scripts/layout.sh grid` builds the whole grid
once per project (phase subsets `brainstorm|design|dev` exist for partial runs).
The cmux hierarchy is `Window → Workspace(sidebar tab) → Pane(split) → Surface(in-pane tab)`.

## What it orchestrates

```
Analysis   brainstorm round-table (Analyst+PM+Architect, you steer) -> brainstorming-report.md
Planning   bmad-prd                       -> prd.md                  [approval gate]
           bmad-create-ux-design          -> DESIGN.md/EXPERIENCE.md [approval gate, if UX matters]
Solution   bmad-create-architecture       -> architecture.md         [approval gate]
           bmad-create-epics-and-stories  -> epics/stories
           bmad-check-implementation-readiness                       [gate if not PASS]
Implement  bmad-sprint-planning           -> sprint-status.yaml
           per story: create-story -> dev-story (claude) -> code-review (agy)  [looped, capped]
           bmad-retrospective per epic
```

Cross-vendor dev/review (claude writes, agy reviews) gives the adversarial review
real information asymmetry: the reviewer reasons from a different model family and
never saw the dev's chain of thought.

## Requirements

| Tool | Required | Notes |
|---|---|---|
| **[cmux](https://cmux.com)** | yes | The desktop app must be running; you work inside its terminals. Keep *Claude Code integration* enabled in cmux Settings (default on) — it powers instant turn detection and Feed approval cards. |
| **claude** (Claude Code) | yes | `npm i -g @anthropic-ai/claude-code`, then `claude --version`. |
| **agy** (Antigravity) | optional | Only if a role uses `engine: "agy"` (default: the code reviewer). |
| **node / npx** | yes | For `npx bmad-method install`. |
| **python3** | yes | Used by the helper scripts (preinstalled on macOS). |

Cross-vendor dev/review needs both `claude` and `agy`.

## Install

Clone this repo, then run the installer from the skill directory:

```bash
git clone https://github.com/george4data/bmad-run.git
cd bmad-run/bmad-run

./install.sh                  # auto-detect claude/agy; project scope (./.claude/skills, ./.agy/skills)
./install.sh --global         # user scope (~/.claude/skills, ~/.agy/skills) — once, for all projects
./install.sh --target both    # force both CLIs
```

> ⚠️ Run `./install.sh` **from the project you want to orchestrate** (or pass
> `--global`). A project-scope install also writes the cmux auto-approval hook +
> allow/ask/deny lists into that project's `.claude/settings.local.json`. After
> install (or whenever preflight says settings changed), open `/hooks` once inside
> the claude session — or restart the CLI — so the hook loads.

## Setup & first run

```
ONE TIME      install cmux, claude, (agy), node
PER PROJECT   ./install.sh  →  npx bmad-method install  →  (edit .bmad/team.json)
PER RUN       cmux <project>  →  claude  →  /bmad-run    (or /bmad-run auto)
```

1. **Install the BMAD framework** in your project (creates `.bmad/` and the
   `bmad-*` skills the orchestrator drives):
   ```bash
   cd /path/to/your-project
   npx bmad-method install
   ```
2. **Open the project in cmux** and launch the orchestrator fresh by typing it in
   the pane (this routes it through cmux's wrapper → event-driven turn detection):
   ```bash
   cmux /path/to/your-project
   # then, in that workspace's terminal:
   claude
   ```
3. **Start the run:**
   ```
   /bmad-run          # supervised
   /bmad-run auto     # unattended (see "auto" mode above)
   ```

First-run sequence the orchestrator performs:

1. **Preflight** — checks cmux, engines, BMAD install, and hook liveness; writes
   the auto-approval hook/allowlist if missing. Fix any ✗ items it reports.
2. **Team config** — if `.bmad/team.json` is missing, a default is scaffolded and
   shown; confirm or edit it.
3. **Autonomy** — resolves `supervised` vs `auto`; in `auto` it prints a one-time
   banner and confirms once before running unattended.
4. **Layout** — builds the 3×2 grid of agent panes beside itself, each a live CLI
   with its persona loaded.
5. **Greenfield vs brownfield** — detected from existing artifacts; you can override.
6. The run begins: brainstorm round-table → PRD → architecture → stories → dev→review loop.

## Configure roles — `.bmad/team.json`

Maps each role to a CLI engine + model. `/bmad-run` scaffolds a default if it's
missing (full schema + a self-documenting `_model_reference` block in
[`bmad-run/references/team.schema.json`](bmad-run/references/team.schema.json)).
Keep the **orchestrator** cheap (Gemini Flash or Haiku) — it only routes.

Model selection differs per engine:

- **claude roles** — use an **alias** (`opus` / `sonnet` / `haiku` / `opusplan` /
  `default`); aliases switch reliably via `/model`, pinned IDs may not. Pinned IDs
  (`claude-opus-4-8`, `claude-sonnet-4-6`, `claude-haiku-4-5`, …) are also accepted
  and are stable/reproducible.
- **agy roles** — agy has **no model flag**; `/model` opens a picker. Set
  `picker_index` (1-based, top = 1); the `model` string is just a documentation label.
- **Omit `model`** to use that CLI's default (no `/model` is sent).

Example (this is what `init_team.sh` scaffolds):

```json
{
  "orchestrator": { "engine": "claude", "model": "haiku", "switch_model_in_session": true },
  "roles": {
    "analyst":     { "engine": "claude", "model": "sonnet", "persona_skill": "bmad-agent-analyst" },
    "pm":          { "engine": "claude", "model": "sonnet", "persona_skill": "bmad-agent-pm" },
    "architect":   { "engine": "claude", "model": "opus",   "persona_skill": "bmad-agent-architect" },
    "ux":          { "engine": "claude", "model": "sonnet", "persona_skill": "bmad-agent-ux-designer" },
    "scrummaster": { "engine": "claude", "model": "haiku",  "persona_skill": "bmad-agent-dev" },
    "dev":         { "engine": "claude", "model": "opus",   "persona_skill": "bmad-agent-dev" },
    "reviewer":    { "engine": "agy",    "model": "Gemini 3.5 Flash (Medium)", "picker_index": 1,
                     "launch_flags": ["--sandbox", "--dangerously-skip-permissions"], "yolo": true }
  },
  "max_review_cycles": 3,
  "autonomy": { "mode": "supervised", "gate_policy": "orchestrator_approves",
                "max_autonomous_minutes": 120, "max_total_review_cycles": 20 }
}
```

The agy reviewer defaults to sandboxed + skip-permissions: it only reads code and
writes findings, and agy has no cmux hook/Feed integration, so this avoids
babysitting its prompts. Remove `launch_flags`/`yolo` to make it prompt instead.

## Safety model

There are **two distinct permission layers** (see [SKILL §0.6](bmad-run/SKILL.md) and §5):

- **Layer A — a sub-agent's own prompts** (the Dev's `claude` asks to edit a file).
  Governed by the project's `.claude/settings.local.json` allow/ask/deny lists,
  which `install.sh` / preflight write:
  - **allow** — cmux control, the bmad-run helper scripts, safe in-tree git/test/lint/build.
  - **ask** — git push/reset/checkout/branch + every [pause-triggers](bmad-run/references/pause-triggers.json)
    class (deploys, publishes, secrets, remote migrations) — these always prompt.
  - **deny** — `sudo`, `rm -rf`, force-push: nothing can approve these in-session.
- **Layer B — the orchestrator's own loop.** A `PreToolUse` hook
  ([`approve_cmux_loops.py`](bmad-run/scripts/approve_cmux_loops.py)) auto-approves
  the orchestrator's own cmux control / helper-script invocations (including the
  compound poll loops an allow-list can't match), while refusing anything dangerous
  — even when a dangerous token is smuggled through a command substitution or a
  trusted helper-script argument. `auto` mode widens what runs *unattended* but
  **never** widens this danger boundary.

Every loop is bounded (brainstorm rounds, per-story and run-wide review cycles,
the auto-mode wall-clock budget).

## Resumption & human takeover

- State persists in `.bmad/run-state.json` after every phase (schema:
  [`run-state.schema.json`](bmad-run/references/run-state.schema.json)). To resume
  after a crash, a cmux restart, or closing the laptop: reopen the workspace,
  launch `claude`, and run `/bmad-run` again — it reconnects to surviving panes and
  picks up at the recorded phase. The autonomy mode is persisted too, so a resumed
  `auto` run stays `auto`.
- After a cmux **app** restart, relaunch agent panes fresh (type `claude` / `agy`
  in them) so hook wiring is restored; preflight warns about unhooked sessions.
- **Take over any pane at any time** — they're real terminals. If you start typing
  in a pane, the orchestrator detects it and stays out of your way.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Preflight: "BMAD not detected" | Run `npx bmad-method install` in the project. |
| Preflight: "session is NOT hook-registered" | Exit the pane's `claude` and retype `claude` (fresh launch through the wrapper). |
| `invalid_params: Surface is not a terminal` | A surface op was issued without `--workspace` — almost never a real type error. The helper scripts add it automatically; use them. |
| Orchestrator stalls on its own permission prompts | Open `/hooks` once (or restart the CLI) so the auto-approval hook loads; rerun preflight. |
| A pane sits at a permission prompt forever | Answer it in the pane or via the Feed card — or let the orchestrator's await→answer loop reach it. |
| Agent pane shows a bare shell prompt | The agent crashed/exited — the orchestrator respawns it; manually, retype the engine command in that pane. |
| Reviewer (agy) ignores BMAD skills | agy may not resolve `bmad-*` skills — the orchestrator inlines review instructions in the relay prompt; nothing to fix manually. |

## Repository layout

```
.                                # project root (this repo)
├── README.md                    # you are here
├── LICENSE                      # MIT
├── CONTRIBUTING.md              # dev setup, how to test the scripts
└── bmad-run/                    # the installable skill (install.sh copies this)
    ├── SKILL.md                 # orchestrator brain (the prompt the CLI loads)
    ├── install.sh               # installs the skill into claude/agy skill dirs
    ├── references/
    │   ├── orchestration.md     # exact cmux command recipes (authoritative)
    │   ├── bmad-phases.md       # phase -> trigger -> artifact -> gate map
    │   ├── pause-triggers.json  # the action classes that stop an `auto` run
    │   ├── team.schema.json     # .bmad/team.json schema + example
    │   └── run-state.schema.json# resumable orchestrator state schema
    └── scripts/
        ├── preflight.sh         # env + BMAD install check; writes auto-approval hook
        ├── init_team.sh         # write default team.json (incl. autonomy block)
        ├── resolve_autonomy.sh  # resolve + persist supervised|auto for the run
        ├── setup_project_hooks.sh # write the allow/ask/deny lists + PreToolUse hook
        ├── approve_cmux_loops.py # the PreToolUse Layer-B guard
        ├── layout.sh            # build the agent pane grid (panes + agents + tab names)
        ├── spawn_role.sh        # create a surface + launch one interactive CLI
        ├── send_prompt.sh       # send a prompt (auto short/inline vs file + sentinel)
        ├── await_idle.sh        # turn-end detect: events (claude) + polling (agy)
        ├── read_reply.sh        # read the latest agent reply (sentinel-aware)
        └── events_probe.sh      # DEV-ONLY diagnostic; not shipped by install.sh
```

## Caveats

- Idle-marker heuristics in `await_idle.sh` are TUI-version-sensitive; if a CLI's
  status text changes, update the markers there. Hooks (the preferred path)
  insulate you from most of this.
- BMAD skill/trigger names follow the v6 workflow map; if your install differs,
  ask any agent session to run `bmad-help`.
- Verified against cmux 0.64.x. agy/Antigravity is not in cmux's hook matrix, so
  agy roles run on screen-polling and answer their own prompts in the TUI.

## Contributing

Issues and PRs welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for how to test the
helper scripts and the permission guard locally.

## License

[MIT](LICENSE) © 2026 George Pulinattu.
