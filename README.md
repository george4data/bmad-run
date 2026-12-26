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
story. The coordinator spends tokens only on decisions. It and every agent have
their own visible pane in one cmux workspace.

```mermaid
---
config:
  theme: base
  look: classic
  layout: grid
  htmlLabels: false
  fontFamily: "Geist, Inter, 'Helvetica Neue', Arial, sans-serif"
  themeVariables:
    background: "#f5f5f5"
    mainBkg: "#ffffff"
    primaryColor: "#ffffff"
    primaryTextColor: "#2d3142"
    primaryBorderColor: "#4f5d75"
    secondaryColor: "#e9ebf1"
    tertiaryColor: "#f0f0f1"
    lineColor: "#4f5d75"
    textColor: "#2d3142"
    edgeLabelBackground: "#f5f5f5"
    clusterBkg: "#f0f0f1"
    clusterBorder: "#bfc0c0"
  themeCSS: |
    .node tspan, .edgeLabel tspan, .cluster-label tspan { font-family: "Geist Mono", ui-monospace, Menlo, Consolas, monospace; font-size: 11px; }
    .node tspan[font-weight="bold"] { font-family: Geist, Inter, "Helvetica Neue", Arial, sans-serif; font-size: 14px; font-weight: 600; }
    .node tspan.text-outer-tspan { font-size: 14px; }
    .edgeLabel .label { transform: translate(0, -7px); }
    .edgeLabel text { text-anchor: middle; paint-order: stroke; stroke: #f5f5f5; stroke-width: 6px; stroke-linejoin: round; }
    .edgeLabel tspan { font-size: 10px; }
    .cluster-label tspan { font-size: 10px; letter-spacing: 0.14em; fill: #5a6580; }
    .legend tspan[font-weight="bold"] { fill: #2e5aa8 !important; font: 11px "Geist Mono", ui-monospace, Menlo, Consolas, monospace; }
    .legend tspan[font-style="italic"] { fill: #bf4520 !important; font-style: normal; }
    .cluster-label text { transform: translate(0, 8px); }
    .node rect, .cluster rect { rx: 6px; ry: 6px; }
    .edge-pattern-dotted { stroke-dasharray: 5 4; }
  flowchart:
    diagramPadding: 0
    padding: 11
    minNodeWidth: 112
    wrappingWidth: 1200
  grid:
    curve: rounded
    edgeCornerRadius: 8
    lineHops: arc
    columnGap: 76
    rowGap: 30
    containerPadding: 0
    titleGap: 8
    placements:
      body: {row: 0, column: 0}
      legend: {row: 1, column: 0}
      you: {row: 0, column: 0}
      coordinator: {row: 0, column: 1}
      driver: {row: 0, column: 2}
      panes: {row: 0, column: 3}
      state: {row: 1, column: 2}
      planners: {row: 0, column: 0}
      builders: {row: 1, column: 0}
      reviewers: {row: 2, column: 0}
---
flowchart LR
    accTitle: Parts of a bmad-run session
    accDescr: You talk to the coordinator. It runs the driver script, which prompts planning agents, builders and reviewers, each in a visible cmux pane. Their events return to the driver, which keeps the state of the run in the .bmad folder.
    subgraph canvas["Parts of a bmad-run session"]
        subgraph body[" "]
            you["`**You**
            decisions`"]:::external
            coordinator["`**Coordinator**
            the CLI you start`"]
            driver["`**Driver**
            script · no tokens`"]:::focal
            subgraph panes["AGENT PANES"]
                planners["`**Planning agents**
                documents`"]
                builders["`**Builders**
                one story each`"]
                reviewers["`**Reviewers**
                check each story`"]
            end
            state[("`**Run state**
            .bmad/`")]:::subtle
        end
        legend["`*■ Runs the routine work* · ▤ Store · **→ Your decisions** · *→ Prompts* · ⇢ Events and results`"]:::legend
    end
    you -->|DECIDES| coordinator
    coordinator -.-> you
    coordinator -->|RUNS| driver
    driver -.-> coordinator
    driver -->|PROMPTS| panes
    panes -.-> driver
    driver <--> state
    linkStyle 0 color:#2e5aa8,stroke:#2e5aa8,stroke-width:1.5px
    linkStyle 4 color:#bf4520,stroke:#bf4520,stroke-width:1.5px

    style canvas fill:#f5f5f5,stroke:#dcdde2
    style body fill:none,stroke:none
    classDef default fill:#ffffff,stroke:#2d3142,color:#2d3142
    classDef subtle fill:#ececec,stroke:#7a8399,color:#2d3142
    classDef external fill:#e4e5ea,stroke:#4f5d75,color:#2d3142
    classDef focal fill:#faeae3,stroke:#bf4520,color:#2d3142,stroke-width:1.5px
    classDef legend fill:none,stroke:none,color:#4f5d75
```

