# BMAD Phase Map — triggers, artifacts, gates

The orchestrator drives sub-agents through these phases in order. For each phase:
which role owns it, what skill/trigger to send into that agent's session, the
artifact it produces, and whether it is a human-approval gate.

"Send trigger" = the text the orchestrator types into the agent's live session.
Skills are invoked by name (e.g. `bmad-prd`); agent menu triggers (e.g. `CP`)
work only after that agent's persona is loaded.

**Codex invocation rule:** prefix every explicit skill with `$` in a Codex pane
(`$bmad-prd`, `$bmad-agent-pm`, `$bmad-code-review`). Menu triggers remain bare.
Codex must have those BMAD skills installed under `.agents/skills/`; otherwise
send an inlined brief as described in SKILL §7.

Source of truth: https://docs.bmad-method.org/reference/workflow-map/
Agents: https://docs.bmad-method.org/reference/agents/

---

## Phase 1 — Analysis (greenfield; optional for brownfield)

| Step | Role | Send into session | Produces | Gate |
|---|---|---|---|---|
| Brainstorm round-table (orchestrated, see SKILL §3) | Analyst+PM+Architect | `bmad-agent-analyst` then `BP`; `bmad-agent-pm`; `bmad-agent-architect` | `brainstorming-report.md` | human chooses to converge |
| (opt) Product brief | PM/Analyst | `bmad-product-brief` | `product-brief.md` | no |
| (opt) Research | Analyst | `bmad-market-research` / `bmad-domain-research` / `bmad-technical-research` | research findings | no |
| (opt) PRFAQ challenge | Analyst | `bmad-prfaq` | `prfaq-{project}.md` | no |

Analysis is exploratory; the only real gate is the human deciding the idea is
ready to plan.

---

## Phase 2 — Planning

| Step | Role | Send into session | Produces | Gate |
|---|---|---|---|---|
| Create PRD | PM (John) | `bmad-prd` (intent: create) | `prd.md`, `addendum.md`, `decision-log.md` | **YES** |
| UX design (if UX matters) | UX (Sally) | `bmad-create-ux-design` | `DESIGN.md`, `EXPERIENCE.md`, `.decision-log.md` | **YES** |

`bmad-prd` has three intents — create / update / validate. State the intent in the
prompt or the skill will ask. On a human change request at the gate, relay notes
and re-run with intent `update`.

---

## Phase 3 — Solutioning

| Step | Role | Send into session | Produces | Gate |
|---|---|---|---|---|
| Create architecture | Architect (Winston) | `bmad-create-architecture` | `architecture.md` (with ADRs) | **YES** |
| Epics & stories | PM (John) | `bmad-create-epics-and-stories` | epic files w/ stories | no |
| Implementation readiness | Architect or PM | `bmad-check-implementation-readiness` | PASS / CONCERNS / FAIL | **YES if not PASS** |
| (opt, recommended) Project context | Architect | `bmad-generate-project-context` | `_bmad-output/project-context.md` | no |

Generate `project-context.md` at the end of architecture — it acts as a
constitution for every downstream dev/review step. Pass its path into dev and
reviewer sessions.

---

## Phase 4 — Implementation (per-story loop; see SKILL §7)

| Step | Role | Send into session | Produces | Gate |
|---|---|---|---|---|
| Sprint planning (once) | ScrumMaster | `bmad-sprint-planning` | `sprint-status.yaml` | no |
| Create story | ScrumMaster | `bmad-create-story` | `story-<slug>.md` | no |
| Implement story | Dev (claude/grok/codex) | `bmad-dev-story` (Codex: `$bmad-dev-story`) | working code + tests | optional (high-risk) |
| Code review | Reviewer (prefer a different provider) | agy/inaccessible skill: inlined brief; claude/grok: `bmad-code-review`; Codex: `$bmad-code-review` | approved / changes requested | per-story optional |
| Correct course (mid-sprint change) | PM | `bmad-correct-course` | updated plan/re-route | maybe |
| Sprint status | ScrumMaster | `bmad-sprint-status` | status update | no |
| Retrospective (per epic) | any | `bmad-retrospective` | lessons learned | no |
| (forensic, on demand) | Dev | `bmad-investigate` | `{slug}-investigation.md` | no |

Dev↔review cycle is capped (team.json `max_review_cycles`, default 3). Reviewer
runs adversarially — it must find issues; expect false positives and triage them
(escalate borderline to human). Use a different engine for review than dev so the
reviewer reasons from a fresh model with no access to the dev's reasoning.

---

## Quick Flow (small, well-understood work — skips phases 1–3)

| Step | Role | Send into session | Produces |
|---|---|---|---|
| Quick dev | Dev | `bmad-quick-dev` | `spec-*.md` + code |

Offer this path when the human says the task is small. Still run the dev→review
loop on the output.

---

## Default agent personas (load these when spawning each role)

| Role | Skill to load | Name | Key triggers |
|---|---|---|---|
| Analyst | `bmad-agent-analyst` | Mary | BP, MR, DR, TR, CB, WB, DP |
| PM | `bmad-agent-pm` | John | CP, VP, EP, CE, IR, CC |
| Architect | `bmad-agent-architect` | Winston | CA, IR |
| Dev | `bmad-agent-dev` | Amelia | DS, QD, QA, CR, SP, CS, ER, IN |
| UX | `bmad-agent-ux-designer` | Sally | CU |
| Tech Writer | `bmad-agent-tech-writer` | Paige | DP, WD, US, MG, VD, EC |

If a workflow skill (e.g. `bmad-prd`) is invoked directly it runs without needing
the persona loaded first. Loading the persona is mainly for the brainstorm
round-table and for staying in-character across multiple triggers in one session.

---

## Where artifacts land

BMAD writes outputs under the project (commonly `_bmad-output/` and/or repo root
depending on config). Always confirm the file exists on disk after a phase rather
than trusting the agent's screen. If a phase claims done but no artifact appears,
re-send the trigger and check the agent's permission prompts (it may be blocked).

If unsure what's next at any point, an agent session can run `bmad-help` — it's
context-aware and will recommend the next step based on installed modules.
