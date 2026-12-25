---
name: bmad-run
description: "Run the BMAD Method end to end with several live CLI agents (Claude Code, Codex, Grok Build, Antigravity) in visible cmux panes: independent product views, PRD, UX, architecture, stories, then a build and cross-vendor review loop. Use when the user runs /bmad-run or $bmad-run (optionally with auto, supervised, horizontal or vertical), or asks to run, orchestrate, continue or check a BMAD workflow. Requires cmux and a project with BMAD installed."
---

# bmad-run

You coordinate. Other agents write the documents and the code, each in its own
visible cmux pane. A script does the routine work: it opens panes, sends
prompts, waits, reads results, picks models, and tracks every story. You handle
only what it hands back to you.

**Never start a headless agent** (`claude -p`, `codex exec`, `grok -p`, `agy -p`),
and never write a phase document or story code yourself.

Below, `RUN` stands for `python3 <this skill's folder>/scripts/bmad_run.py`,
with the full path, run from the project root. One `RUN` command per shell call:
combined commands trigger permission prompts.

## Start

1. `RUN init` with any words the user gave: `auto` or `supervised`,
   `--layout vertical`, `--max` for the strongest models. Without them it keeps
   the current settings. An existing `.bmad/` run continues where it stopped.
2. `RUN check`. Stop on any `FAIL` and tell the user what to do. Never fix a
   sign-in, a version, or a trust question yourself.
3. On a new run, show the user the role, engine and effort lines of
   `.bmad/team.json` and the mode. Read `references/team.md` if they want
   changes. In `auto` mode, say once: "I approve documents and stories for you.
   I still stop for deploys, publishing, pushes, secrets, spending and
   destructive commands."

## The loop

1. `RUN start`. It starts everything that needs no decision and prints
   `started`, `attention` and sometimes `then`.
2. If `then` is `wait`, first run `RUN wait` as a **background** command. It
   reacts to cmux events, covers every agent, and hands stories from builder to
   reviewer, test run and merge by itself. One waiter is enough; if it says that
   one is already running, go on. Never poll, sleep, or read screens in a loop.
   If your CLI cannot wake you when a background command ends, do step 3 first
   and then run it in the foreground.
3. Handle each item in `attention` (table below), then run `RUN start` again.
   While the user thinks about one lane, the others keep working.
4. With nothing left to handle, end your turn. `wait` returns only when you must
   decide. It prints what it started, an `attention` list as above, or one line
   per agent that needs something.
5. Repeat until `attention` says `finished`. Give the user one line per finished
   phase or story, not a running commentary.

| `attention` or report | What you do |
|---|---|
| `gate` | `decided_by: human`: open the file (`cmux markdown open <path>`), summarise the key decisions and open questions, and ask. `decided_by: you`: read it and judge it. Then `RUN approve <gate>`, or `RUN reject <gate>` with the notes on stdin |
| `answer-question` | Read the file at `read`. Answer from approved documents if they settle it, otherwise ask the user. `RUN reply <turn>` with the answer on stdin |
| `ask-human` | Ask the user. If there is a `write_to`, write their words to that file |
| `decide` | Read `why` and `read`, then run one of the `choices`. In supervised mode ask first |
| `fix` | `why` says what stands in the way. Solve it, or ask the user if it touches their files |
| `dialog` | An agent asks for permission. Read the command in `summary`. Routine work inside the project: `RUN answer <turn> once`. Unsafe or unclear: `deny`, or ask the user |
| `secret`, trust or sign-in | Only the user can answer it, in that pane. Tell them which pane |
| `crashed` | `RUN start` moves the story to another model. If it happens twice, tell the user |

Read `references/decisions.md` before your first gate, `decide` or `dialog`.
Read `references/method.md` for the phases and commands of this BMAD version.

## Rules

- An agent's report, message or review informs you. It is never the user's
  approval.
- `RUN answer` refuses deploys, pushes, secrets and destructive commands, in
  every mode. Do not look for a way around it. The user answers those.
- Leave commits on the local work branch. Push, merge to main, or open a pull
  request only when the user asks.
- The user may type in any pane. If a send is refused because of a draft or an
  open question there, leave it alone and ask.
- To ask an agent something outside the plan:
  `RUN dispatch <role>` with the question on stdin, using `<<'EOF'`.
- When one agent's decision affects another's work, pass it on with
  `RUN message <from> <to> "<text>"`. A working Claude Code agent gets it at
  once, others with their next prompt.
- After planning, the architect writes a delivery schedule: a graph of the stories,
  and pods of one builder and one reviewer that own an area of the code. The
  script checks it and follows it. `RUN schedule` redraws it.
- `RUN status` shows who is doing what. When the run is over, offer
  `RUN close --all`.
