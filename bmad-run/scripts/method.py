"""BMAD Method 6.12 and later 6.x: phases, stories and results."""
import glob
import os
import re
import shutil
import subprocess

import common
import runstate as rs

NAME = "v6"
INDEPENDENT = False    # a later story may build on an earlier one
GENERATED = "epic-*-context.md"    # BMAD's notes for its builder; pods write their own
MINIMUM = (6, 12)
ROLES = {"analyst": ("standard", "high"), "pm": ("strong", "high"), "ux": ("standard", "high"),
         "architect": ("strong", "high"), "dev": ("strong", "high"), "reviewer": ("strong", "high")}
SKILLS = {"analyst": ("bmad-product-brief", "bmad-deep-recon", "bmad-project-context"),
          "pm": ("bmad-prd", "bmad-create-epics-and-stories", "bmad-sprint-planning"),
          "ux": ("bmad-ux",), "architect": ("bmad-architecture",), "dev": ("bmad-build-auto",)}
OVERRIDE = "_bmad/custom/bmad-build-auto.user.toml"
OVERRIDE_TEXT = """# Written by bmad-run. The reviewer, from another vendor, covers these two checks,
# so the builder does not pay for them as well. Delete this file to restore them.
[[workflow.review_layers]]
id = "blind-hunter"
name = "Blind Hunter"
instruction = ""

[[workflow.review_layers]]
id = "edge-case-hunter"
name = "Edge Case Hunter"
instruction = ""
"""


# --- install ----------------------------------------------------------------

def check(root):
    major, version = common.v6_or_v7(root)
    if major == "7":
        return [("FAIL", "this project uses BMAD %s; use bmad-run's v7 branch" % version)]
    if not major:
        return [("FAIL", "BMAD is not installed here: npx bmad-method@6 install")]
    if tuple(int(x) for x in version.split(".")[:2]) < MINIMUM:
        return [("FAIL", "BMAD %s is too old; 6.12 or later is needed: npx bmad-method@6 install"
                 % version)]
    return [("ok", "BMAD %s" % version)]


def setup(root):
    target = os.path.join(root, OVERRIDE)
    team = rs.team(root)["roles"]
    if team["dev"]["engine"] == team["reviewer"]["engine"] or os.path.exists(target) \
            or not os.path.isdir(os.path.join(root, "_bmad")):
        return []
    rs.write(target, OVERRIDE_TEXT)
    out = ["wrote  %s (two review checks move to the reviewer)" % OVERRIDE]
    if OVERRIDE in rs.dirty(root):
        out.append("note   %s is not ignored by git; ignore or commit it" % OVERRIDE)
    return out


# --- folders ----------------------------------------------------------------

def folders(root):
    c = common.config(root)
    out = c.get("core", {}).get("output_folder") or os.path.join(root, "_bmad-output")
    bmm = c.get("modules", {}).get("bmm", {})
    return {"output": out,
            "planning": bmm.get("planning_artifacts") or os.path.join(out, "planning-artifacts"),
            "build": bmm.get("implementation_artifacts")
            or os.path.join(out, "implementation-artifacts")}


def output_folder(root):
    return common.git_root_output(root, folders(root)["output"])


def find(root, patterns):
    return common.newest(root, patterns)


# --- planning ---------------------------------------------------------------

def phases(root, s):
    f = folders(root)
    plan = common.git_root_output(root, f["planning"])
    prd = [plan + "/prds/*/prd.md", plan + "/prd.md"]
    specs = spec_stories(root)
    if specs:
        return []          # a bmad-spec story list replaces the planning phases
    out = []
    if "views" in s["phases"] or not find(root, prd + [plan + "/briefs/*/brief.md"]):
        out += common.idea_phases("analyst")
    out += [
        {"id": "prd", "title": "PRD", "roles": ["pm"], "artifact": prd, "gate": True},
        {"id": "ux", "title": "UX design", "roles": ["ux"], "gate": True,
         "artifact": [plan + "/ux-designs/*/EXPERIENCE.md", plan + "/ux-designs/*/DESIGN.md"]},
        {"id": "architecture", "title": "architecture", "roles": ["architect"], "gate": True,
         "artifact": [plan + "/architecture/*/ARCHITECTURE-SPINE.md", plan + "/architecture.md"]},
        {"id": "epics", "title": "epics and stories", "roles": ["pm"],
         "artifact": [plan + "/epics.md", plan + "/epics/*.md"]},
        {"id": "sprint", "title": "readiness check and sprint plan", "roles": ["pm"], "gate": True,
         "artifact": [common.git_root_output(root, f["build"]) + "/sprint-status.yaml"]},
    ]
    return out


