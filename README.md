# bmad-run — BMAD orchestrator over cmux

A single installable skill that drives the **entire BMAD Method** development
lifecycle by coordinating several **live, interactive** CLI agent sessions
(Claude Code `claude` and Antigravity `agy`) inside **cmux**.

You `cd` into a project, launch `claude` or `agy`, type `/bmad-run`, and a cheap
orchestrator model takes over: it spawns each BMAD role (Analyst, PM, Architect,
UX, Dev, Reviewer) as its own visible cmux pane, runs a multi-agent brainstorming
round-table, gates PRD/architecture/UX on your approval, and runs the
dev→review loop — all while you can watch and take over any pane.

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
session it *talks to*. Everything stays visible and steerable.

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

Each agent is a visible pane running its own live CLI; panes idle between
phases and keep their session context. `scripts/layout.sh grid` builds the whole
grid once per project (phase subsets `brainstorm|design|dev` exist for partial
runs). The cmux hierarchy is
`Window → Workspace(sidebar tab) → Pane(split) → Surface(in-pane tab)`.

## What it orchestrates

```
Analysis   brainstorm round-table (Analyst+PM+Architect, you steer) -> brainstorming-report.md
Planning   bmad-prd            -> prd.md                 [approval gate]
           bmad-ux             -> DESIGN.md/EXPERIENCE.md [approval gate, if UX matters]
Solution   bmad-create-architecture -> architecture.md   [approval gate]
           bmad-create-epics-and-stories -> stories
           bmad-check-implementation-readiness            [gate if not PASS]
Implement  bmad-sprint-planning -> sprint-status.yaml
           per story: create-story -> dev-story (claude) -> code-review (agy)  [looped, capped]
           bmad-retrospective per epic
```

Cross-vendor dev/review (claude writes, agy reviews) gives the adversarial review
real information asymmetry.

## Install

> Step-by-step setup guide (prerequisites → first run → troubleshooting):
> **[INSTALL_SETUP.md](INSTALL_SETUP.md)**

```bash
./install.sh                 # auto-detect claude/agy, project scope (./.claude/skills, ./.agy/skills)
./install.sh --global        # user scope (~/.claude/skills, ~/.agy/skills)
./install.sh --target both    # force both CLIs
```

Then in your project:

```bash
npx bmad-method install       # if BMAD isn't installed yet
claude                        # or: agy
/bmad-run
```

## Configure roles — `.bmad/team.json`

Maps each role to a CLI engine + model. `/bmad-run` scaffolds a default if it's
missing (full schema + a self-documenting `_model_reference` block in
`references/team.schema.json`). The orchestrator itself runs on whatever
`orchestrator` specifies — keep it cheap (Gemini Flash or Haiku); it only routes.

Model selection differs per engine (full reference in
`references/team.schema.json`):

- **claude roles:** use an **alias** — `opus`, `sonnet`, `haiku`, `opusplan`,
  `default`. Aliases switch reliably via the `/model` slash command; pinned IDs
  may not.
- **agy roles:** agy has **no model flag/slug** — `/model` only opens a picker.
  Set `picker_index` (1-based position in agy's picker, top = 1); the `model`
  string is just the human-readable label for documentation.
- **Omit `model`** to use that CLI's default (no `/model` is sent).

Example (this is also what `init_team.sh` scaffolds):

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
    "reviewer":    { "engine": "agy",    "model": "Gemini 3.5 Flash (Medium)", "picker_index": 1 }
  },
  "max_review_cycles": 3
}
```

## Files

```
bmad-run/
├── SKILL.md                      # orchestrator brain (the prompt the CLI loads)
├── install.sh
├── README.md
├── references/
│   ├── orchestration.md          # exact cmux command recipes (authoritative)
│   ├── bmad-phases.md            # phase -> trigger -> artifact -> gate map
│   ├── team.schema.json          # .bmad/team.json schema + example
│   └── run-state.schema.json     # resumable orchestrator state schema
└── scripts/
    ├── preflight.sh              # env + BMAD install check
    ├── init_team.sh              # write default team.json
    ├── layout.sh                 # build a phase workspace (panes + agents + tab names)
    ├── spawn_role.sh             # create surface + launch interactive CLI
    ├── send_prompt.sh            # send prompt (auto short/inline vs file)
    ├── await_idle.sh             # turn-end detect: events + polling fallback
    └── read_reply.sh             # read latest agent reply
```

## Safety & resumption

- Permission prompts: orchestrator auto-approves reads/edits/tests/git-in-tree;
  escalates `rm -rf`, force-push, out-of-tree writes, deploys, secrets, `sudo`.
- Every loop is bounded (brainstorm rounds, review cycles).
- State persists to `.bmad/run-state.json`; re-running `/bmad-run` resumes.
- Human takeover: type into any pane anytime; the orchestrator checks a pane
  isn't mid-human-conversation before injecting.

## Requirements

cmux (run inside it), a BMAD-installed project (`npx bmad-method install`), and at
least one of `claude` / `agy`. Cross-vendor dev/review needs both.

## Notes / caveats

- Idle-marker heuristics in `await_idle.sh` are version-sensitive; if a CLI's TUI
  changes its status text, update the markers there. Hooks (the preferred path)
  insulate you from most of this.
- BMAD skill/trigger names follow the v6 workflow map; if your install differs,
  ask any agent session to run `bmad-help`.
