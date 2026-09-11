# Orchestration Manual — exact cmux recipes

This file is authoritative for how the orchestrator talks to cmux. Use these
recipes verbatim (substitute the bracketed values). All commands assume cmux is
on PATH and `CMUX_WORKSPACE_ID` is set (cmux sets it automatically inside its
terminals; the orchestrator inherits it).

Refs vs UUIDs: cmux accepts short refs (`window:1`, `workspace:2`, `surface:3`)
or UUIDs. Capture UUIDs when you spawn (pass `--id-format both`) and store them
in `.bmad/run-state.json` so refs surviving renumbering doesn't bite you.

---

## R0. Discover where you are

```bash
cmux identify --no-caller --id-format both     # current window/workspace/surface
cmux list-workspaces
cmux list-panes
cmux list-pane-surfaces
```

The orchestrator's own surface is `CMUX_SURFACE_ID`. Don't send prompts to
yourself.

---

## R0b. The cmux hierarchy (get this right or layout breaks)

```
Window
 └── Workspace      <- a sidebar entry; the UI calls these "tabs". ⌘1–⌘9 to jump.
      └── Pane      <- a split region (⌘D right / ⌘⇧D down)
           └── Surface  <- a tab WITHIN a pane (its own little tab strip)
                └── Panel <- terminal or browser content
```

Key consequences for layout:
- **One workspace == one project** (sidebar tabs are projects, not phases). All
  agents live as panes in the SAME workspace the orchestrator runs in. Never
  create a second workspace for a phase — see R1.
- **Agents = panes** (visible side-by-side / stacked splits) so the human can
  watch them all at once. Panes idle between phases; they are NOT torn down.
