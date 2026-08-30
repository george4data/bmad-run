# bmad-run — a BMAD orchestrator over cmux

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A single installable skill that drives the **entire [BMAD Method](https://bmad-method.org)**
software-development lifecycle by coordinating several **live, interactive** CLI
agent sessions (Claude Code `claude`, OpenAI Codex CLI `codex`, Grok Build
`grok`, and Antigravity `agy`)
inside **[cmux](https://cmux.com)**.

You `cd` into a project, launch `claude`, `codex`, `grok`, or `agy`, invoke
`/bmad-run` (or `$bmad-run` in Codex), and a cheap
orchestrator model takes over: it spawns each BMAD role (Analyst, PM, Architect,
UX, ScrumMaster, Dev, Reviewer) as its own visible cmux pane, runs a multi-agent
brainstorming round-table, gates PRD/architecture/UX on your approval, and runs
the dev→review loop — all while you can watch and take over any pane.

> **Status:** supports cmux 0.64.x with `claude` (Claude Code), `codex` (OpenAI
> Codex CLI), `grok` (Grok Build TUI), and `agy` (Antigravity). Idle markers are
> TUI-version-sensitive (see [Caveats](#caveats)). Contributions welcome — see
> [CONTRIBUTING.md](CONTRIBUTING.md).

---

## Table of contents

- [The key design choice: no headless agents](#the-key-design-choice-no-headless-agents)
- [Two run modes: supervised and auto](#two-run-modes-supervised-and-auto)
- [Layout](#layout--horizontal-and-vertical-screen-orientations)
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

The orchestrator never runs `claude -p` / `codex exec` / `grok -p` / `agy -p`. Every sub-agent is a normal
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
| `/bmad-run` or `$bmad-run` (Codex) | **supervised** (default) | The orchestrator confirms the PRD / architecture / UX / readiness gates **with you** and asks at decision points. |
| `/bmad-run auto` or `$bmad-run auto` (Codex) | **auto** (unattended) | The orchestrator runs the whole pipeline on its own and **approves the BMAD gates on your behalf** (acting as your proxy — sub-agents never self-approve). It stops and escalates to you **only** for consequential, hard-to-reverse actions. |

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

## Layout — horizontal and vertical screen orientations

**One workspace == one project** (the cmux sidebar lists projects, not phases —
run multiple projects in parallel as separate workspaces). All agents are
visible split panes in the orchestrator's own workspace. Horizontal is the
backward-compatible default: the orchestrator stays left of a 3x2 agent grid.

```
Workspace: <project>
┌────────────┬───────┬─────────┬───────────┐
│ orchestr.  │ PM    │ Analyst │ Architect │
│ (you)      ├───────┼─────────┼───────────┤
│            │ UX    │ Dev     │ Reviewer  │
└────────────┴───────┴─────────┴───────────┘
```

For a portrait display, pass `vertical`; the orchestrator stays above a 2x3
agent grid:

```
┌─────────────────────────────┐
│ orchestrator (you)          │
├──────────────┬──────────────┤
│ PM           │ Analyst      │
├──────────────┼──────────────┤
│ Architect    │ UX           │
├──────────────┼──────────────┤
│ Dev          │ Reviewer     │
└──────────────┴──────────────┘
```

Orientation is independent from autonomy mode and keyword order does not matter:

```text
/bmad-run vertical
/bmad-run auto vertical
/bmad-run --layout vertical
$bmad-run vertical             # Codex
```

Each agent is a visible pane running its own live CLI; panes idle between phases
and keep their session context. `scripts/layout.sh grid "$PWD" vertical` builds
the portrait grid; omitting orientation restores `.bmad/layout` when present,
then falls back to the existing horizontal grid.
Phase subsets `brainstorm|design|dev` follow the same orientation.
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
           per story: create-story -> dev-story -> cross-provider code-review  [looped, capped]
           bmad-retrospective per epic
```

Cross-vendor dev/review (for example Claude writes and Codex/Grok/Agy reviews) gives the adversarial
review real information asymmetry: the reviewer reasons from a different model
family and never saw the dev's chain of thought. grok is preferred over agy for
review when both are installed — it still loads BMAD skills from `.claude/skills/`.

## Requirements

| Tool | Required | Notes |
|---|---|---|
| **[cmux](https://cmux.com)** | yes | The desktop app must be running; you work inside its terminals. Keep *Claude Code integration* enabled in cmux Settings (default on) — it powers instant turn detection and Feed approval cards. |
| **claude** (Claude Code) | recommended | `npm i -g @anthropic-ai/claude-code`, then `claude --version`. Needed if any role uses `engine: "claude"` (the default authoring engine). |
| **grok** (Grok Build TUI) | optional | Only if a role uses `engine: "grok"` (default reviewer when installed). Install from [Grok CLI](https://docs.x.ai/build/cli/reference), then `grok login`. |
| **agy** (Antigravity) | optional | Only if a role uses `engine: "agy"` (reviewer fallback when grok isn't installed). |
| **codex** (OpenAI Codex CLI) | optional | Only if a role uses `engine: "codex"`. Install the [Codex CLI](https://learn.chatgpt.com/docs/developer-commands?surface=cli), verify `codex --version`, then run `codex login`. |
| **node / npx** | yes | For `npx bmad-method install`. |
| **python3** | yes | Used by the helper scripts (preinstalled on macOS). |

Cross-vendor dev/review needs two different engines (typically `claude` + `grok`).

## Install

**Clone this repo OUTSIDE the project you want to orchestrate, then `cd` into that
project and run the installer by its full path.** The installer reads from where
the script lives and writes to your **current directory** — so the clone location
and the install target are two different places, and cwd is what picks the target.

```bash
# 1. Clone somewhere neutral — NOT inside your project
git clone https://github.com/george4data/bmad-run.git ~/tools/bmad-run

# 2. cd into the project you want to orchestrate
cd /path/to/your-project

# 3. Install FROM there, calling the script by path
bash ~/tools/bmad-run/bmad-run/install.sh                # auto-detect all four CLIs
bash ~/tools/bmad-run/bmad-run/install.sh --global       # user scope, all projects
bash ~/tools/bmad-run/bmad-run/install.sh --target grok  # force Grok only
bash ~/tools/bmad-run/bmad-run/install.sh --target codex # force Codex only
bash ~/tools/bmad-run/bmad-run/install.sh --target all   # force all four
```

Note the doubled path segment — `~/tools/bmad-run/` is the repo, and the skill
itself lives in `bmad-run/` inside it, so `install.sh` sits two levels down.

> ⚠️ **Don't clone into your project.** The installer copies the skill into
> `./.claude/skills/`, `./.agents/skills/`, `./.grok/skills/`, and/or
> `./.agy/skills/` relative to your cwd; a clone
> sitting inside the project adds a nested git repo and a duplicate copy of the
> whole source tree to it. Keep the clone in `~/tools`, `~/src`, or anywhere else
> outside — one clone serves every project you install into.

> ⚠️ **cwd selects the project**, not the clone. Running `install.sh` while sitting
> in the cloned repo installs the skill *into the clone*, which does nothing for
> your project. A project-scope install also writes the cmux auto-approval hook +
> allow/ask/deny lists into that project's `.claude/settings.local.json`. After
> install (or whenever preflight says settings changed), open `/hooks` once inside
> the claude or grok session — or restart the CLI — so the hook loads. A grok
> orchestrator also needs `/hooks-trust` the first time in that project.

**Updating later:** `git pull` in the clone, then re-run step 3 in each project
(the installer replaces the installed skill in place). Note that this refreshes the
*skill*, never a project's `.bmad/team.json` — see
[Upgrading a project created before effort support](#upgrading-a-project-created-before-effort-support).

## Setup & first run

```
ONE TIME      install cmux, one or more of claude/codex/grok/agy, node
              git clone bmad-run  →  ~/tools/bmad-run   (outside any project)
PER PROJECT   cd <project>  →  bash ~/tools/bmad-run/bmad-run/install.sh
                            →  npx bmad-method install  →  (edit .bmad/team.json)
PER RUN       cmux <project>  →  launch a supported CLI  →  /bmad-run or $bmad-run
```

Every per-project step runs with **your project as cwd** — the clone is only ever
referenced by path.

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
   claude                 # or: codex --no-alt-screen, grok, agy
   ```
3. **Start the run:**
   ```
   /bmad-run          # supervised
   /bmad-run auto     # unattended (see "auto" mode above)
   /bmad-run vertical # supervised, portrait pane layout
   /bmad-run auto vertical # unattended, portrait pane layout
   $bmad-run           # Codex supervised
   $bmad-run auto      # Codex unattended
   $bmad-run vertical  # Codex supervised, portrait pane layout
   ```

First-run sequence the orchestrator performs:

1. **Preflight** — checks cmux, engines, BMAD install, and hook liveness; writes
   the auto-approval hook/allowlist if missing. Fix any ✗ items it reports.
2. **Team config** — if `.bmad/team.json` is missing, a default is scaffolded and
   shown; confirm or edit it.
3. **Invocation options** — resolves `supervised` vs `auto` and the persisted
   `horizontal` vs `vertical` screen orientation.
4. **Layout** — builds the selected 3x2 landscape or 2x3 portrait agent grid,
   each pane running a live CLI with its persona loaded.
5. **Greenfield vs brownfield** — detected from existing artifacts; you can override.
6. The run begins: brainstorm round-table → PRD → architecture → stories → dev→review loop.

## Configure roles — `.bmad/team.json`

Maps each role to a CLI engine + model + **reasoning effort**. `/bmad-run`
scaffolds a default if it's missing (full schema + a self-documenting
`_model_reference` block in
[`bmad-run/references/team.schema.json`](bmad-run/references/team.schema.json)).
Keep the **orchestrator** cheap and low-effort — it only routes.

`model` and `effort` are applied at launch when each role's CLI is spawned.
Claude/Grok/Agy use `--model` / `--effort`; Codex uses `--model` plus
`-c model_reasoning_effort=...`:

- **claude roles** — any pinned ID (`claude-opus-5`, `claude-sonnet-5`,
  `claude-haiku-4-5`, `claude-fable-5`, …) or alias (`opus`/`sonnet`/`haiku`/
  `fable`/`opusplan`/`default`). Append `[1m]` for the 1M-context variant:
  `"claude-opus-5[1m]"`. Effort: `low|medium|high|xhigh|max`.
- **grok roles** — any ID from `grok models` (currently `grok-4.6`, `grok-4.5`).
  Effort: `low|medium|high|xhigh` (`max` clamps to `xhigh`). Native YOLO flag is
  `--always-approve`; `--sandbox` needs a profile (`read-only` for a reviewer).
  Spawn prefixes `GROK_DEFAULT_SELECTED_PERMISSION=allow_once` so permission
  cards default to allow-once, not "Always allow on all sessions".
- **agy roles** — any ID from `agy models` (e.g. `gemini-3.6-flash-high`,
  `gemini-3.1-pro-high`, `claude-opus-4-6-thinking`). agy bakes effort into the
  Gemini slug, so `"model": "gemini-3.6-flash"` + `"effort": "high"` resolves to
  `gemini-3.6-flash-high`. Effort: `low|medium|high` (higher clamps to `high`).
  `picker_index` is deprecated — agy has a real `--model` now.
- **codex roles** — use the live catalog from `codex debug models --bundled`.
  The scaffold uses `gpt-5.6-sol` for primary authoring, `gpt-5.6-terra` for
  balanced roles, and `gpt-5.6-luna` for routing. Effort is model-specific
  (`low|medium|high|xhigh|max|ultra` in the current 5.6 catalog). Skills live
  under `.agents/skills/` and explicit invocations use `$skill-name`. Preflight
  non-destructively links missing BMAD skills from the existing provider skill
  tree; Codex-native entries are never replaced. Author
  roles run `workspace-write`/`on-request`; reviewers run `read-only`/`never`.
- **Omit `model`/`effort`** to use that CLI's defaults.

**Effort is the main quality dial** — it matters more per-role than model tier.
`init_team.sh` ships two profiles:

| Role | `init_team.sh` (balanced) | `init_team.sh --max` | Why |
|---|---|---|---|
| architect | `claude-opus-5` + **xhigh** | same | one-shot decisions everything downstream inherits |
| dev | `claude-opus-5` + **high** | same | many turns per story; xhigh is slow/costly there |
| pm | `claude-opus-5` + high | same | PRD quality gates the whole run |
| analyst | `claude-sonnet-5` + medium | `claude-opus-5` + high | elicitation is dialogue-bound — most turns ask, not reason |
| ux | `claude-sonnet-5` + medium | `grok-4.6` + **xhigh** (if grok installed) | max spends here because the UX spec is built from, not just discussed; grok is a different vendor from Dev |
| scrummaster | `claude-sonnet-5` + medium | `claude-sonnet-5` + high | runs `bmad-create-story`, which writes the context Dev implements from — never the place to save money |
| reviewer | `grok-4.6` (grok) if installed, else `gemini-3.6-flash-high` (agy) | same | adversarial read, different vendor |
| orchestrator | `claude-haiku-4-5` (or `grok-4.5` if no claude) | same | routing only, in both profiles |

Pick `--max` when the domain is unfamiliar or the UX *is* the product; balanced
otherwise. Neither profile makes the scrummaster cheap: despite the name, it
authors story context rather than just tracking status.

To scaffold Codex as the authoring engine explicitly:

```bash
bash <skill-dir>/scripts/init_team.sh --engine codex       # balanced
bash <skill-dir>/scripts/init_team.sh --max --engine codex # maximum
```

Example — this is what `init_team.sh --max` scaffolds when claude and grok are
installed (the balanced profile differs only in the analyst/ux/scrummaster rows
above; balanced keeps UX on Sonnet):

```json
{
  "orchestrator": { "engine": "claude", "model": "claude-haiku-4-5", "switch_model_in_session": true },
  "roles": {
    "analyst":     { "engine": "claude", "model": "claude-opus-5",   "effort": "high",   "persona_skill": "bmad-agent-analyst" },
    "pm":          { "engine": "claude", "model": "claude-opus-5",   "effort": "high",   "persona_skill": "bmad-agent-pm" },
    "architect":   { "engine": "claude", "model": "claude-opus-5",   "effort": "xhigh",  "persona_skill": "bmad-agent-architect" },
    "ux":          { "engine": "grok",   "model": "grok-4.6",        "effort": "xhigh",  "persona_skill": "bmad-agent-ux-designer" },
    "scrummaster": { "engine": "claude", "model": "claude-sonnet-5", "effort": "high",   "persona_skill": "bmad-agent-dev" },
    "dev":         { "engine": "claude", "model": "claude-opus-5",   "effort": "high",   "persona_skill": "bmad-agent-dev" },
    "reviewer":    { "engine": "grok",   "model": "grok-4.6", "effort": "high",
                     "launch_flags": ["--sandbox", "read-only", "--always-approve"], "yolo": true }
  },
  "max_review_cycles": 3,
  "autonomy": { "mode": "supervised", "gate_policy": "orchestrator_approves",
                "max_autonomous_minutes": 120, "max_total_review_cycles": 20 }
}
```

Check a config before a run — preflight does this automatically, and a bad model
ID does **not** fail a launch (the CLI boots on something else), so this is worth
running after any edit:

```bash
bash bmad-run/scripts/check_models.sh .bmad/team.json
```

### Upgrading a project created before effort support

`init_team.sh` never overwrites an existing `.bmad/team.json`, so **installing a
newer bmad-run does not upgrade a project's team config** — an older file keeps
working, silently running every role at its model's default depth. A pre-effort
config is still *valid* (aliases resolve, nothing errors), which is exactly why
`check_models.sh` calls it out as `LEGACY CONFIG` rather than letting it pass.

```bash
mv .bmad/team.json .bmad/team.json.bak
bash <skill-dir>/scripts/init_team.sh --max      # or omit --max for balanced
```

Then re-apply any local edits from the `.bak` (autonomy budgets, `max_review_cycles`,
custom `launch_flags`). Signs you're on a legacy config: no `effort` key on any
role, bare aliases like `"model": "opus"`, or a reviewer with `picker_index`.

The grok (and agy) reviewer defaults to sandboxed + skip-permissions: it only
reads code and writes findings, and neither has cmux hook/Feed integration, so
this avoids babysitting its prompts. Remove `launch_flags`/`yolo` to make it
prompt instead. grok still loads BMAD skills from `.claude/skills/`, so send
`bmad-code-review` as a skill name; agy cannot resolve those skills — inline
the review brief instead.

## Safety model

There are **two distinct permission layers** (see [SKILL §0.6](bmad-run/SKILL.md) and §5):

- **Layer A — a sub-agent's own prompts** (the Dev's `claude` asks to edit a file).
  Governed by the project's `.claude/settings.local.json` allow/ask/deny lists,
  which `install.sh` / preflight write for Claude/Grok. Codex uses its workspace
  sandbox plus `.codex/hooks.json` (`PermissionRequest` allows safe bmad-run
  mechanics; `PreToolUse` hard-denies destructive commands):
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
  launch a supported orchestrator and invoke `/bmad-run` (or `$bmad-run` in
  Codex) again — it reconnects to surviving panes and
  picks up at the recorded phase. The autonomy mode is persisted too, so a resumed
  `auto` run stays `auto`.
- After a cmux **app** restart, relaunch agent panes fresh (type `claude`,
  `codex --no-alt-screen`, `grok`, or `agy`) so hook wiring is restored; preflight warns about unhooked
  sessions.
- **Take over any pane at any time** — they're real terminals. If you start typing
  in a pane, the orchestrator detects it and stays out of your way.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Preflight: "BMAD not detected" | Run `npx bmad-method install` in the project. |
| Preflight: "session is NOT hook-registered" | Exit the pane's `claude` and retype `claude` (fresh launch through the wrapper). |
| `invalid_params: Surface is not a terminal` | A surface op was issued without `--workspace` — almost never a real type error. The helper scripts add it automatically; use them. |
| Orchestrator stalls on its own permission prompts | Open `/hooks` once (or restart the CLI) so the auto-approval hook loads; Codex project hooks must also be trusted there. Rerun preflight. |
| A pane sits at a permission prompt forever | Answer it in the pane or via the Feed card — or let the orchestrator's await→answer loop reach it. |
| Agent pane shows a bare shell prompt | The agent crashed/exited — the orchestrator respawns it; manually, retype the engine command in that pane. |
| Reviewer (agy) ignores BMAD skills | agy may not resolve `bmad-*` skills — the orchestrator inlines review instructions in the relay prompt; nothing to fix manually. grok reviewers do resolve BMAD skills (they scan `.claude/skills/`). |

## Repository layout

```
.                                # the CLONE (keep it outside your projects)
├── README.md                    # you are here
├── LICENSE                      # MIT
├── CONTRIBUTING.md              # dev setup, how to test the scripts
├── bmad-run/                    # the installable skill (install.sh copies this)
    ├── SKILL.md                 # orchestrator brain (the prompt the CLI loads)
    ├── install.sh               # copies into .claude/.agents/.grok/.agy skills
    ├── references/
    │   ├── orchestration.md     # exact cmux command recipes (authoritative)
    │   ├── bmad-phases.md       # phase -> trigger -> artifact -> gate map
    │   ├── pause-triggers.json  # the action classes that stop an `auto` run
    │   ├── team.schema.json     # .bmad/team.json schema + example
    │   └── run-state.schema.json# resumable orchestrator state schema
    └── scripts/
        ├── preflight.sh         # env + BMAD install + model/effort check; writes hook
        ├── init_team.sh         # write default team.json (--max for Opus everywhere)
        ├── model_flags.sh       # engine-specific model/effort launch config
        ├── check_models.sh      # validate every role's model/effort before spawning
        ├── sync_codex_skills.sh # link BMAD skills into Codex's discovery tree
        ├── resolve_autonomy.sh  # persist autonomy + horizontal|vertical layout
        ├── setup_project_hooks.sh # write the allow/ask/deny lists + PreToolUse hook
        ├── approve_cmux_loops.py # the PreToolUse Layer-B guard
        ├── layout.sh            # build the agent pane grid (panes + agents + tab names)
        ├── spawn_role.sh        # create a surface + launch one interactive CLI
        ├── send_prompt.sh       # send a prompt (auto short/inline vs file + sentinel)
        ├── await_idle.sh        # turn-end: Claude events + Codex/Grok/Agy polling
        ├── read_reply.sh        # read the latest agent reply (sentinel-aware)
        └── events_probe.sh      # DEV-ONLY diagnostic; not shipped by install.sh
└── tests/
    └── regression.sh            # mocked provider/install/hook/launch regression suite
```

## Caveats

- Idle-marker heuristics in `await_idle.sh` are TUI-version-sensitive; if a CLI's
  status text changes, update the markers there. Hooks (the preferred path)
  insulate you from most of this. grok's live busy chrome is `Waiting for
  response…` / `Esc:cancel` (the composer box stays visible during a turn).
- BMAD skill/trigger names follow the v6 workflow map; if your install differs,
  ask any agent session to run `bmad-help`.
- Verified against cmux 0.64.x. Codex, agy, and grok are not in cmux's Claude-wrapper
  hook matrix, so those roles run on screen-polling and answer their own prompts
  in the TUI. grok still reads `.claude/settings.local.json` (permissions +
  PreToolUse) and scans `.claude/skills/` for BMAD personas.

## Contributing

Issues and PRs welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for how to test the
helper scripts and the permission guard locally.

## License

[MIT](LICENSE) © 2026 George Pulinattu.
