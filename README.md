# bmad-run

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A skill that runs the [BMAD Method](https://github.com/bmad-code-org/BMAD-METHOD)
from idea to reviewed code with several live CLI agents: Claude Code, Codex, Grok
Build and Antigravity. Each agent works in its own visible
[cmux](https://cmux.com) pane. You can watch, type into, or take over any of them.

**Contents:** [Quick start](#quick-start) ·
[Who does what](#who-does-what) ·
[From idea to schedule](#from-idea-to-schedule) ·
[From story to finished code](#from-story-to-finished-code) ·
[Building in parallel](#building-in-parallel) ·
[Safety](#safety) ·
[Settings and files](#settings-and-files) ·
[Known limits](#known-limits)

## Quick start

You need:

- macOS with cmux 0.65 or later, `git`, `python3` 3.8+, and
  [`uv`](https://docs.astral.sh/uv/)
- At least one signed-in agent CLI. With two vendors, each can review the
  other's work
- BMAD installed in the project for every CLI you use

Choose the branch that matches your project's BMAD version:

| Your project uses | Use branch |
|---|---|
| BMAD 6.12 or later 6.x | `v6` (`main` is the same) |
| BMAD 7.x | `v7` |

```bash
git clone -b v6 https://github.com/george4data/bmad-run.git ~/bmad-run   # or -b v7
cd your-project
bash ~/bmad-run/bmad-run/install.sh          # every CLI found, this project
```

`--target claude|codex|grok|agy|all` picks one CLI, and `--global` installs for
all projects. To update, run `git pull` in `~/bmad-run` and install again.

Open each CLI once in the project and answer its "Trust this folder?" question.
bmad-run never answers that for you. Then start one CLI inside cmux, in the
project:

```
/bmad-run                    ask me at every gate
/bmad-run auto               approve documents and stories for me
/bmad-run auto vertical      for a portrait screen
```

In Codex, write `$bmad-run`. Running it again continues where it stopped.

## Who does what

The CLI you start becomes the **coordinator**. A script, the **driver**, does the
routine work: it opens panes, sends prompts, reads results and tracks every
story. The coordinator spends tokens only on decisions.

```mermaid
flowchart LR
    accTitle: Parts of a bmad-run session
    accDescr: You talk to the coordinator. It runs the driver script, which prompts planning agents, builders and reviewers in visible cmux panes. Their events return to the driver, which keeps the state of the run in the .bmad folder.
    you["You"]
    subgraph workspace["cmux workspace"]
        coordinator["Coordinator"]
        driver["Driver script"]
        subgraph panes["One visible pane per agent"]
            planners["Planning agents"]
            builders["Builders"]
            reviewers["Reviewers"]
        end
    end
    state[("Run state in .bmad/")]
    you <-->|Decisions| coordinator
    coordinator <-->|Commands| driver
    driver <-->|Prompts, events| planners
    driver <-->|Prompts, events| builders
    driver <-->|Prompts, events| reviewers
    driver --> state
```

## From idea to schedule

Three agents first answer your idea without seeing each other's views, on
different vendors when possible. The analyst then settles only the points where
they disagree. Each later document builds on the approved ones.

```mermaid
flowchart TB
    accTitle: Planning phases
    accDescr: Analyst, product manager and architect give independent views of the idea. The direction, PRD, UX, architecture, story list and schedule each need approval before the next step. Building starts after the schedule is approved.
    idea["Your idea"]
    analyst["Analyst's view"]
    pm["Product manager's view"]
    architect["Architect's view"]
    direction["Direction"]
    prd["PRD"]
    ux["UX design"]
    architecture["Architecture"]
    stories["Epics and stories"]
    schedule["Delivery schedule"]
    build["Build the stories"]
    idea --> analyst & pm & architect
    analyst & pm & architect --> direction
    direction ==> prd
    prd ==> ux
    ux ==> architecture
    architecture ==> stories
    stories ==> schedule
    schedule ==> build
```

Every thick arrow is a gate: the next step starts after approval. You approve, or
the coordinator does in `auto` mode. A document that already exists goes straight
to its gate, and you can skip a phase you don't need, such as UX for a project
without a user interface. Plans with fewer than three open stories get no
schedule.

[method.md](bmad-run/references/method.md) lists the exact phases, BMAD skills
and files for this branch.

## From story to finished code

Each story is built in a fresh session and reviewed by another vendor when one is
signed in.

```mermaid
flowchart TB
    accTitle: Build and review of one story
    accDescr: A builder works on the story and a reviewer checks it. Requested changes go back to the builder. A blocked build moves to another vendor or a higher effort. Three failed builds or a third request for changes need a decision.
    build["Build the story"]
    built{"Build finished?"}
    other["Switch vendor or raise effort"]
    review["Review the change"]
    verdict{"Review approves?"}
    fix["Fix the findings"]
    tests["Run all tests"]
    decide["Decision needed"]
    build --> built
    built -->|Yes| review
    built -->|Blocked| other
    other --> build
    built -->|3rd failure| decide
    review --> verdict
    verdict -->|Yes| tests
    verdict -->|Changes| fix
    fix --> review
    verdict -->|3rd request| decide
```

The same attempt is never repeated. Failed work is kept on its own branch, and
with an approved schedule only the stories that need the blocked one wait for it.
When no untried model is left, a decision is needed earlier. In supervised mode it
is yours. In `auto` mode the coordinator decides whether to try again with more
information or leave the story out.

### How agents hand over

Agents hand over on cmux events, not on a timer, and without waking the
coordinator. The reviewer's pane opens while the builder is still working, so the
review can start at once.

```mermaid
sequenceDiagram
    accTitle: Handover between builder and reviewer
    accDescr: The driver prompts the builder. The builder's stop event makes the driver prompt the reviewer directly. Requested changes return to the builder the same way. The coordinator wakes only when a decision is needed or the run is finished.
    participant coordinator as Coordinator
    participant driver as Driver
    participant builder as Builder
    participant reviewer as Reviewer
    coordinator->>driver: start
    driver->>builder: Story
    coordinator->>driver: wait, in the background
    builder-->>driver: Stop event, result file
    driver->>reviewer: Review request
    reviewer-->>driver: Stop event, verdict file
    opt Changes requested
        driver->>builder: Findings
        builder-->>driver: Stop event, answer file
        driver->>reviewer: Check the fixes
        reviewer-->>driver: Stop event, verdict file
    end
    Note over driver: Tests and merge
    driver-->>coordinator: Decision needed, or finished
```

In live runs with Claude and Codex, the next agent usually started within about a
second. A check every few seconds is the safety net for a lost event or a CLI
without hooks.

## Building in parallel

For three or more stories, the product manager ranks them and the architect turns
them into a graph: what each story needs, which files it changes, and which
**pod** takes it. A pod is one builder and one reviewer that own an area of the
code, such as backend or UI. A script checks the graph for loops, missing stories
and shared files.

This example comes from a test project. Both pods wait for the agreed page
format, work side by side, and meet again at the end:

```mermaid
flowchart LR
    accTitle: Example schedule with two pods
    accDescr: Both pods wait for the agreed page format. Then the backend and UI pods each build two stories side by side. Running the whole site needs the work of both.
    format["Agree on the page format"]
    subgraph backend["Backend pod"]
        store["Store pages"]
        answer["Answer requests"]
    end
    subgraph ui["UI pod"]
        list["Page list"]
        editor["Page and editor"]
    end
    site["Run the whole site"]
    format --> store --> answer --> site
    format --> list --> editor --> site
```

`.bmad/schedule.md` shows the real graph of your project, the pods, the longest
chain and how much a second or third lane would save. Open it with
`cmux markdown open`; it follows the run.

**One lane is the default.** To use more, tell the coordinator "approve with two
lanes" at the schedule gate. Each pod then works in its own copy of the project,
so `_bmad/` and the skill folders must be committed to git.

### How parallel work is merged

An approved story is joined with all finished work in its pod's copy and tested
there. Only then does it reach the shared branch, one story at a time.

```mermaid
flowchart TB
    accTitle: Merging a story from a pod
    accDescr: An approved story is joined with finished work in the pod's copy and tested. If that passes it is merged. A conflict or failed test goes back to the builder and reviewer. The third failure needs a decision.
    approved["Approved story"]
    join["Join with finished work and test"]
    passes{"No conflict, tests pass?"}
    merge["Merge to the shared branch"]
    repair["Builder repairs, reviewer checks"]
    decide["Decision needed"]
    approved --> join --> passes
    passes -->|Yes| merge
    passes -->|No| repair
    repair --> join
    passes -->|3rd failure| decide
```

How much time this saves depends on how independent your stories are. In one test
with six stories, two lanes took 17 minutes instead of 25, but only about half of
that saving came from working in parallel. Each extra lane also uses your
subscriptions faster and asks more questions.

## Safety

- **No hidden agents.** Nothing runs with `claude -p`, `codex exec` or similar.
- **Only you approve** deploys, publishing, pushes, remote database changes,
  secrets, spending and destructive commands, in both modes. The list is in
  [pause-triggers.json](bmad-run/references/pause-triggers.json).
- Passwords, sign-ins and trust questions are left to you.
- Work happens on a local branch. bmad-run never pushes.
- A review does not count if the reviewer changed the code.
- Your uncommitted files are never touched. The run stops and names them.

When an agent's CLI asks for permission, this decides who answers:

```mermaid
flowchart TB
    accTitle: Who answers a permission question
    accDescr: Commands on the human-only list always go to you. The coordinator approves routine project work once, denies unsafe commands and asks you when it is unsure.
    question["Agent asks to run a command"]
    listed{"On the human-only list?"}
    routine{"Routine work in the project?"}
    you["You decide"]
    once["Approve this one time"]
    deny["Deny, agent goes on without it"]
    question --> listed
    listed -->|Yes| you
    listed -->|No| routine
    routine -->|Yes| once
    routine -->|Unsafe| deny
    routine -->|Unclear| you
```

The coordinator never picks "always allow". For Codex, a project rule forbids
most human-only commands outright, whatever your own Codex rules allow. The rule
matches normal spellings, so an unusual form such as `git -C folder push` depends
on Codex's own sandbox and approval check.

Installing and starting merges permission rules and a hook into
`.claude/settings.local.json`, `.codex/hooks.json`,
`.codex/rules/bmad-run.rules` and `.grok/hooks/`. Your own entries stay.

## Settings and files

Everything is under `.bmad/` in your project, hidden from git through
`.git/info/exclude`:

| File or folder | Content |
|---|---|
| `team.json` | Roles, models, effort, fallbacks, pods and lanes. Edit it any time; see [team.md](bmad-run/references/team.md) |
| `schedule.md` | The delivery schedule with its graph |
| `run.json` | State of the run |
| `prompts/`, `replies/` | What every agent was asked and what it answered |
| `approvals.jsonl`, `permissions.jsonl`, `messages.jsonl` | Gate decisions, permission answers, and notes between agents |
| `worktrees/` | One copy of the project per pod, when you use lanes |

To start over, ask the coordinator to close all agents first. If you used lanes,
check `worktrees/` for unfinished work. Then delete the folder.

Useful things to tell the coordinator during a run:

| You say | What happens |
|---|---|
| "Status" | Shows every agent and story |
| "Skip UX" | Leaves out a phase or a story |
| "Redo story 2.3, and use the existing date helper" | Builds it again with your note |
| "Let Codex build the UI" | Changes a pod's builder or reviewer from its next story |
| "Close all agents" | Ends the sessions this run opened |

## Known limits

- **`v7` is experimental.** Its automated tests pass, but no real agents have
  built a story with it yet.
- Grok's events and dialogs are covered by the screen fallback but were not
  tested with a signed-in Grok. Antigravity was not tested in a full run.
- bmad-run never migrates a project from BMAD 6 to 7. It tells you when the
  branch and the project do not match.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Licensed under [MIT](LICENSE).