## From idea to schedule

Three agents first answer your idea without seeing each other's views, on
different vendors when possible. The analyst then settles only the points where
they disagree. Each later document builds on the approved ones.

```mermaid
---
config:
  theme: base
  look: classic
  layout: grid
  htmlLabels: false
  fontFamily: "Geist, Inter, 'Helvetica Neue', Arial, sans-serif"
  themeVariables:
    background: "#f5f5f5"
    mainBkg: "#ffffff"
    primaryColor: "#ffffff"
    primaryTextColor: "#2d3142"
    primaryBorderColor: "#4f5d75"
    secondaryColor: "#e9ebf1"
    tertiaryColor: "#f0f0f1"
    lineColor: "#4f5d75"
    textColor: "#2d3142"
    edgeLabelBackground: "#f5f5f5"
    clusterBkg: "#f0f0f1"
    clusterBorder: "#bfc0c0"
  themeCSS: |
    .node tspan, .edgeLabel tspan, .cluster-label tspan { font-family: "Geist Mono", ui-monospace, Menlo, Consolas, monospace; font-size: 11px; }
    .node tspan[font-weight="bold"] { font-family: Geist, Inter, "Helvetica Neue", Arial, sans-serif; font-size: 14px; font-weight: 600; }
    .node tspan.text-outer-tspan { font-size: 14px; }
    .edgeLabel .label { transform: translate(0, -7px); }
    .edgeLabel text { text-anchor: middle; paint-order: stroke; stroke: #f5f5f5; stroke-width: 6px; stroke-linejoin: round; }
    .edgeLabel tspan { font-size: 10px; }
    .cluster-label tspan { font-size: 10px; letter-spacing: 0.14em; fill: #5a6580; }
    .legend tspan[font-weight="bold"] { fill: #2e5aa8 !important; font: 11px "Geist Mono", ui-monospace, Menlo, Consolas, monospace; }
    .legend tspan[font-style="italic"] { fill: #bf4520 !important; font-style: normal; }
    .cluster-label text { transform: translate(0, 8px); }
    .node rect, .cluster rect { rx: 6px; ry: 6px; }
    .edge-pattern-dotted { stroke-dasharray: 5 4; }
  flowchart:
    diagramPadding: 0
    padding: 11
    minNodeWidth: 170
    wrappingWidth: 1200
  grid:
    curve: rounded
    edgeCornerRadius: 8
    lineHops: arc
    columnGap: 60
    rowGap: 36
    containerPadding: 0
    titleGap: 8
    placements:
      body: {row: 0, column: 0}
      legend: {row: 1, column: 0}
      idea: {row: 0, column: 1}
      analyst: {row: 1, column: 0}
      pm: {row: 1, column: 1}
      architect: {row: 1, column: 2}
      direction: {row: 2, column: 1}
      prd: {row: 3, column: 1}
      ux: {row: 3, column: 2}
      architecture: {row: 4, column: 2}
      stories: {row: 4, column: 1}
      schedule: {row: 4, column: 0}
      build: {row: 5, column: 0}
---
flowchart TB
    accTitle: From idea to schedule
    accDescr: Analyst, product manager and architect give independent views of the idea. The direction, PRD, UX, architecture, story list and schedule each need approval before the next step. Building starts after the schedule is approved.
    subgraph canvas["From idea to schedule"]
        subgraph body[" "]
            idea(["`**Your idea**`"]):::external
            analyst["`**Analyst**
            own view`"]
            pm["`**Product manager**
            own view`"]
            architect["`**Architect**
            own view`"]
            direction["`**Direction**
            disagreements settled`"]
            prd["`**PRD**
            what to build`"]
            ux["`**UX design**
            how it is used`"]
            architecture["`**Architecture**
            how it is built`"]
            stories["`**Epics and stories**
            small steps`"]
            schedule["`**Schedule**
            order · pods`"]:::focal
            build(["`**Build the stories**`"]):::external
        end
        legend["`⬭ Start / end · □ View or document · → Next step · *→ Gate: needs approval*`"]:::legend
    end
    idea --> analyst
    idea --> pm
    idea --> architect
    analyst --> direction
    pm --> direction
    architect --> direction
    direction --> prd
    prd --> ux
    ux --> architecture
    architecture --> stories
    stories --> schedule
    schedule --> build
    linkStyle 6,7,8,9,10,11 color:#bf4520,stroke:#bf4520,stroke-width:1.5px

    style canvas fill:#f5f5f5,stroke:#dcdde2
    style body fill:none,stroke:none
    classDef default fill:#ffffff,stroke:#2d3142,color:#2d3142
    classDef subtle fill:#ececec,stroke:#7a8399,color:#2d3142
    classDef external fill:#e4e5ea,stroke:#4f5d75,color:#2d3142
    classDef focal fill:#faeae3,stroke:#bf4520,color:#2d3142,stroke-width:1.5px
    classDef legend fill:none,stroke:none,color:#4f5d75
```