SKILL_OF = {"prd": "bmad-prd", "ux": "bmad-ux", "architecture": "bmad-architecture",
            "epics": "bmad-create-epics-and-stories", "sprint": "bmad-sprint-planning"}
TASK = {
    "prd": "Intent: create. Write the product requirements.",
    "ux": "Intent: create. Write DESIGN.md and EXPERIENCE.md for this product.",
    "architecture": "Intent: create. Write the architecture spine. Ask for nothing.",
    "epics": "Write the epics and stories. Set the result to its final status.",
    "sprint": "Check readiness first, then write the sprint status file. Start your answer with "
              "the verdict: PASS, CONCERNS or FAIL. On FAIL do not write the file; report "
              "STATUS: blocked.",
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


# --- stories ----------------------------------------------------------------

STORY = re.compile(r"^(\s+)(\d+-\d+[a-z]?-[^:\s]+):(\s*)([\w-]+)", re.M)
EPIC = re.compile(r"^\s+epic-(\d+)(-retrospective)?:\s*([\w-]+)", re.M)


def _status_file(root):
    return os.path.join(folders(root)["build"], "sprint-status.yaml")


def _sprint(root):
    try:
        with open(_status_file(root)) as f:
            return f.read()
    except FileNotFoundError:
        return ""


def spec_stories(root):
    """Stories from a bmad-spec folder: [(folder, entry)], in order."""
    out = []
    for path in sorted(glob.glob(os.path.join(folders(root)["output"], "specs", "*", "stories.yaml"))):
        for entry in _yaml(path):
            out.append((os.path.dirname(path), entry))
    return out


def _yaml(path):
    code = ("import json,sys;from ruamel.yaml import YAML;"
            "json.dump(YAML(typ='safe').load(open(sys.argv[1])) or [],sys.stdout)")
    p = subprocess.run(["uv", "run", "-q", "--no-project", "--with", "ruamel.yaml", "python", "-c",
                        code, path], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode:
        raise RuntimeError("cannot read %s: %s" % (path, p.stderr.strip()[-200:]))
    return common.json.loads(p.stdout)


def _story_file(folder, sid):
    return common.newest(folder, "stories/%s-*.md" % sid)


def units(root, s):
    """Stories that are not finished, in build order."""
    listed = spec_stories(root)
    if listed:
        return [{"id": "%s/%s" % (os.path.basename(folder), e["id"]), "title": e["title"],
                 "folder": folder, "story": e["id"], "extra": e.get("invoke_dev_with", ""),
                 "spec_checkpoint": bool(e.get("spec_checkpoint")),
                 "done_checkpoint": bool(e.get("done_checkpoint")),
                 "spec": os.path.join(folder, "SPEC.md")}
                for folder, e in listed
                if common.frontmatter(_story_file(folder, e["id"]) or "").get("status") != "done"
                or "%s/%s" % (os.path.basename(folder), e["id"]) in s["units"]]
    return [{"id": key, "title": key.split("-", 2)[2].replace("-", " "), "epic": key.split("-")[0]}
            for _, key, _, status in STORY.findall(_sprint(root)) if status != "done"]


def stories(root):
    """Every story with what BMAD knows about its order. BMAD 6 records none."""
    listed = spec_stories(root)
    if listed:
        return [{"id": "%s/%s" % (os.path.basename(folder), e["id"]), "title": e["title"], "after": [],
                 "done": common.frontmatter(_story_file(folder, e["id"]) or "").get("status") == "done",
                 "file": os.path.join(folder, "SPEC.md")} for folder, e in listed]
    return [{"id": key, "title": key.split("-", 2)[2].replace("-", " "), "after": [],
             "done": status == "done"} for _, key, _, status in STORY.findall(_sprint(root))]


def build_prompt(root, uid, u, engine, job):
    where = u.get("cwd") or root       # a lane reads and writes its own copy
    f = folders(where)
    if u.get("folder"):
        task = "Spec folder: %s. Story id: %s." % (_in(where, root, u["folder"]), u["story"])
        if u.get("extra"):
            task += "\n" + u["extra"]
    else:
        task = ("Story %s (%s) from %s. Name the spec file `spec-%s.md`."
                % ("-".join(uid.split("-")[:2]), u["title"],
                   find(where, [common.git_root_output(where, f["planning"]) + "/epics.md",
                                common.git_root_output(where, f["planning"]) + "/epics/*.md"]), uid))
    if job == "plan":
        task += "\nHalt after planning."
    note = common.revision_note(u)
    return common.skill_call(engine, "bmad-build-auto", task) + ("\n" + note if note else "")


def _in(where, root, path):
    return os.path.join(where, os.path.relpath(path, root))


def _spec_of(root, u, uid):
    where = u.get("cwd") or root
    if u.get("folder"):
        return _story_file(_in(where, root, u["folder"]), u["story"])
    build = folders(where)["build"]
    number = "-".join(uid.split("-")[:2])
    return common.newest(build, ["spec-%s.md" % uid, "spec-%s-*.md" % number])


def build_result(root, turn, final=False):
    uid = turn["unit"]
    u = rs.load(root)["units"].get(uid, {})
    path = _spec_of(root, u, uid)
    if not path or os.path.getmtime(path) < turn["sent"]:
        path = common.newest(folders(turn["cwd"])["build"], "bmad-build-auto-result-*.md")
        if not path or os.path.getmtime(path) < turn["sent"]:
            return None
    status = common.frontmatter(path).get("status")
    wanted = "ready-for-dev" if turn.get("check") == "plan" else "done"
    if status not in (wanted, "blocked"):
        return None
    with rs.edit(root) as s:
        if uid in s["units"]:
            s["units"][uid]["spec"] = path
    if status == wanted:
        return {"state": "done", "path": path, "summary": "%s is %s" % (os.path.basename(path), status)}
    return {"state": "blocked", "path": path, "summary": _reason(path)}


def _reason(path):
    with open(path) as f:
        text = f.read()
    m = re.search(r"blocking condition[^\n]*", text, re.I)
    return m.group(0).strip("*-_ ")[:280] if m else "blocked; see %s" % path


def reset(root, uid, u):
    """BMAD never retries a blocked story file, so set it aside for the next attempt."""
    path = _spec_of(root, u, uid)
    if path and common.frontmatter(path).get("status") == "blocked":
        kept = rs.path(root, "blocked", "%s-%d.md" % (uid.replace("/", "-"), u.get("attempts", 0)))
        os.makedirs(os.path.dirname(kept), exist_ok=True)
        shutil.move(path, kept)


def review_prompt(root, uid, u, engine, again):
    return common.review_prompt(uid, u, again, common.BROAD_LENSES)


def fix_prompt(root, uid, u):
    return common.fix_prompt(uid, u)


# --- sprint status ----------------------------------------------------------

def _set_status(root, uid, status):
    """BMAD's unattended builder leaves the sprint file to its caller."""
    text = _sprint(root)
    new = re.sub(r"^(\s+%s:\s*)[\w-]+" % re.escape(uid), r"\g<1>" + status, text, flags=re.M)
    if status == "in-progress":
        new = re.sub(r"^(\s+epic-%s:\s*)backlog\b" % re.escape(uid.split("-")[0]),
                     r"\g<1>in-progress", new, flags=re.M)
    if new != text:
        rs.write(_status_file(root), new)


def mark_started(root, uid):
    _set_status(root, uid, "in-progress")


def mark_done(root, uid, u):
    _set_status(root, uid, "done")


def closing(root, s):
    """A retrospective for each epic whose stories are all done."""
    text = _sprint(root)
    left = {k.split("-")[0] for _, k, _, st in STORY.findall(text) if st != "done"}
    had = {k.split("-")[0] for _, k, _, st in STORY.findall(text)}
    for epic, retro, status in EPIC.findall(text):
        name = "retro-" + epic
        if retro and status != "done" and epic in had - left and name not in s["phases"]:
            return [{"do": "decide", "why": "epic %s is finished" % epic,
                     "choices": "skip %s | dispatch pm: bmad-retrospective -H %s" % (name, epic)}]
    return []
