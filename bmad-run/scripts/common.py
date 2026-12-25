"""Prompts and helpers both BMAD adapters use."""
import glob
import json
import os
import re
import subprocess

import engines

UNATTENDED = ("Run headless: nobody is at this terminal. Take every default, choose Continue at "
              "every menu, and do not wait for confirmation. Never invent a product decision: list "
              "it as an open question in the document. If one of them makes the document useless, "
              "report STATUS: question.")
IDEA = ".bmad/idea.md"


def uv(root, script, *args):
    """Run one of BMAD's own Python scripts and return its JSON."""
    p = subprocess.run(["uv", "run", "-q", script, *args], cwd=root, text=True, timeout=180,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        data = json.loads(p.stdout)
    except ValueError:
        raise RuntimeError("%s: %s" % (os.path.basename(script),
                                       (p.stderr or p.stdout).strip()[-300:] or "no output"))
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError("%s: %s" % (os.path.basename(script), data["error"]))
    return data


def config(root):
    script = os.path.join(root, "_bmad", "scripts", "resolve_config.py")
    data = uv(root, script, "--project-root", root) if os.path.exists(script) else {}
    text = json.dumps(data).replace("{project-root}", root)
    return json.loads(text)


def newest(root, patterns):
    if isinstance(patterns, str):
        patterns = [patterns]
    for pattern in patterns or []:
        hits = [f for f in glob.glob(os.path.join(root, pattern), recursive=True)
                if os.path.getsize(f) > 0]
        if hits:
            return max(hits, key=os.path.getmtime)
    return None


def frontmatter(path):
    """Top-level `key: value` pairs. Nested YAML is ignored on purpose."""
    try:
        with open(path) as f:
            text = f.read()
    except OSError:
        return {}
    m = re.match(r"^---\s*\n(.*?)\n---\s*(\n|$)", text, re.S)
    out = {}
    for line in (m.group(1).splitlines() if m else []):
        k = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if k:
            out[k.group(1)] = re.sub(r"\s+#.*$", "", k.group(2)).strip().strip("'\"")
    return out


def project_name(root):
    return os.path.basename(os.path.abspath(root))


# --- independent views, then only the disagreements ---------------------------

def idea_phases(author):
    """Three separate views in parallel, then one document that settles them."""
    views = {"id": "views", "title": "independent views", "roles": ["analyst", "pm", "architect"],
             "vary": True, "needs": IDEA,
             "ask": "describe what to build: who it is for, the problem, and any limits"}
    direction = {"id": "direction", "title": "product direction", "roles": [author],
                 "artifact": ".bmad/direction.md", "gate": True}
    return [views, direction]


VIEW = {
    "analyst": "the users, their problem, the riskiest assumptions, and what would prove them wrong",
    "pm": "the smallest version worth releasing, what to leave out, and how success is measured",
    "architect": "feasibility, what to build or buy, the hardest technical risk, and firm limits",
}


def idea_prompt(root, s, phase, role):
    if phase["id"] == "views":
        return ("Read `%s`. Give your own independent view as the %s: %s.\n"
                "Two others are doing the same and cannot see your answer, so do not hedge. "
                "Commit to positions, each with its reason and what would change your mind. "
                "At most 400 words." % (os.path.join(root, IDEA), role, VIEW[role]))
    seen = [s["turns"][t] for t in s["phases"]["views"]["turns"]]
    files = "\n".join("- %s: `%s`" % (t["agent"].split(":")[0], t["reply"]) for t in seen)
    return ("Read the idea in `%s` and these independent views:\n%s\n\n"
            "Write `%s`:\n"
            "1. What all agree on, in a few lines.\n"
            "2. Each real disagreement: the positions, the evidence, and your recommendation. "
            "Skip differences of wording.\n"
            "3. Decisions only the human can make, as questions.\n"
            "4. The resulting direction: users, problem, first release, limits.\n"
            "Do not average opposing positions into a compromise nobody argued for."
            % (os.path.join(root, IDEA), files, os.path.join(root, ".bmad", "direction.md")))


# --- build, review, fix -------------------------------------------------------

def revision_note(u):
    lines = []
    if u.get("pod"):
        lines.append("You are the builder of the `%s` pod. Planned changes: %s. If the story needs "
                     "another file, change as little of it as you can and say so."
                     % (u["pod"], ", ".join("`%s`" % x for x in u.get("scope") or [])))
    if u.get("cwd"):
        port = 4100 + 100 * (u.get("lane") or 0)
        lines.append("You work in your own copy of the project, `%s`; other pods work in theirs at "
                     "the same time. Stay in this folder. Install its dependencies if they are "
                     "missing. Use ports %d to %d, and your own files or database for tests."
                     % (u["cwd"], port, port + 99))
    if u.get("saved"):
        lines.append("An earlier attempt failed: %s. Its work is on branch `%s`. Read it for "
                     "lessons, but start from the current code." % (u.get("why"), u["saved"]))
    if u.get("notes"):
        lines.append("Instruction from the coordinator: " + u["notes"])
    return "\n".join(lines)


def review_prompt(uid, u, again, lenses, extra=""):
    span = "`git diff %s..HEAD`" % u["base"]
    if again:
        answer = "\nThe builder's answers, including any rejected finding: `%s`." % u["answer"] \
            if u.get("answer") else ""
        if u.get("failed"):
            return ("Story %s was approved, but then changed: %s. Details: `%s`.%s\n"
                    "Check `git diff %s..HEAD`: is the cause fixed, did it keep the behaviour of this "
                    "story and of the other finished ones, and was no test weakened or removed? Do "
                    "not edit files or commit."
                    % (uid, u["why"], u["findings"], answer, u["reviewed"]))
        return ("Story %s was revised after your review `%s`.%s\n"
                "Check only `git diff %s..HEAD`: is each finding fixed, and did a fix break "
                "something? Accept a rejection when its reason holds. Raise a new finding only if "
                "the revision caused it. Do not edit files or commit."
                % (uid, u["findings"], answer, u["reviewed"]))
    if u.get("scope"):
        extra += "\n- Planned changes: %s. Report a change elsewhere only if it is unnecessary " \
            "or can break another team's work." % ", ".join("`%s`" % x for x in u["scope"])
    if u.get("cwd"):
        extra += "\n- Other pods work in their own copies. Joining the work and testing the result " \
            "is a later step, so do not look at their copies or report conflicts with them."
    return ("Review story %s: %s. You did not write it.\n"
            "- The change: %s in this folder.\n"
            "- What it must do: `%s`.\n%s\n%s\n"
            "Verify every finding against the code before you list it, and drop the ones you "
            "cannot support. Report only what must change for the story to be correct and safe; "
            "put style and nice-to-haves in one closing line. Do not edit files or commit."
            % (uid, u["title"], span, u.get("spec") or "the story text", lenses, extra))


BROAD_LENSES = (
    "The builder already checked its own tests and its reading of the intent. Look where a "
    "builder is blind:\n"
    "- behaviour that is missing, not only behaviour that is wrong\n"
    "- edge cases: empty, large, concurrent, repeated, failing and unauthorised input\n"
    "- callers and data the change affects but the diff does not show")


def fix_prompt(uid, u):
    if u.get("failed") == "conflict":
        return ("Story %s is approved but conflicts with stories finished in the meantime. "
                "Details: `%s`.\nIn this folder, run `git merge %s`, resolve it so that both sides "
                "keep their behaviour, run the tests of both, and commit. Do not push. In your "
                "answer, say how you resolved each file." % (uid, u["findings"], u["base"]))
    if u.get("failed") == "tests":
        return ("Story %s is approved, but the full test run fails. Details: `%s`.\n"
                "Find the cause and fix it with the smallest change, then commit locally; do not "
                "push. Never weaken, skip or remove a test to make it pass. If it fails in the same "
                "way without this story (commit %s), report STATUS: blocked and say so."
                % (uid, u["findings"], u["base"]))
    return ("A reviewer from another vendor checked story %s. Findings: `%s`.\n"
            "For each one, check the claim against the code first. Fix what is real with the "
            "smallest change. Reject what is wrong and give the evidence.\n"
            "Run the tests that cover your edits, then commit locally; do not push. "
            "In your answer, give one line per finding: fixed or rejected, and why."
            % (uid, u["findings"]))


def skill_call(engine, name, text):
    return "%s %s" % (engines.skill(engine, name), text)


def v6_or_v7(root):
    """What is installed: ("6", version), ("7", version) or (None, None)."""
    toml = newest(root, ["_bmad/method/bmod.toml", ".claude/skills/bmod-method/bmod.toml",
                         ".agents/skills/bmod-method/bmod.toml"])
    if os.path.exists(os.path.join(root, "_bmad/method/scripts/tickets.py")) or toml:
        m = re.search(r'^version\s*=\s*"([\d.]+)', open(toml).read(), re.M) if toml else None
        return "7", m.group(1) if m else "7"
    try:
        with open(os.path.join(root, "_bmad/_config/manifest.yaml")) as f:
            m = re.search(r"^installation:\s*\n(?:\s+.*\n)*?\s+version:\s*['\"]?([\d.]+)",
                          f.read(), re.M)
            return ("6", m.group(1)) if m else (None, None)
    except OSError:
        return None, None


def git_root_output(root, folder):
    return os.path.relpath(folder, root) if os.path.isabs(folder) else folder