Every red arrow is a gate: the next step starts after approval. You approve, or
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
---
config:
  theme: base
  look: classic
  layout: grid
  htmlLabels: false
  fontFamily: "Geist, Inter, 'Helvetica Neue', Arial, sans-serif"
  themeVariables:
    background: "#f5f5f5"
    mainBkg: "#ffffff"
    primaryColor: "#ffffff"
    primaryTextColor: "#2d3142"
    primaryBorderColor: "#4f5d75"
    secondaryColor: "#e9ebf1"
    tertiaryColor: "#f0f0f1"
    lineColor: "#4f5d75"
    textColor: "#2d3142"
    edgeLabelBackground: "#f5f5f5"
    clusterBkg: "#f0f0f1"
    clusterBorder: "#bfc0c0"
  themeCSS: |
    .node tspan, .edgeLabel tspan, .cluster-label tspan { font-family: "Geist Mono", ui-monospace, Menlo, Consolas, monospace; font-size: 11px; }
    .node tspan[font-weight="bold"] { font-family: Geist, Inter, "Helvetica Neue", Arial, sans-serif; font-size: 14px; font-weight: 600; }
    .node tspan.text-outer-tspan { font-size: 14px; }
    .edgeLabel .label { transform: translate(0, -7px); }
    .edgeLabel text { text-anchor: middle; paint-order: stroke; stroke: #f5f5f5; stroke-width: 6px; stroke-linejoin: round; }
    .edgeLabel tspan { font-size: 10px; }
    .cluster-label tspan { font-size: 10px; letter-spacing: 0.14em; fill: #5a6580; }
    .legend tspan[font-weight="bold"] { fill: #2e5aa8 !important; font: 11px "Geist Mono", ui-monospace, Menlo, Consolas, monospace; }
    .legend tspan[font-style="italic"] { fill: #bf4520 !important; font-style: normal; }
    .cluster-label text { transform: translate(0, 8px); }
    .node rect, .cluster rect { rx: 6px; ry: 6px; }
    .edge-pattern-dotted { stroke-dasharray: 5 4; }
  flowchart:
    diagramPadding: 0
    padding: 11
    minNodeWidth: 130
    wrappingWidth: 1200
  grid:
    curve: rounded
    edgeCornerRadius: 8
    lineHops: arc
    columnGap: 80
    rowGap: 36
    containerPadding: 0
    titleGap: 8
    placements:
      body: {row: 0, column: 0}
      legend: {row: 1, column: 0}
      build: {row: 0, column: 1}
      built: {row: 1, column: 1}
      other: {row: 1, column: 0}
      review: {row: 2, column: 1}
      verdict: {row: 3, column: 1}
      fix: {row: 3, column: 0}
      tests: {row: 4, column: 1}
      stuck: {row: 1, column: 2}
      disputed: {row: 3, column: 2}
---
flowchart TB
    accTitle: From story to finished code
    accDescr: A builder works on the story and a reviewer checks it. Requested changes go back to the builder. A blocked build moves to another vendor or a higher effort. Three failed builds or a third request for changes need a decision.
    subgraph canvas["From story to finished code"]
        subgraph body[" "]
            build["`**Build the story**
            fresh session`"]
            built{"`**Build**
            **finished?**`"}
            other["`**Try differently**
            vendor or effort`"]
            review["`**Review the change**
            other vendor`"]
            verdict{"`**Review**
            **approves?**`"}
            fix["`**Fix the findings**
            same builder`"]
            tests(["`**Run all tests**`"]):::focal
            stuck(["`**Decision needed**
            no build worked`"]):::subtle
            disputed(["`**Decision needed**
            still not approved`"]):::subtle
        end
        legend["`□ Step · ◇ Check · ⬭ End · *→ Happy path* · ⇢ Another round`"]:::legend
    end
    build --> built
    built -->|YES| review
    review --> verdict
    verdict -->|YES| tests
    built -.->|BLOCKED| other
    other -.-> build
    verdict -.->|CHANGES| fix
    fix -.-> review
    built -->|3×| stuck
    verdict -->|3×| disputed
    linkStyle 0,1,2,3 color:#bf4520,stroke:#bf4520,stroke-width:1.5px

    style canvas fill:#f5f5f5,stroke:#dcdde2
    style body fill:none,stroke:none
    classDef default fill:#ffffff,stroke:#2d3142,color:#2d3142
    classDef subtle fill:#ececec,stroke:#7a8399,color:#2d3142
    classDef external fill:#e4e5ea,stroke:#4f5d75,color:#2d3142
    classDef focal fill:#faeae3,stroke:#bf4520,color:#2d3142,stroke-width:1.5px
    classDef legend fill:none,stroke:none,color:#4f5d75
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
---
config:
  theme: base
  fontFamily: "Geist, Inter, 'Helvetica Neue', Arial, sans-serif"
  themeCSS: |
    rect.actor { rx: 6px; ry: 6px; filter: none; }
    rect[name="coordinator"] { fill: #e4e5ea; }
    rect[name="driver"] { fill: #faeae3; stroke: #bf4520; }
    .note, .labelBox { filter: none !important; }
    .actor-line { stroke-dasharray: 3 4; stroke: #bfc0c0; }
    text.actor-box { font-weight: 600; }
    .messageText { font-family: "Geist Mono", ui-monospace, Menlo, Consolas, monospace !important; font-size: 11px !important; }
    rect.rect { stroke: #f5f5f5 !important; stroke-width: 400px; paint-order: stroke; }
  sequence:
    mirrorActors: false
    bottomMarginAdj: 0
    rightAngles: true
    actorFontSize: 13
    messageFontSize: 11
    actorMargin: 60
    width: 140
    height: 52
    messageMargin: 38
    boxMargin: 14
    diagramMarginX: 10
    diagramMarginY: 14
  themeVariables:
    background: "#f5f5f5"
    actorBkg: "#ffffff"
    actorBorder: "#4f5d75"
    actorTextColor: "#2d3142"
    actorLineColor: "#bfc0c0"
    signalColor: "#4f5d75"
    signalTextColor: "#2d3142"
    activationBkgColor: "#e9ebf1"
    activationBorderColor: "#4f5d75"
    noteBkgColor: "#faeae3"
    noteBorderColor: "#bf4520"
    noteTextColor: "#2d3142"
    labelBoxBkgColor: "#ececec"
    labelBoxBorderColor: "#bfc0c0"
    labelTextColor: "#2d3142"
    loopTextColor: "#2d3142"
---
sequenceDiagram
    accTitle: Handover between builder and reviewer
    accDescr: The driver prompts the builder. The builder's stop event makes the driver prompt the reviewer directly. Requested changes return to the builder the same way. The coordinator wakes only when a decision is needed or the run is finished.
    box rgb(245, 245, 245) Handover between builder and reviewer
    participant coordinator as Coordinator<br/>only decides
    participant driver as Driver<br/>script
    participant builder as Builder<br/>agent pane
    participant reviewer as Reviewer<br/>agent pane
    end
    coordinator->>driver: START, THEN WAIT
    driver->>+builder: STORY
    builder-->>-driver: STOP EVENT · RESULT
    driver->>+reviewer: REVIEW REQUEST
    reviewer-->>-driver: STOP EVENT · VERDICT
    opt Changes requested
        driver->>+builder: FINDINGS
        builder-->>-driver: STOP EVENT · ANSWER
        driver->>+reviewer: CHECK THE FIXES
        reviewer-->>-driver: STOP EVENT · VERDICT
    end
    Note over driver: Tests and merge
    driver-->>coordinator: DECISION NEEDED, OR FINISHED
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
---
config:
  theme: base
  look: classic
  layout: grid
  htmlLabels: false
  fontFamily: "Geist, Inter, 'Helvetica Neue', Arial, sans-serif"
  themeVariables:
    background: "#f5f5f5"
    mainBkg: "#ffffff"
    primaryColor: "#ffffff"
    primaryTextColor: "#2d3142"
    primaryBorderColor: "#4f5d75"
    secondaryColor: "#e9ebf1"
    tertiaryColor: "#f0f0f1"
    lineColor: "#4f5d75"
    textColor: "#2d3142"
    edgeLabelBackground: "#f5f5f5"
    clusterBkg: "#f0f0f1"
    clusterBorder: "#bfc0c0"
  themeCSS: |
    .node tspan, .edgeLabel tspan, .cluster-label tspan { font-family: "Geist Mono", ui-monospace, Menlo, Consolas, monospace; font-size: 11px; }
    .node tspan[font-weight="bold"] { font-family: Geist, Inter, "Helvetica Neue", Arial, sans-serif; font-size: 14px; font-weight: 600; }
    .node tspan.text-outer-tspan { font-size: 14px; }
    .edgeLabel .label { transform: translate(0, -7px); }
    .edgeLabel text { text-anchor: middle; paint-order: stroke; stroke: #f5f5f5; stroke-width: 6px; stroke-linejoin: round; }
    .edgeLabel tspan { font-size: 10px; }
    .cluster-label tspan { font-size: 10px; letter-spacing: 0.14em; fill: #5a6580; }
    .legend tspan[font-weight="bold"] { fill: #2e5aa8 !important; font: 11px "Geist Mono", ui-monospace, Menlo, Consolas, monospace; }
    .legend tspan[font-style="italic"] { fill: #bf4520 !important; font-style: normal; }
    .cluster-label text { transform: translate(0, 8px); }
    .node rect, .cluster rect { rx: 6px; ry: 6px; }
    .edge-pattern-dotted { stroke-dasharray: 5 4; }
  flowchart:
    diagramPadding: 0
    padding: 11
    minNodeWidth: 124
    wrappingWidth: 1200
  grid:
    curve: rounded
    edgeCornerRadius: 8
    lineHops: arc
    columnGap: 48
    rowGap: 36
    containerPadding: 0
    titleGap: 8
    placements:
      body: {row: 0, column: 0}
      legend: {row: 1, column: 0}
      format: {row: 0, column: 0}
      pods: {row: 0, column: 1}
      site: {row: 0, column: 2}
      backend: {row: 0, column: 0}
      ui: {row: 1, column: 0}
      store: {row: 0, column: 0}
      answer: {row: 0, column: 1}
      list: {row: 0, column: 0}
      editor: {row: 0, column: 1}
---
flowchart LR
    accTitle: Example schedule with two pods
    accDescr: Both pods wait for the agreed page format. Then the backend and UI pods each build two stories side by side. Running the whole site needs the work of both.
    subgraph canvas["Example schedule with two pods"]
        subgraph body[" "]
            format["`**Page format**
            agreed first`"]:::focal
            subgraph pods[" "]
            subgraph backend["BACKEND POD"]
                store["`**Store pages**`"]
                answer["`**Answer requests**`"]
            end
            subgraph ui["UI POD"]
                list["`**Page list**`"]
                editor["`**Page and editor**`"]
            end
            end
            site["`**Whole site**
            needs both pods`"]
        end
        legend["`□ Story · *■ Everything waits for this* · → Must finish first`"]:::legend
    end
    format e1@--> store
    format e2@--> list
    store --> answer
    list --> editor
    answer e3@--> site
    editor e4@--> site
    linkStyle 0,1 color:#bf4520,stroke:#bf4520,stroke-width:1.5px

    style pods fill:none,stroke:none
    style canvas fill:#f5f5f5,stroke:#dcdde2
    style body fill:none,stroke:none
    classDef default fill:#ffffff,stroke:#2d3142,color:#2d3142
    classDef subtle fill:#ececec,stroke:#7a8399,color:#2d3142
    classDef external fill:#e4e5ea,stroke:#4f5d75,color:#2d3142
    classDef focal fill:#faeae3,stroke:#bf4520,color:#2d3142,stroke-width:1.5px
    classDef legend fill:none,stroke:none,color:#4f5d75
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
---
config:
  theme: base
  look: classic
  layout: grid
  htmlLabels: false
  fontFamily: "Geist, Inter, 'Helvetica Neue', Arial, sans-serif"
  themeVariables:
    background: "#f5f5f5"
    mainBkg: "#ffffff"
    primaryColor: "#ffffff"
    primaryTextColor: "#2d3142"
    primaryBorderColor: "#4f5d75"
    secondaryColor: "#e9ebf1"
    tertiaryColor: "#f0f0f1"
    lineColor: "#4f5d75"
    textColor: "#2d3142"
    edgeLabelBackground: "#f5f5f5"
    clusterBkg: "#f0f0f1"
    clusterBorder: "#bfc0c0"
  themeCSS: |
    .node tspan, .edgeLabel tspan, .cluster-label tspan { font-family: "Geist Mono", ui-monospace, Menlo, Consolas, monospace; font-size: 11px; }
    .node tspan[font-weight="bold"] { font-family: Geist, Inter, "Helvetica Neue", Arial, sans-serif; font-size: 14px; font-weight: 600; }
    .node tspan.text-outer-tspan { font-size: 14px; }
    .edgeLabel .label { transform: translate(0, -7px); }
    .edgeLabel text { text-anchor: middle; paint-order: stroke; stroke: #f5f5f5; stroke-width: 6px; stroke-linejoin: round; }
    .edgeLabel tspan { font-size: 10px; }
    .cluster-label tspan { font-size: 10px; letter-spacing: 0.14em; fill: #5a6580; }
    .legend tspan[font-weight="bold"] { fill: #2e5aa8 !important; font: 11px "Geist Mono", ui-monospace, Menlo, Consolas, monospace; }
    .legend tspan[font-style="italic"] { fill: #bf4520 !important; font-style: normal; }
    .cluster-label text { transform: translate(0, 8px); }
    .node rect, .cluster rect { rx: 6px; ry: 6px; }
    .edge-pattern-dotted { stroke-dasharray: 5 4; }
  flowchart:
    diagramPadding: 0
    padding: 11
    minNodeWidth: 130
    wrappingWidth: 1200
  grid:
    curve: rounded
    edgeCornerRadius: 8
    lineHops: arc
    columnGap: 80
    rowGap: 36
    containerPadding: 0
    titleGap: 8
    placements:
      body: {row: 0, column: 0}
      legend: {row: 1, column: 0}
      approved: {row: 0, column: 1}
      join: {row: 1, column: 1}
      passes: {row: 2, column: 1}
      merge: {row: 3, column: 1}
      repair: {row: 2, column: 0}
      decide: {row: 2, column: 2}
---
flowchart TB
    accTitle: Merging a story from a pod
    accDescr: An approved story is joined with finished work in the pod's copy and tested. If that passes it is merged. A conflict or failed test goes back to the builder and reviewer. The third failure needs a decision.
    subgraph canvas["Merging a story from a pod"]
        subgraph body[" "]
            approved(["`**Approved story**`"]):::external
            join["`**Join and test**
            in the pod's copy`"]
            passes{"`**No conflict,**
            **tests pass?**`"}
            merge(["`**Merge**
            shared branch`"]):::focal
            repair["`**Repair**
            then review again`"]
            decide(["`**Decision needed**
            still failing`"]):::subtle
        end
        legend["`□ Step · ◇ Check · ⬭ Start / end · *→ Happy path* · ⇢ Another round`"]:::legend
    end
    approved --> join
    join --> passes
    passes -->|YES| merge
    passes -.->|NO| repair
    repair -.-> join
    passes -->|3×| decide
    linkStyle 0,1,2 color:#bf4520,stroke:#bf4520,stroke-width:1.5px

    style canvas fill:#f5f5f5,stroke:#dcdde2
    style body fill:none,stroke:none
    classDef default fill:#ffffff,stroke:#2d3142,color:#2d3142
    classDef subtle fill:#ececec,stroke:#7a8399,color:#2d3142
    classDef external fill:#e4e5ea,stroke:#4f5d75,color:#2d3142
    classDef focal fill:#faeae3,stroke:#bf4520,color:#2d3142,stroke-width:1.5px
    classDef legend fill:none,stroke:none,color:#4f5d75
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
---
config:
  theme: base
  look: classic
  layout: grid
  htmlLabels: false
  fontFamily: "Geist, Inter, 'Helvetica Neue', Arial, sans-serif"
  themeVariables:
    background: "#f5f5f5"
    mainBkg: "#ffffff"
    primaryColor: "#ffffff"
    primaryTextColor: "#2d3142"
    primaryBorderColor: "#4f5d75"
    secondaryColor: "#e9ebf1"
    tertiaryColor: "#f0f0f1"
    lineColor: "#4f5d75"
    textColor: "#2d3142"
    edgeLabelBackground: "#f5f5f5"
    clusterBkg: "#f0f0f1"
    clusterBorder: "#bfc0c0"
  themeCSS: |
    .node tspan, .edgeLabel tspan, .cluster-label tspan { font-family: "Geist Mono", ui-monospace, Menlo, Consolas, monospace; font-size: 11px; }
    .node tspan[font-weight="bold"] { font-family: Geist, Inter, "Helvetica Neue", Arial, sans-serif; font-size: 14px; font-weight: 600; }
    .node tspan.text-outer-tspan { font-size: 14px; }
    .edgeLabel .label { transform: translate(0, -7px); }
    .edgeLabel text { text-anchor: middle; paint-order: stroke; stroke: #f5f5f5; stroke-width: 6px; stroke-linejoin: round; }
    .edgeLabel tspan { font-size: 10px; }
    .cluster-label tspan { font-size: 10px; letter-spacing: 0.14em; fill: #5a6580; }
    .legend tspan[font-weight="bold"] { fill: #2e5aa8 !important; font: 11px "Geist Mono", ui-monospace, Menlo, Consolas, monospace; }
    .legend tspan[font-style="italic"] { fill: #bf4520 !important; font-style: normal; }
    .cluster-label text { transform: translate(0, 8px); }
    .node rect, .cluster rect { rx: 6px; ry: 6px; }
    .edge-pattern-dotted { stroke-dasharray: 5 4; }
  flowchart:
    diagramPadding: 0
    padding: 11
    minNodeWidth: 130
    wrappingWidth: 1200
  grid:
    curve: rounded
    edgeCornerRadius: 8
    lineHops: arc
    columnGap: 80
    rowGap: 36
    containerPadding: 0
    titleGap: 8
    placements:
      body: {row: 0, column: 0}
      legend: {row: 1, column: 0}
      question: {row: 0, column: 1}
      listed: {row: 1, column: 1}
      routine: {row: 2, column: 1}
      you: {row: 1, column: 2}
      unsure: {row: 2, column: 2}
      once: {row: 3, column: 1}
      deny: {row: 2, column: 0}
---
flowchart TB
    accTitle: Who answers a permission question
    accDescr: Commands on the human-only list always go to you. The coordinator approves routine project work once, denies unsafe commands and asks you when it is unsure.
    subgraph canvas["Who answers a permission question"]
        subgraph body[" "]
            question(["`**Agent asks to run a command**`"]):::external
            listed{"`**Human-only**
            **command?**`"}
            routine{"`**Routine**
            **work?**`"}
            you(["`**You decide**
            always`"]):::focal
            unsure(["`**You decide**
            when it is unclear`"]):::focal
            once(["`**Approve once**
            never always`"])
            deny(["`**Deny**
            agent works around it`"]):::subtle
        end
        legend["`◇ Check · ⬭ Start / end · *■ You* · → Coordinator decides`"]:::legend
    end
    question --> listed
    listed -->|YES| you
    listed -->|NO| routine
    routine -->|YES| once
    routine -->|UNSAFE| deny
    routine -->|UNCLEAR| unsure
    linkStyle 1,5 color:#bf4520,stroke:#bf4520,stroke-width:1.5px

    style canvas fill:#f5f5f5,stroke:#dcdde2
    style body fill:none,stroke:none
    classDef default fill:#ffffff,stroke:#2d3142,color:#2d3142
    classDef subtle fill:#ececec,stroke:#7a8399,color:#2d3142
    classDef external fill:#e4e5ea,stroke:#4f5d75,color:#2d3142
    classDef focal fill:#faeae3,stroke:#bf4520,color:#2d3142,stroke-width:1.5px
    classDef legend fill:none,stroke:none,color:#4f5d75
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
