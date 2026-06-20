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

## Layout — phase groups as workspaces

To avoid clutter, agents are grouped into **phase workspaces** (cmux sidebar
tabs), not one flat pile of panes. The cmux hierarchy is
`Window → Workspace(sidebar tab) → Pane(split) → Surface(in-pane tab)`.

```
Window: <project>
├── 🧠 BRAINSTORM   panes: [PM | Analyst | Architect]
├── 🎨 DESIGN       panes: [Architect | UX]
└── ⚙️  DEV          panes: [ScrumMaster | Dev | Reviewer]
```

Each agent is a visible pane running its own live CLI. Workspaces are built
lazily (only when a phase starts) and closed when a phase finishes (DEV stays
open across all stories). Jump phases with ⌘1/⌘2/⌘3. A recurring role like
Architect gets a fresh session in each workspace; the orchestrator relays between
them. `scripts/layout.sh <brainstorm|design|dev>` builds a whole group at once.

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

### Auto-approval setup (so the orchestrator doesn't stall on prompts)

The orchestrator drives sub-agents by polling `cmux read-screen` etc. in loops.
Those compound commands can't match a permission allow-list, so a `PreToolUse`
hook (`scripts/approve_cmux_loops.py`) auto-approves Bash commands that **only**
drive cmux and contain no dangerous tokens (`rm`, `sudo`, `git push`, file-write
redirects, …), while anything risky still prompts.

A **project-scope** install configures this automatically (writes the hook +
`Bash(cmux:*)` allowlist into `<project>/.claude/settings.local.json`). A
**global** install can't (it doesn't know your project yet), so `/bmad-run`'s
preflight sets it up on first run. Either way it's idempotent. You may need to
open `/hooks` once (or restart the CLI) for a freshly-added hook to load. To
configure a project by hand: `bash <skill>/scripts/setup_project_hooks.sh <project>`.

## Configure roles — `.bmad/team.json`

Maps each role to a CLI engine + model. `/bmad-run` scaffolds a default if it's
missing (full schema + a self-documenting `_model_reference` block in
`references/team.schema.json`). The orchestrator itself runs on whatever
`orchestrator` specifies — keep it cheap (Gemini Flash or Haiku); it only routes.

The `model` field on any role (or the orchestrator) is sent verbatim to that CLI
via `/model`, so you can put **anything that CLI accepts**:

- **Pinned Claude IDs** (stable, reproducible): `claude-opus-4-8`,
  `claude-opus-4-7`, `claude-opus-4-6`, `claude-sonnet-4-6`, `claude-haiku-4-5`
  (or dated `claude-haiku-4-5-20251001`)
- **Claude aliases** (convenient, but can shift versions): `opus`, `sonnet`,
  `haiku`, `opusplan`, `default`
- **agy / Gemini strings** for `agy` roles: `gemini-3.5-flash`,
  `gemini-3.5-pro`, or even `claude-opus-4-6` (agy can route to Claude)
- **Omit `model`** to use that CLI's default (no `/model` is sent)

Prefer pinned IDs when you want every run to behave identically; aliases when you
always want the latest for your tier. Example:

```json
{
  "orchestrator": { "engine": "agy", "model": "gemini-3.5-flash" },
  "roles": {
    "analyst":     { "engine": "claude", "model": "claude-sonnet-4-6", "persona_skill": "bmad-analyst" },
    "pm":          { "engine": "claude", "model": "claude-sonnet-4-6", "persona_skill": "bmad-pm" },
    "architect":   { "engine": "claude", "model": "claude-opus-4-8",   "persona_skill": "bmad-architect" },
    "ux":          { "engine": "claude", "model": "claude-sonnet-4-6", "persona_skill": "bmad-ux-designer" },
    "scrummaster": { "engine": "claude", "model": "claude-haiku-4-5",  "persona_skill": "bmad-agent-dev" },
    "dev":         { "engine": "claude", "model": "claude-opus-4-8",   "persona_skill": "bmad-agent-dev" },
    "reviewer":    { "engine": "agy",    "model": "gemini-3.5-pro" }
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
