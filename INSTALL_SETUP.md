# bmad-run — Install & Setup Guide

Step-by-step instructions to set up and run the BMAD multi-agent orchestrator
on a project. Everything runs inside **cmux**: every agent is a live, visible
terminal pane you can watch and take over at any time.

---

## 1. Prerequisites

| Tool | Required | Install / check |
|---|---|---|
| **cmux** | yes | <https://cmux.com> — the desktop app must be running, and you work inside its terminals. Keep *Claude Code integration* enabled in cmux Settings (it is by default) — it powers instant turn detection and Feed approval cards. |
| **claude** (Claude Code) | yes | `npm i -g @anthropic-ai/claude-code` → check with `claude --version` |
| **agy** (Antigravity) | optional | Needed only if a role uses `engine: "agy"` (default: the code reviewer). Check with `agy --version`. |
| **node / npx** | yes | Needed for `npx bmad-method install` |
| **python3** | yes | Used by the helper scripts (preinstalled on macOS) |

---

## 2. Install the bmad-run skill into your project

```bash
cd /path/to/your-project
/path/to/bmad_run/bmad-run/install.sh            # project scope (recommended)
# or:  /path/to/bmad_run/bmad-run/install.sh --global   # once, for all projects
```

What the project-scope install does:

- Copies the skill to `./.claude/skills/bmad-run` (and `./.agy/skills/bmad-run` if agy is present).
- Configures `./.claude/settings.local.json` with:
  - an **allowlist** (cmux control, helper scripts, safe git/test/lint commands),
  - an **ask list** (git push/reset/checkout etc. always prompt),
  - a **deny list** (`sudo`, `rm -rf`, force-push — nothing can approve these in-session),
  - a PreToolUse **hook** that auto-approves cmux terminal control so the orchestrator never stalls on its own plumbing.

> After install (or whenever preflight says settings changed), open `/hooks`
> once inside the claude session — or restart the CLI — so the hook loads.

---

## 3. Install the BMAD framework in the project

```bash
cd /path/to/your-project
npx bmad-method install
```

This creates `.bmad/` and the `bmad-*` skills (`bmad-prd`, `bmad-agent-pm`,
`bmad-code-review`, …) that the orchestrator drives.

---

## 4. Open the project in cmux and launch the orchestrator

```bash
cmux /path/to/your-project     # opens the project as a cmux workspace
```

In that workspace's terminal pane:

```bash
claude
```

> Launch `claude` **fresh by typing it in the pane** — that routes it through
> cmux's wrapper, which enables event-driven turn detection. (A session
> auto-resumed after a cmux restart can come back without hook wiring;
> preflight will warn if so — just exit and relaunch `claude`.)

---

## 5. Start the run

Inside that claude session:

```
/bmad-run
```

First-run sequence:

1. **Preflight** checks cmux, engines, BMAD install, hook liveness. Fix any ✗ items it reports.
2. **Team config**: if `.bmad/team.json` doesn't exist, a default is scaffolded and shown — confirm or edit it (see step 6), then continue.
3. **Layout**: the orchestrator builds a 3×2 grid of agent panes (PM, Analyst, Architect, UX, Dev, Reviewer) beside itself — each one a live CLI with its persona loaded.
4. **Greenfield vs brownfield** is detected from existing artifacts; you can override.
5. The run begins: brainstorm round-table → PRD → architecture → stories → dev→review loop.

---

## 6. (Optional) Customize `.bmad/team.json`

The default scaffold works out of the box. Things you might change:

```json
{
  "orchestrator": { "engine": "claude", "model": "haiku" },
  "roles": {
    "dev":      { "engine": "claude", "model": "opus", "persona_skill": "bmad-agent-dev" },
    "reviewer": { "engine": "agy", "model": "Gemini 3.5 Flash (Medium)", "picker_index": 1,
                  "launch_flags": ["--sandbox", "--dangerously-skip-permissions"], "yolo": true }
  },
  "max_review_cycles": 3
}
```

- **claude models**: use aliases (`opus` / `sonnet` / `haiku`) — they switch reliably via `/model`.
- **agy models**: set `picker_index` (1-based position in agy's `/model` picker); the `model` string is just a label.
- **Reviewer containment**: the agy reviewer defaults to sandboxed + skip-permissions (it only reads code and writes findings; this avoids babysitting its prompts). Remove `launch_flags`/`yolo` if you want it to prompt for everything instead.
- Full reference: `references/team.schema.json` inside the skill.

---

## 7. What to expect during a run

- **You participate in the brainstorm** — the orchestrator relays Analyst/PM/Architect contributions and asks you to steer each round.
- **Approval gates block on you**: PRD, UX, architecture, and any non-PASS readiness check. Artifacts open in a formatted markdown viewer; reply approve / request changes in the orchestrator pane.
- **Permission requests**: routine in-tree work is pre-approved. Anything else raises a **Feed card** (right sidebar, `Ctrl-4`, or the native notification's buttons) that *you* can answer from anywhere; if you don't, the orchestrator answers safe ones and escalates risky ones to you. Never grant "always allow" from a card unless you mean it permanently.
- **Watch or take over any pane at any time** — they're real terminals. If you start typing in a pane, the orchestrator detects it and stays out of your way.

---

## 8. Pause / resume

- State persists in `.bmad/run-state.json` after every phase. To resume after a
  crash, a cmux restart, or just closing the laptop: open the project workspace,
  launch `claude`, and run `/bmad-run` again — it reconnects to surviving panes
  and picks up at the recorded phase.
- After a cmux **app** restart, relaunch agent panes fresh (type `claude` /
  `agy …` in them) rather than relying on auto-resumed sessions, so hook wiring
  is restored. Preflight tells you if a session is unhooked.

---

## 9. Troubleshooting

| Symptom | Fix |
|---|---|
| Preflight: "BMAD not detected" | Run `npx bmad-method install` in the project |
| Preflight: "session is NOT hook-registered" | Exit the pane's claude and retype `claude` (fresh launch through the wrapper) |
| `invalid_params: Surface is not a terminal` | A surface op was issued without `--workspace` — almost never a real type error. The helper scripts add it automatically; use them. |
| Orchestrator stalls on its own permission prompts | Open `/hooks` once (or restart the CLI) so the auto-approval hook loads; rerun preflight |
| A pane sits at a permission prompt forever | Answer it yourself in the pane or via the Feed card — or let the orchestrator's await→answer loop get to it |
| Agent pane shows a bare shell prompt | The agent crashed/exited — the orchestrator respawns it; manually, retype the engine command in that pane |
| Reviewer (agy) ignores BMAD skills | agy may not resolve `bmad-*` skills — the orchestrator inlines review instructions in the relay prompt; nothing to fix manually |

---

## Quick reference — one-time vs per-project vs per-run

```
ONE TIME      install cmux, claude, (agy), node
PER PROJECT   install.sh  →  npx bmad-method install  →  (edit .bmad/team.json)
PER RUN       cmux <project>  →  claude  →  /bmad-run
```
