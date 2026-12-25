# BMAD 6.12 and later 6.x

`RUN start` goes through these phases in order. A phase whose document already
exists goes straight to its gate.

| Phase | Role and skill | Result | Gate |
|---|---|---|---|
| `views` | analyst, pm, architect, separately | one reply each | |
| `direction` | analyst | `.bmad/direction.md` | yes |
| `prd` | pm, `bmad-prd` | `planning-artifacts/prds/*/prd.md` | yes |
| `ux` | ux, `bmad-ux` | `ux-designs/*/DESIGN.md`, `EXPERIENCE.md` | yes |
| `architecture` | architect, `bmad-architecture` | `architecture/*/ARCHITECTURE-SPINE.md` | yes |
| `epics` | pm, `bmad-create-epics-and-stories` | `epics.md` | |
| `sprint` | pm, `bmad-sprint-planning` | `sprint-status.yaml` | yes |
| `priorities` | pm | one reply | |
| `schedule` | architect | `schedule.json`, shown as `.bmad/schedule.md` | yes |
| stories | dev, `bmad-build-auto`, then reviewer | `spec-<story>.md`, commits | per story, see below |

- No user interface: `RUN skip ux`. An idea that needs no discussion:
  `RUN skip views` and `RUN skip direction`.
- The schedule says what each story needs, which pod takes it and which stories
  must not overlap. BMAD 6 records no such order. It is made once, for three or
  more open stories; `RUN skip schedule` leaves it out and builds in BMAD's order.
- At the `sprint` gate, the summary starts with the readiness verdict. On
  CONCERNS, show them to the user in supervised mode.
- **Story lists from `bmad-spec`:** when `<output>/specs/*/stories.yaml` exists,
  its stories are built and the planning phases are left out. `spec_checkpoint`
  and `done_checkpoint` become gates. BMAD makes this list only in a
  conversation with the user, so the user runs that step in a pane.
- Two of the builder's own review checks are turned off in
  `_bmad/custom/bmad-build-auto.user.toml`, because the reviewer covers them.
- When an epic is finished, `start` offers its retrospective. Send
  `bmad-retrospective -H <epic>` with `RUN dispatch pm`, then
  `RUN skip retro-<epic>`.

Also useful with `RUN dispatch`: `bmad-correct-course` (pm) for a change that
affects several documents, `bmad-deep-recon` (analyst) for research,
`bmad-project-context` (analyst) for an existing code base, and
`bmad-qa-generate-e2e-tests` (dev). Tell the agent to run headless.
