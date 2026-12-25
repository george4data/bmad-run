"""BMAD Method 7.x: phases, tickets and results."""
import os
import re

import common
import runstate as rs

NAME = "v7"
INDEPENDENT = True     # tickets.py lists only stories whose prerequisites are done
ROLES = {"analyst": ("standard", "high"), "pm": ("strong", "high"), "ux": ("standard", "high"),
         "architect": ("strong", "high"), "po": ("standard", "high"), "dev": ("strong", "high"),
         "reviewer": ("strong", "high")}
SKILLS = {"analyst": ("bmad-agent-analyst",), "pm": ("bmad-agent-pm", "bmad-facilitate"),
          "ux": ("bmad-agent-ux-designer",), "architect": ("bmad-agent-architect",),
          "po": ("bmad-agent-po",), "dev": ("bmad-agent-dev",), "reviewer": ("bmad-code-review",)}


# --- install ----------------------------------------------------------------

def check(root):
    major, version = common.v6_or_v7(root)
    if major == "6":
        return [("FAIL", "this project uses BMAD %s. Stay on bmad-run's v6 branch, or back up "
                 "_bmad/ and the output folder and run `/bmad migrate` yourself" % version)]
    if not major:
        return [("FAIL", "BMAD 7 is not installed here: npx bmad-method install, then /bmad setup")]
    out = [("ok", "BMAD %s" % version)]
    if not os.path.exists(os.path.join(root, "_bmad/method/scripts/tickets.py")):
        out.append(("FAIL", "_bmad/method/scripts/tickets.py is missing; run /bmad setup"))
    else:
        try:
            if not _initiative(root):
                out.append(("warn", "no active initiative; run /bmad to create or choose one"))
        except RuntimeError as e:
            out.append(("FAIL", str(e)))
    return out


def setup(root):
    return []


# --- folders ----------------------------------------------------------------

def _initiative(root):
    return common.config(root).get("core", {}).get("active_initiative")


def output_folder(root):
    out = common.config(root).get("core", {}).get("output_folder") or "_bmad-output"
    return common.git_root_output(root, out)


def _home(root):
    active = _initiative(root)
    if not active:
        raise RuntimeError("no active initiative; the human creates one with /bmad")
    return output_folder(root) + "/" + active


def find(root, patterns):
    return common.newest(root, patterns)


def tickets(root, *args):
    return common.uv(root, os.path.join(root, "_bmad/method/scripts/tickets.py"),
                     "--project-root", root, *args)


# --- planning ---------------------------------------------------------------

def phases(root, s):
    home = _home(root)
    prd = home + "/prd-*/*.md"
    out = []
    if not find(root, prd) or "views" in s["phases"]:
        out += common.idea_phases("analyst")
    out += [
        {"id": "prd", "title": "PRD", "roles": ["pm"], "artifact": prd, "gate": True},
        {"id": "ux", "title": "UX design", "roles": ["ux"], "gate": True,
         "artifact": [home + "/ux-*/EXPERIENCE.md", home + "/ux-*/*.md"]},
        {"id": "architecture", "title": "architecture", "roles": ["architect"], "gate": True,
         "artifact": [home + "/arch-*/*.md"]},
        {"id": "tickets", "title": "epics and refined stories", "roles": ["po"], "gate": True,
         "artifact": [home + "/tickets/tickets.toml"]},
    ]
    return out


SKILL_OF = {"prd": "bmad-agent-pm", "ux": "bmad-agent-ux-designer",
            "architecture": "bmad-agent-architect", "tickets": "bmad-agent-po"}
TASK = {
    "prd": "Create the PRD for the active initiative.",
    "ux": "Create the UX contracts (DESIGN.md and EXPERIENCE.md) for the active initiative.",
    "architecture": "Create the architecture spine for the active initiative.",
    "tickets": "Write the initiative ticket from the approved documents, slice it into epics and "
               "stories, and refine every story of the first epic. Leave a story `refined: false` "
               "only when a product question is still open, and list those questions.",
}


def phase_prompt(root, s, ph, role, engine):
    if ph["id"] in ("views", "direction"):
        return common.idea_prompt(root, s, ph, role)
    known = [find(root, p.get("artifact")) for p in phases(root, s)]
    known = [k for k in dict.fromkeys(known) if k and k != find(root, ph.get("artifact"))]
    inputs = "\nInputs, already approved:\n" + "\n".join("- `%s`" % k for k in known) if known else ""
    notes = s["phases"].get(ph["id"], {}).get("notes")
    return "%s\n%s%s%s" % (common.skill_call(engine, SKILL_OF[ph["id"]], TASK[ph["id"]]),
                           common.UNATTENDED, inputs, "\nChange requested: " + notes if notes else "")