- **Surfaces (in-pane tabs)** are for secondary views of one agent (e.g. a log tab
  or a browser tab beside that agent's session) — not for separate agents.
- `--workspace` targets a sidebar tab; `--pane`/`--surface` target regions inside it.
- All layout verbs take `--focus false` — NEVER steal the human's focus while
  building layout in the background.

## R1. The layout — horizontal or vertical panes in the PROJECT'S workspace

**One workspace == one project** (the sidebar lists projects you run in parallel).
The orchestrator already runs inside the project's workspace, so build all agents
as visible split PANES in **that same workspace** — never spin a second workspace.
Horizontal is the default: orchestrator left, agents in a 3x2 grid (at most
three agent columns):

```
Workspace: <project>
┌────────────┬───────┬─────────┬──────────┐
│ orchestr.  │ PM    │ Analyst │ Architect │   (orchestrator keeps the far-left pane)
│ (you)      ├───────┼─────────┼──────────┤
│            │ UX    │ Dev     │ Reviewer  │
└────────────┴───────┴─────────┴──────────┘
```

Vertical mode puts the orchestrator on top and agents in a 2x3 grid:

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

> **Do NOT build the grid with `new-workspace --layout` or `--command`.** A pane
> whose `command` launches `claude`/`codex`/`grok`/`agy` becomes a cmux *agent* surface and is not
> reliably drivable as a terminal. Instead make plain TERMINAL panes with
> `new-split`, then TYPE the engine in with `cmux send "claude"` + Enter (the
> proven-drivable path). And see R1c — every op needs `--workspace`.

Build it with `scripts/layout.sh grid "$PWD" horizontal` or
`scripts/layout.sh grid "$PWD" vertical` (phase subsets:
`brainstorm|design|dev`).
It splits panes off the orchestrator's own pane (only the first split shrinks it),
launches each engine by typing it in, switches model, loads persona, renames tabs,
sets status, and prints `WORKSPACE=` + a `ROLE=/SURFACE=` line per agent. Manual:

```bash
WS="$CMUX_WORKSPACE_ID"
# top row (first split off the orchestrator; rest subdivide the agent area):
A=$(cmux new-split right --workspace "$WS" --surface "$CMUX_SURFACE_ID" --focus false --id-format both)
B=$(cmux new-split right --workspace "$WS" --surface <A-ref> --focus false --id-format both)
# ... then split DOWN from each column for row 2. Capture each new surface ref.
cmux send --workspace "$WS" --surface <ref> 'claude'; cmux send-key --workspace "$WS" --surface <ref> Enter
```

For vertical mode, the first agent split is `down` from the orchestrator, the
second is `right` from that first agent, and remaining agents split `down` in
two-column row-major order. Persist `layout.orientation` in run-state so resume
and replacement panes retain the selected topology.

## R1c. Surface addressing — ALWAYS pass `--workspace` (hard rule)

cmux surface refs (`surface:N`) are **reused across workspaces**, and a bare UUID
without context also fails. Every surface op (`send`, `send-key`, `read-screen`,
`rename-tab`, `set-status`, `new-split --surface`) MUST carry `--workspace <ws>`
(or `--window`). If you omit it, cmux errors with the **misleading** message
**`invalid_params: Surface is not a terminal`** — that almost always means "handle
didn't resolve in this context", NOT that the surface is non-terminal. Store the
owning workspace alongside each surface in run-state and pass it every time. The
helper scripts auto-include `--workspace "$CMUX_WORKSPACE_ID"`.

Layout knobs you may use:
- Stack vs side-by-side: `new-split down` (stacked, good for a log/reviewer under
  dev) vs `new-split right` (side-by-side).
- Rebalance/zoom is a human UI action; for automation just place panes and leave
  sizing to the user. If you must resize: `cmux resize-pane --pane <ref> -R --amount <n>`.
- Reorder panes/surfaces: `cmux reorder-surface` / `cmux move-surface`.
- A secondary view for one agent (e.g. browser next to Reviewer): add a SURFACE in
  that agent's pane, not a new pane: `cmux new-surface --pane <ref> --type browser --focus false`.

## R1b. Launch the role's CLI — provider-specific model + effort configuration

**Set the model and reasoning effort when you launch, not afterwards.** Claude,
Grok, and Agy take `--model` + `--effort`; Codex takes `--model` plus the config
override `-c model_reasoning_effort=...`:

```bash
cmux send --workspace <ws> --surface <ref> "claude --model 'claude-opus-5' --effort xhigh"
cmux send --workspace <ws> --surface <ref> "GROK_DEFAULT_SELECTED_PERMISSION=allow_once grok --model 'grok-4.6' --effort xhigh"
cmux send --workspace <ws> --surface <ref> "codex --no-alt-screen --model 'gpt-5.6-sol' -c 'model_reasoning_effort=\"xhigh\"' --sandbox workspace-write --ask-for-approval on-request"
cmux send-key --workspace <ws> --surface <ref> Enter
```

Why launch flags rather than the `/model` slash command:

- It is the **only** way to pin reasoning effort at spawn time.
- It accepts **pinned model IDs** (`claude-opus-5`, `claude-opus-5[1m]`); claude's
  `/model` slash command is alias-only.
- It's one command with no dialog to race — no picker navigation, no settle loop.
- **agy now has a real `--model`** (`agy models` lists the valid IDs), so its old
  `/model` picker-index dance is gone. Effort is baked into agy's Gemini slugs
  (`gemini-3.6-flash-high`); `picker_index` survives only as a legacy fallback for
  an agy role that has no `model`.

Effort values — **claude:** `low|medium|high|xhigh|max`; **grok:**
`low|medium|high|xhigh` (`max` clamps to `xhigh`); **agy:** `low|medium|high`
(higher values clamp to `high`); **Codex:** model-specific
`low|medium|high|xhigh|max|ultra`. Guidance: architect `xhigh`, dev `high`, pm `high`, analyst/ux `medium`,
scrummaster/orchestrator `low`.

Grok launches also prefix `GROK_DEFAULT_SELECTED_PERMISSION=allow_once` so the
permission card's default row is allow-once, not "Always allow on all sessions"
(grok's stock default — never confirm that row).

Codex launches always use `--no-alt-screen` so terminal scrollback survives for
sentinel parsing. Author roles use `--sandbox workspace-write
--ask-for-approval on-request`; reviewers use `--sandbox read-only
--ask-for-approval never`. Never use Codex's dangerous bypass flag.

`scripts/model_flags.sh <engine> [model] [effort]` builds the flag string from
`team.json` (it quotes `[1m]` IDs and resolves agy's effort suffixes);
`scripts/layout.sh` and `scripts/spawn_role.sh` both call it. Validate the whole
team up front with `scripts/check_models.sh` (also run by preflight) — a bad model
ID does NOT fail a launch, the CLI just boots on something else.

**Changing model/effort mid-run** (the session is already live, so flags are out):
send the slash commands and let it settle —
`'/model claude-opus-5'` and `'/effort xhigh'`; in Codex use `/model` and
`/reasoning`. This is also how the ORCHESTRATOR
puts itself on its cheap model: it was already running when `/bmad-run` started,
so it can't be relaunched with flags (`orchestrator.switch_model_in_session`).

Then load the persona:
`cmux send --workspace <ws> --surface <ref> '<persona_skill>'` + Enter

For Codex, explicit skills require a `$` prefix: `$bmad-agent-pm`,
`$bmad-code-review`, and so on. The helpers add it for `persona_skill`; later
workflow prompts must add it themselves.

Name the tab so the sidebar is readable:
`cmux rename-tab --surface <ref> "PM (John)"`  (or `rename-workspace` for the group).
Set a per-role status badge: `cmux set-status role "PM" --surface <ref>`.

Use `scripts/spawn_role.sh <role> <engine> <cwd> [model] [persona] [launch_flags] [effort]`
which wraps spawn+launch(model+effort)+persona+rename and writes the surface UUID
into run-state. Use `scripts/layout.sh <phase>` to build a whole phase at once.

---

## R2. send_prompt — type a prompt into a live agent

Short prompt (no tricky characters). Note the mandatory `--workspace` (R1c):

```bash
cmux send     --workspace <ws> --surface <ref> "Your prompt text here"
cmux send-key --workspace <ws> --surface <ref> Enter
```

Long or multi-line prompt — DO NOT paste it raw (newlines/escaping break TUIs and
some send Enter mid-text). Instead write a file and tell the agent to read it:

```bash
# Write IN-TREE (.bmad/prompts), not /tmp, so the agent doesn't get an
# "outside workspace" read prompt. NO suffix after the X's (macOS mktemp returns
# `…XXXXXX.md` literally). Prefer the helper, which handles all of this.
mkdir -p .bmad/prompts
PROMPT_FILE="$(mktemp .bmad/prompts/bmad-prompt.XXXXXX)"
cat > "$PROMPT_FILE" <<'EOF'
<the long multi-line prompt / digest / relayed findings>
EOF
cmux send     --workspace <ws> --surface <ref> "Read the instructions in $PROMPT_FILE and act on them."
cmux send-key --workspace <ws> --surface <ref> Enter
```

`scripts/send_prompt.sh <surface> <text-or-@file>` picks short vs file mode
automatically (always passing ABSOLUTE file paths — the agent pane may have a
different cwd) AND appends the **sentinel output contract**: the agent is told
to wrap its final answer between `BMAD_REPLY_BEGIN` and `BMAD_REPLY_END` lines
(or print `BMAD_BLOCKED: <reason>` if stuck). Markers are plain tokens because
the TUI's markdown renderer mangles angle-bracket markers (verified). Always use
the script — the contract is what makes `read_reply.sh` return clean, complete
answers instead of scraped TUI chrome. Set `BMAD_NO_SENTINEL=1` only for
fire-and-forget nudges ("continue", "1") where no reply needs parsing.

---

## R3. Turn-completion detection — events (Claude/Codex) + polling (Grok/Agy)

**Claude roles need NO hook setup** — the cmux Claude wrapper (Claude Code
integration, on by default) fires `agent.hook.Stop` / `agent.hook.PermissionRequest`
/ `agent.hook.SessionEnd` events the instant state changes, and registers each
session in `~/.cmuxterm/claude-hook-sessions.json` (session → surfaceId,
workspaceId, lifecycle running/idle/needsInput). Verified facts the implementation
relies on:

- Events carry **both** `session_id` and `surface_id` (re-verified 2026-09-11;
  an earlier note here claimed `surface_id` is null, which was stale and forced
  a detour through the sessions file — a detour codex can never satisfy, since
  that registry is Claude-only). Match `surface_id` first, fall back to
  `session_id`. Still store each role's **surface UUID** in run-state: events and
  the sessions file both key by UUID, not `surface:N` refs.
- A hook fires **twice** per event — `"phase":"received"` then
  `"phase":"completed"`. Match only the first, or a stale completed-frame from
  the previous turn will report the current turn done.
- **Never resolve a `surface:N` ref with `cmux list-pane-surfaces`** — it is
  *pane*-scoped and returns only the caller's own pane, so it cannot see a
  sibling agent pane (1 line against a 4-agent workspace). Use
  `cmux tree --id-format both`, and match the ref on a **word boundary** or
  `surface:1` will swallow `surface:13`. An empty UUID here silently disables the
  events path for every sibling pane — this was the bug behind bmad-run
  appearing to poll despite the event stream working.
- The events stream redacts `tool_input`; the FULL `toolInputJSON` for a
  permission request is in `~/.cmuxterm/workstream.jsonl` (match by session /
  requestId). Classify §5 decisions from that, not from screen text.
- `cmux events` IGNORES a closed pipe (EPIPE) — naive piping orphans one
  listener per call. `await_idle.sh` runs it against a FIFO with the PID
  captured and kills it on exit. Do not hand-roll event consumption; use the
  script.
- Heartbeat frames (~15s) keep the stream non-silent so deadline checks always
  run; heartbeats do NOT count toward `--limit`.
- Caveat: a session resumed by cmux after an app relaunch may come back WITHOUT
  hook wiring (bare `claude --resume`). It still emits events keyed by
  `surface_id`, and `await_idle.sh` additionally samples the screen on every
  heartbeat, so an unregistered session resolves rather than hanging to its
  deadline. Screen evidence may only ever conclude idle / needs_input there; a
  **crashed** verdict stays with `agent.hook.SessionEnd`, which cannot be
  misread.
- `await_idle.sh` does one cheap `read-screen` before subscribing: if the pane is
  already settled at call time there is no event still coming, and waiting for
  the first ~15s heartbeat to notice is pure latency.
- Idle markers drift with the TUI. Current Claude Code renders its idle status
  bar as `⏵⏵ auto mode on (shift+tab to cycle) · ← for agents`; none of the older
  markers (`? for shortcuts`, `Type a message`, `╰…╯`) appear, so an idle Claude
  pane went unrecognised on **both** paths until 2026-09-11.
  `shift+tab to cycle` is the stable one — it shows in every permission mode.
- A bare shell prompt means the agent process is GONE, but judge it on the
  **last non-empty line only**, and only when no TUI chrome is on screen.
  Matching `"$ "` / `"% "` anywhere in a 14-line capture reports healthy panes as
  `crashed (shell prompt)` the moment ordinary output contains a percentage.

**Codex emits `agent.hook.*` events too** (verified 2026-09-11: `source: codex`
with `surface_id` set, while the Claude-only sessions registry knows nothing
about it), so codex roles now take the **events path**, matched by surface.

**agy and grok emit no hook events today** — they use the polling path:
screen-marker heuristics in `await_idle.sh`, 2s interval, 2 consecutive idle
reads. (`cmux hooks grok install` exists if that changes.) grok
still loads `.claude/settings.local.json` permissions + PreToolUse hooks, and
scans `.claude/skills/` for BMAD personas. Codex discovers skills under
`.agents/skills/` and loads project policy from `.codex/hooks.json`. Preflight
runs `sync_codex_skills.sh` to link missing BMAD skills from the existing
provider tree; existing Codex-native skills are preserved.

Grok TUI chrome (verified grok 1.0.5 / cmux 0.64.x): a turn shows
`Waiting for response…` and `Esc:cancel` in the *live* viewport; the composer
box (`╰╯`) stays on screen the whole time, so it is not an idle signal by
itself. The reply lives in scrollback — `read_reply.sh` already uses
`--scrollback`. The footer word `always-approve` is the permission *mode*,
not a prompt; do not match it as `needs_input`.

**Never read the substantive reply until idle is confirmed.**

`scripts/await_idle.sh <surface> [timeout_seconds] [engine]` implements: start event
listener in background, poll in foreground, and return with an exit code:

- **0 idle** — turn complete; read the reply (R4).
- **3 needs_input** — the agent paused on a permission/confirmation prompt. This
  is the #1 cause of apparent "hangs": a sub-agent is its OWN
  `claude`/`codex`/`grok`/`agy`
  session with its OWN prompts, and it sits there until you answer. On exit 3:
  read the screen, classify per SKILL §5, send the keystroke (`answer_prompt`,
  R5), then call `await_idle` again. Loop until you get 0.
- **2 timeout** — do NOT assume done; surface to the human.

So the per-turn pattern is:
```bash
while :; do
  bash "$BR/scripts/await_idle.sh" "$REF" 600 "$ENGINE"; rc=$?
  case $rc in
    0) break ;;                                   # done
    3) # answer the prompt, then keep waiting
       SCREEN="$(cmux read-screen --workspace "$WS" --surface "$REF" --lines 20)"
       # classify (SKILL §5); for a safe action send the approve key:
       cmux send --workspace "$WS" --surface "$REF" '1' ;;   # e.g. "1. Yes" (send, NOT send-key)
    2) notify_human "agent stuck"; break ;;
  esac
done
```

---

## R3b. Fan-out — NEVER block a whole turn watching one pane

**This is the default dispatch pattern. A foreground `await_idle.sh` is the
exception, not the rule.**

A foreground wait consumes the orchestrator's entire turn to watch a *single*
surface. Run a pipeline that way and the orchestrator sits idle for most of it,
round-robin babysitting panes that could have been running together. Worse: the
instant the orchestrator ends a turn, it stops listening entirely — `cmux events`
keeps firing but nothing wakes it, so a sub-agent can finish and sit untouched
until the human happens to look. (Measured on a real run: a ScrumMaster finished
and the orchestrator did not act for ~6 minutes, purely because its turn had
ended.)

The host harness provides the missing push channel: a **background** Bash command
keeps running across turns and **re-invokes the orchestrator when it exits**. So
run the wait in the background and let the agent's own completion wake you.

```bash
# 1. Dispatch.
bash <BR>/scripts/send_prompt.sh "$SURF" .bmad/prompts/<brief>.md

# 2. Arm the wake-up — BACKGROUND, not foreground.
#    (Bash tool: run_in_background: true)
bash <BR>/scripts/await_idle.sh "$SURF" 3600 "$ENGINE"

# 3. Do NOT wait. Dispatch the next agent, or end the turn.
#    When the script exits, the harness re-invokes you with its exit status.
```

Arm one background wait per in-flight agent. Three agents working = three armed
waits = you are woken by whichever finishes first, and can act on it while the
other two keep running.

**Route the wake-up.** A notification tells you a command finished, not which role
it was. Keep the mapping in `run-state.json` as you arm each wait:

```json
"in_flight": {
  "architect":   {"surface": "surface:16", "task": "R73 amendment", "armed_at": "..."},
  "reviewer":    {"surface": "surface:15", "task": "review b3ea301", "armed_at": "..."}
}
```

Clear the entry when you act on it. On resume, anything still in `in_flight` has a
dead wait (the process died with the session) — re-arm it rather than assuming the
agent is still running.

**Handle every exit code, then re-arm.** The wait ends on *any* verdict, not just
completion:

| exit | meaning | orchestrator action |
|---|---|---|
| 0 | turn complete | `read_reply.sh`, act, dispatch the next step |
| 3 | permission prompt | classify per §5, send the key, **re-arm a new background wait** — the agent is still mid-turn |
| 4 | crashed | respawn, replay the prompt, re-arm |
| 2 | timeout | check the screen; re-arm with a longer timeout, or escalate |

Exit 3 is the one that bites: answering a prompt does **not** end the turn, so if
you forget to re-arm you are blind again until the next human message.

**Rules**
- Use a **long** timeout (3600s). The point is to be woken by the agent, not by a
  deadline; a short timeout just re-creates polling.
- **One wait per surface.** Two armed waits on the same pane wake you twice for
  one event and the second read may catch the *next* turn mid-flight.
- This pattern sends a prompt then immediately starts waiting, which is exactly
  the send→await race `await_idle.sh` guards with its two-read confirmation. Do
  not remove that guard.
- Foreground waits are still right when there is genuinely nothing else to do and
  the result gates the very next action — a short confirmation, or the last agent
  in a phase. Prefer background whenever another agent could be working.
- Long test suites: prefer waiting on the **agent**, not the suite. The agent is
  already monitoring its own run and will report when it has the result.

---

## R4. read_reply — read what the agent produced

```bash
# Recent screen (note mandatory --workspace, R1c):
cmux read-screen --workspace <ws> --surface <ref> --lines 60
# Full scrollback when you need the whole answer / a long artifact dump:
cmux read-screen --workspace <ws> --surface <ref> --scrollback --lines 400
```

`scripts/read_reply.sh <surface> [lines]` is sentinel-aware: it returns the LAST
`BMAD_REPLY_BEGIN`…`BMAD_REPLY_END` block (clean text, no TUI chrome), a
`BMAD_BLOCKED: <reason>` line verbatim (react to it!), or the raw screen as
fallback when no markers are present (agy without the contract, human turns).
Use generous `lines` (default 200, scrollback) so the whole block is in range.

For artifacts, ALWAYS prefer reading the file from disk (the agent wrote
`prd.md` etc.) rather than the screen — the reply block is for conversational
content and findings only.

---

## R5. answer_prompt — respond to a sub-agent's permission/confirmation prompt

When `read-screen` shows the agent is asking permission (Claude/Codex tool-use
prompt, grok approval card, agy confirmation), classify it per SKILL.md Section 5, then
send the keystroke the TUI expects.

Claude Code tool-permission prompt (typical): options like
"1. Yes  2. Yes, and always allow…  3. No".

> **`send-key` takes NAMED keys only** (Enter, Up, Down, Tab, Escape) — passing a
> character like `1` or `y` errors with `invalid_params: Unknown key` (verified).
> Characters go through `cmux send` (no Enter needed for menu digits).

```bash
# Approve once (option 1) — send the CHARACTER via `send`:
cmux send --workspace <ws> --surface <ref> '1'
# y/n prompts:
cmux send --workspace <ws> --surface <ref> 'y'
# Arrow-key menus (named keys via send-key):
cmux send-key --workspace <ws> --surface <ref> Down
cmux send-key --workspace <ws> --surface <ref> Enter
```

> **NEVER select a persistent-grant option** ("Yes, and always allow…", "don't ask
> again") — those write a permanent allow rule. Only the human may grant those
> (via Feed or by typing in the pane). The orchestrator sends '1' (once) only.

agy confirmation prompts: similar — read the on-screen options and send the
matching key. If YOLO/`--dangerously-skip-permissions` was set for that role in
team.json, there will be no prompt.

Grok approval cards (verified 1.0.5): numbered, but **1 is YOLO**:

```
1 (○) Yes, and don't ask again for anything (always-approve mode)
2 (●) Yes, proceed
3 (○) No, reject
```

Spawn/layout pin `GROK_DEFAULT_SELECTED_PERMISSION=allow_once` so ● is option 2.
Confirm with `cmux send-key Enter`. NEVER send `'1'` (that's always-approve, the
inverse of Claude). Grok's native YOLO flag is `--always-approve` (Claude-compat
alias `--dangerously-skip-permissions`); `--sandbox` requires a profile
(`read-only` for a reviewer). `--permission-mode default` overrides a user's
global always-approve so a non-yolo grok role still prompts.

Codex roles use the project `.codex/hooks.json`. Its `PermissionRequest` hook
auto-allows only safe bmad-run orchestration commands; unrelated requests fall
through to Codex's normal prompt. Read the visible choices and approve only once.
The paired `PreToolUse` hook hard-denies `sudo`, `rm -rf`, and force-push. A
read-only reviewer with `--ask-for-approval never` remains sandboxed and simply
receives failures for prohibited writes.

If you classify the action as "ask the human" (destructive/out-of-scope):

```bash
cmux notify --title "Approval needed" --body "<agent> wants to: <action>"
# block until the human responds to you, then send the corresponding key
```

If you cannot parse the prompt, do not send anything — show it to the human
verbatim and wait.

---

## R6. Human console / surfacing to the human

- Formatted artifact view with live reload:
  `cmux markdown open <path> --focus true`
- Desktop + sidebar notification:
  `cmux notify --title "<t>" --subtitle "<s>" --body "<b>" --surface <ref>`
- Live status per role (shows in sidebar):
  `cmux set-status role "implementing" --surface <ref> --color "#3b82f6"`
  `cmux clear-status role --surface <ref>`
- Progress bar for the whole run:
  `cmux set-progress 0.45 --label "Architecture review"`
  `cmux clear-progress`
- Log a coordination event:
  `cmux log --level info --source bmad-run "Phase planning complete" `

---

## R7. Relay pattern (agent A → orchestrator → agent B)

Agents never see each other's panes. To pass A's output to B:

```bash
A_REPLY="$(scripts/read_reply.sh <A-surface> 200)"
# digest/trim A_REPLY yourself (you're the cheap routing model), then:
scripts/send_prompt.sh <B-surface> "@-" <<EOF
Context from {A's role}:
$A_REPLY

As {B's role}, do: ...
EOF
```

Keep each relayed digest tight — you control every agent's context window, so
don't dump raw scrollback between them.

---

## R8. Teardown / pause (single project workspace)

All agents are panes in the ONE project workspace, so teardown is per-pane:

- Pause a role (keep it alive for resume): stop sending to it; record `paused`
  in run-state. Idle panes cost nothing — prefer pausing over closing, since a
  closed pane loses the agent's session context.
- Close a single agent's pane only when its role is finished for the whole
  project (e.g. Analyst after planning is approved):
  `cmux close-surface --workspace <ws> --surface <ref>`
- NEVER call `close-workspace` on the project workspace — it hosts the
  orchestrator and the human's terminal.
- Never close a surface with unsaved or unapproved work, or mid-turn activity.
  Verify with `read-screen` first.
- Keep `scrummaster`/`dev`/`reviewer` panes open across the whole implementation
  phase (reused every story); only close them at project end or on request.

---

## Failure handling quick table

| Symptom | Action |
|---|---|
| `await_idle` times out | notify human; do not assume completion |
| `invalid_params: Surface is not a terminal` | usually a missing context, NOT a real non-terminal: re-issue with `--workspace <ws> --surface <ref>` (R1c). Only if it persists with correct workspace was the surface launched via `--command`/`--layout` (rebuild it as a plain terminal + `send` the engine) |
| surface ref invalid after resume | re-resolve via `cmux tree --workspace <ws> --id-format both` (NOT `list-pane-surfaces` — that only sees the caller's own pane); update run-state |
| agent crashed (shell prompt instead of TUI) | respawn via R1, replay last prompt, note in log |
| permission prompt unparseable | surface verbatim to human, block |
| event stream drops | `--reconnect` + `--cursor-file`; polling fallback covers gap |
| two agents need to talk "directly" | they can't — use R7 relay |
