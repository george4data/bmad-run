# BMAD 7

`RUN start` goes through these phases in order. A phase whose document already
exists goes straight to its gate. Documents live in the active initiative's
folder, `_bmad-output/<initiative>/`.

| Phase | Role and agent | Result | Gate |
|---|---|---|---|
| `views` | analyst, pm, architect, separately | one reply each | |
| `direction` | analyst (Mary) | `.bmad/direction.md` | yes |
| `prd` | pm (John) | `prd-*/` | yes |
| `ux` | ux (Sally) | `ux-*/` | yes |
| `architecture` | architect (Winston) | `arch-*/` | yes |
| `tickets` | po (Sofia) | `tickets/tickets.toml`, refined stories | yes |
| `priorities` | pm | one reply | |
| `schedule` | architect | `schedule.json`, shown as `.bmad/schedule.md` | yes |
| stories | dev (Amelia), then reviewer | `<story>-result.md`, commits | per story, see below |

- **No active initiative:** the user creates or chooses one with the `bmad`
  skill. `RUN check` warns about it.
- No user interface: `RUN skip ux`. An idea that needs no discussion:
  `RUN skip views` and `RUN skip direction`.
- BMAD's `tickets.py` decides which stories are ready, so dependencies are kept.
- The schedule adds what tickets do not record: the pod for each story, the files
  it changes, and which stories must not overlap. It is made once, for three or
  more open stories; `RUN skip schedule` leaves it out.
- Amelia runs in `auto` mode with her own review turned off, because the
  reviewer from another vendor does it. She stops at `built`. The driver marks a
  ticket `done` only after the review is approved.
- `plan_checkpoint`, `done_checkpoint` and `risk = "high"` become gates. A story
  marked `hitl` comes back to you as `ask-human`.
- **Stories that still need refining:** send Sofia the ticket numbers with
  `RUN dispatch po` (`bmad-agent-po`, headless, "refine 1.3 and 1.4"). The next
  `RUN start` picks them up.
- **A BMAD 6 project:** never migrate it. The user backs up `_bmad/` and the
  output folder and runs `/bmad migrate`, or stays on the `v6` branch.
- **Parallel stories** (`"parallel": 2` in `team.json`): only stories without a
  dependency between them, each in its own worktree. A merge conflict comes back
  to you as `fix`.

Also useful with `RUN dispatch`: Sofia for a change in the middle of a run
("this changed, what now"), `bmad-retrospective` (po) when an epic is done,
`bmad-project-context` (analyst) for an existing code base. Tell the agent to
run headless.