# --- tickets ----------------------------------------------------------------

def units(root, s):
    """Tickets with nothing in front of them. BMAD's script decides readiness."""
    out = []
    for t in tickets(root, "next").get("ready_to_start", []):
        spec = t.get("file")
        out.append({"id": t["ref"], "title": t["title"], "human_work": bool(t.get("hitl")),
                    "spec_checkpoint": bool(t.get("plan_checkpoint")) and not t.get("refined"),
                    "done_checkpoint": bool(t.get("done_checkpoint")) or t.get("risk") == "high",
                    "spec": spec})
    return out


def stories(root):
    """Every ticket with the order BMAD already records, as `<epic>.<id>` references."""
    rows = [t for t in tickets(root, "status")["tickets"] if t["state"] != "dropped"]
    known, epics = {t["ref"] for t in rows}, {}
    for t in rows:
        epics.setdefault(t["epic"], []).append(t["ref"])
    out = []
    for t in rows:
        after = []
        for a in t["after"] + t.get("gated_by", []):
            if a in epics:                         # the whole epic comes first
                after += epics[a]
            else:                                  # a bare number is a sibling
                after.append("%s.%s" % (t["ref"].rsplit(".", 1)[0], a) if isinstance(a, int) else a)
        out.append({"id": t["ref"], "title": t["title"], "done": t["state"] == "done",
                    "after": [a for a in dict.fromkeys(after) if a in known]})
    return out


def build_prompt(root, uid, u, engine, job):
    task = ("auto. Build ticket %s and nothing else. workflow.interactive=false "
            "workflow.orchestrator=false workflow.review=none workflow.commit=local. "
            "A reviewer from another vendor follows." % uid)
    if job == "plan":
        task += " Halt after planning."
    note = common.revision_note(u)
    return common.skill_call(engine, "bmad-agent-dev", task) + ("\n" + note if note else "")


def build_result(root, turn, final=False):
    uid = turn["unit"]
    where = turn["cwd"]
    row = tickets(where, "find", uid)
    path = row.get("plan")
    if not path or not os.path.exists(path) or os.path.getmtime(path) < turn["sent"]:
        return None
    meta = common.frontmatter(path)
    status = meta.get("status")
    wanted = "ready-for-dev" if turn.get("check") == "plan" else "built"
    if status not in (wanted, "blocked"):
        return None
    with rs.edit(root) as s:
        if uid in s["units"]:
            s["units"][uid].update(spec=row.get("story_file") or path, result_file=path)
    if status == wanted:
        return {"state": "done", "path": path, "summary": "ticket %s is %s" % (uid, status)}
    return {"state": "blocked", "path": path, "summary": meta.get("blocked_reason") or "blocked"}


def reset(root, uid, u):
    """The failed attempt left with its branch; the ticket goes back to the queue."""
    where = u.get("cwd") or root       # a lane keeps the ticket in its own copy
    path = tickets(where, "find", uid).get("plan")
    if path and common.frontmatter(path).get("status") == "blocked":
        tickets(where, "mark", uid, "ready-for-dev")


def review_prompt(root, uid, u, engine, again):
    extra = "- What the builder verified, and what it could not: `%s`." % u["result_file"] \
        if u.get("result_file") else ""
    return common.review_prompt(uid, u, again, common.BROAD_LENSES.replace(
        "The builder already checked its own tests and its reading of the intent.",
        "No other review happens, so also check each requirement against the code and its test."),
        extra)


def fix_prompt(root, uid, u):
    return common.fix_prompt(uid, u)


def mark_started(root, uid):
    pass  # Amelia marks her own ticket


def mark_done(root, uid, u):
    tickets(root, "mark", uid, "done")


def closing(root, s):
    """Unrefined stories, blocked tickets, then a retrospective per finished epic."""
    n = tickets(root, "next")
    if n.get("ready_to_refine"):
        refs = ", ".join(t["ref"] for t in n["ready_to_refine"])
        return [{"do": "decide", "why": "stories need refining before they are built: " + refs,
                 "choices": "redo tickets (say which stories to refine) | stop here"}]
    stuck = [t for t in n.get("blocked", []) if t["ref"] not in s["units"]]
    if stuck:
        return [{"do": "decide", "why": "tickets that cannot start: " + ", ".join(
            "%s (%s)" % (t["ref"], t.get("blocked_reason") or "waits on %s" % t.get("waiting_on"))
            for t in stuck), "choices": "unblock them | stop here"}]
    return []
