"""The delivery schedule: what each story needs, which pod takes it, what may overlap.

The architect writes `schedule.json`. Everything after that is code: checking it,
choosing the next story, and drawing `.bmad/schedule.md`. A pod is one builder
and one reviewer that own an area of the code and take one story at a time.
"""
import json
import os
import re

import common
import engines
import runstate as rs
import turns

FILE = "schedule.json"
WORTH = 3              # fewer open stories than this need no schedule
MAX_LANES = 3
SIZE = {"S": 1, "M": 2, "L": 3}
POD = re.compile(r"^[a-z][a-z0-9-]{0,19}$")
SETTLED = ("approved", "skipped")


def where(root, method):
    return os.path.join(method.output_folder(root), FILE)


def view_path(root):
    return rs.path(root, "schedule.md")


# --- the two planning phases ------------------------------------------------

def phases(root, method, s):
    """Priorities from the pm, then the schedule from the architect.

    A generator, so that BMAD is only asked for its stories once planning is over.
    """
    known = s["phases"]
    if known.get("schedule", {}).get("state") == "skipped":
        return
    if not {"priorities", "schedule"} & set(known):
        if s["units"] or sum(not x["done"] for x in method.stories(root)) < WORTH:
            return
    target = where(root, method)
    if "priorities" in known or not os.path.exists(os.path.join(root, target)):
        yield {"id": "priorities", "title": "story priorities", "roles": ["pm"]}
    yield {"id": "schedule", "title": "delivery schedule", "roles": ["architect"],
           "artifact": target, "gate": True, "check": True}


SHAPE = """{
  "pods": {"backend": {"owns": ["api/**"]}, "ui": {"owns": ["web/**"]}},
  "stories": {
    "<story id>": {"pod": "backend", "needs": ["<story id>"], "touches": ["api/cart/**"],
                   "size": "S", "priority": 1}
  },
  "test": "<one command that runs every test>",
  "gaps": ["<work no story covers>"]
}"""


def prompt(root, method, s, phase):
    rows = [x for x in method.stories(root) if not x["done"]]
    listing = "\n".join("- `%s` %s%s" % (x["id"], x["title"], " (BMAD already records: after %s)"
                        % ", ".join(x["after"]) if x["after"] else "") for x in rows)
    files = [method.find(root, p.get("artifact")) for p in method.phases(root, s)]
    files += [x.get("file") for x in rows]
    inputs = "\n".join("- `%s`" % f for f in dict.fromkeys(files) if f)
    notes = s["phases"].get(phase["id"], {}).get("notes")
    tail = "\n\nOpen stories:\n%s\n\nInputs, already approved:\n%s%s" % (
        listing, inputs or "- the stories themselves",
        "\n\nChange requested: " + notes if notes else "")
    if phase["id"] == "priorities":
        return ("Rank the open stories. Give each id a priority: 1 for the first release or the "
                "biggest risk, 2 for normal, 3 for what can wait. Add a reason only where it is "
                "not obvious. Then list any order the product itself demands between stories. "
                "The architect plans the technical order next, so leave that out. Change no "
                "files." + tail)
    ranked = s["phases"].get("priorities", {}).get("turns")
    if ranked:
        tail += "\n\nPriorities from the pm: `%s`." % s["turns"][ranked[-1]]["reply"]
    past = record(s)
    choose = "when the human asks for it"
    if len(past) > 1:          # one engine's record compares nothing
        choose += ", or when the record below clearly favours one"
        tail += "\n\nRecord in this project so far:\n" + "\n".join("- " + x for x in past)
    target = os.path.join(root, where(root, method))
    wrong = problems(root, method) if os.path.exists(target) else []
    if wrong:
        tail += "\n\nThe file already exists. Correct it: " + "; ".join(wrong)
    return ("Plan how the stories can be delivered side by side, and write it to `%s`:\n\n%s\n\n"
            "Judge from the architecture and the code that is there.\n"
            "- `stories`: exactly one entry for each id below.\n"
            "- `needs`: stories whose merged result this one cannot be built or tested without. "
            "A missing entry breaks a build; a needless one costs parallel time. When two "
            "stories change the same file, decide which comes first and enter it here.\n"
            "- `touches`: the files or folders it will change, as narrow as you can. Include "
            "shared ones such as routes, migrations, lock files and settings.\n"
            "- `pods`: one to %d areas of code that can change independently. A pod is one builder "
            "and one reviewer, and takes one story at a time. Use a single pod if the code does "
            "not split. Give each story to the pod that owns most of what it touches.\n"
            "- Where two pods meet, the story that fixes the contract (API, schema, events) comes "
            "first and the one that connects both sides comes last. If no story does this, say so "
            "in `gaps`. Do not add stories.\n"
            "- `test`: run from the project root, without questions and without outside services. "
            "Every story must pass it, together with the finished ones, before it counts. Name "
            "the command the project will have even if there are no tests yet.\n"
            "- `size` is S, M or L. `priority` comes from the pm.\n"
            "- A script assigns the engines. Add `\"dev\"` or `\"reviewer\"` to a pod (%s) only "
            "%s.\n"
            "A script checks the file for loops, unknown ids and missing stories. Change no other "
            "file.%s" % (target, SHAPE, MAX_LANES, ", ".join(engines.ENGINES), choose, tail))


def record(s):
    """How each engine has done here. The only evidence worth assigning work by."""
    out = {}
    for u in s["units"].values():
        for key in u.get("tried", []):
            out.setdefault(key.split("/")[0], [0, 0, 0])[2] += 1
        if u.get("stage") == "done" and u.get("setup"):
            row = out.setdefault(u["setup"]["engine"], [0, 0, 0])
            row[0] += 1
            row[1] += u.get("rounds", 0)
    return ["%s: %d stories built, %d rounds of review changes, %d failed attempts"
            % (e, *row) for e, row in sorted(out.items())]


# --- reading and checking ---------------------------------------------------

def _names(value):
    return value if isinstance(value, list) and all(isinstance(v, str) for v in value) else None


def _parts(pattern):
    """The fixed folders in front of the first wildcard."""
    out = []
    for part in os.path.normpath(pattern).split("/"):
        if re.search(r"[*?\[{]", part):
            break
        if part != ".":
            out.append(part)
    return out


def overlap(a, b):
    """Could two lists of paths meet? Rather yes than no; an unknown list meets all."""
    if not a or not b:
        return True
    return any(x[:len(y)] == y[:len(x)] for x in map(_parts, a) for y in map(_parts, b))


def read(root, method):
    """(plan, problems, remarks). BMAD's own order is always added to the plan."""
    try:
        with open(os.path.join(root, where(root, method))) as f:
            data = json.load(f)
    except OSError:
        return None, ["%s does not exist" % where(root, method)], []
    except ValueError as e:
        return None, ["%s is not valid JSON: %s" % (FILE, e)], []
    pods, rows = (data.get(k) if isinstance(data, dict) else None for k in ("pods", "stories"))
    if not isinstance(pods, dict) or not pods or not isinstance(rows, dict) \
            or not all(isinstance(x, dict) for x in list(pods.values()) + list(rows.values())):
        return None, ["`pods` and `stories` must be objects of objects"], []
    wrong, remarks, stories = [], [], {}
    for name, p in pods.items():
        if not POD.match(name):
            wrong.append("pod name %r: use lower case letters, digits and dashes" % name)
        if not _names(p.get("owns")):
            wrong.append("pod %s needs a list `owns`" % name)
        for role in ("dev", "reviewer"):
            if p.get(role) and p[role] not in engines.ENGINES:
                wrong.append("pod %s: unknown engine %r" % (name, p[role]))
    if len(pods) > MAX_LANES:
        wrong.append("%d pods; use at most %d" % (len(pods), MAX_LANES))
    known = {x["id"]: x for x in method.stories(root)}
    wrong += ["%s is not a story in BMAD's list" % sid for sid in rows if sid not in known]
    for sid, x in known.items():
        row = rows.get(sid)
        if row is None:
            if not x["done"]:
                wrong.append("%s is missing" % sid)
            row = {}
        elif not x["done"]:
            for key in ("needs", "touches"):
                if _names(row.get(key)) is None:
                    wrong.append("%s: `%s` must be a list of names" % (sid, key))
            if row.get("touches") == []:
                wrong.append("%s: `touches` is empty" % sid)
            if row.get("pod") not in pods:
                wrong.append("%s: no pod %r" % (sid, row.get("pod")))
            if row.get("size") not in SIZE:
                wrong.append("%s: `size` must be S, M or L" % sid)
            if row.get("priority") not in (1, 2, 3):
                wrong.append("%s: `priority` must be 1, 2 or 3" % sid)
        needs = list(dict.fromkeys(list(x["after"]) + (_names(row.get("needs")) or [])))
        wrong += ["%s needs %s, which is not a story" % (sid, n) for n in needs if n not in known]
        stories[sid] = {
            "title": x["title"], "done": x["done"], "needs": needs, "planned": bool(row),
            "touches": _names(row.get("touches")) or [],
            "pod": row.get("pod") if row.get("pod") in pods else None,
            "size": SIZE.get(row.get("size"), 2),
            "priority": row["priority"] if row.get("priority") in (1, 2, 3) else 2}
    loop = _weigh(stories)
    if loop:
        wrong.append("these stories need each other in a loop: " + " -> ".join(loop))
    test = data.get("test")
    if not isinstance(test, str) or not test.strip():
        wrong.append("`test` must be the command that runs every test")
    elif turns.consequential(test):
        wrong.append("`test` does something only the human may start (%s)" % turns.consequential(test))
    gaps = _names(data.get("gaps", []))
    if gaps is None:
        wrong.append("`gaps` must be a list of sentences")
    for sid, x in stories.items():
        if x["pod"] and x["touches"] and not x["done"]:
            owns = _names(pods[x["pod"]].get("owns")) or []
            outside = [t for t in x["touches"] if not overlap([t], owns)]
            if outside:
                remarks.append("%s reaches outside its pod: %s" % (sid, ", ".join(outside)))
    names = list(pods)
    remarks += ["pods %s and %s own some of the same code" % (a, b)
                for i, a in enumerate(names) for b in names[i + 1:]
                if overlap(_names(pods[a].get("owns")), _names(pods[b].get("owns")))]
    if not loop:
        remarks += _unordered(stories)
    return {"pods": pods, "stories": stories, "gaps": gaps or [], "test": test}, wrong, remarks


def _unordered(stories):
    """Stories that change the same files although neither waits for the other."""
    before = {}

    def ancestors(k):
        if k not in before:
            needs = [n for n in stories[k]["needs"] if n in stories]
            before[k] = set(needs).union(*(ancestors(n) for n in needs))
        return before[k]

    left = [k for k, x in stories.items() if x["planned"] and not x["done"]]
    pairs = [(a, b) for i, a in enumerate(left) for b in left[i + 1:]
             if a not in ancestors(b) and b not in ancestors(a)
             and overlap(stories[a]["touches"], stories[b]["touches"])]
    out = []
    while pairs:
        most = max(left, key=lambda k: sum(k in p for p in pairs))
        others = [b if a == most else a for a, b in pairs if most in (a, b)]
        out.append("%s changes the same files as %s, but the plan does not say which comes first"
                   % (most, ", ".join(others)))
        pairs = [p for p in pairs if most not in p]
    return out


def problems(root, method):
    return read(root, method)[1]


def _weigh(stories):
    """Give each story its urgency and the chain behind it. Returns a loop, if any."""
    left, order = dict(stories), []
    while True:
        free = [k for k, x in left.items() if not any(n in left for n in x["needs"])]
        if not free:
            break
        order += free
        for k in free:
            del left[k]
    for x in stories.values():
        x.update(chain=0 if x["done"] else x["size"], then=None, urgency=x["priority"])
    for k in reversed(order):
        x = stories[k]
        for n in x["needs"]:
            need = stories.get(n)
            if need is None or need["done"]:
                continue
            need["urgency"] = min(need["urgency"], x["urgency"])   # it holds up something urgent
            if need["size"] + x["chain"] > need["chain"]:
                need.update(chain=need["size"] + x["chain"], then=k)
    if not left:
        return None
    seen, k = [], next(iter(left))
    while k not in seen:
        seen.append(k)
        k = next(n for n in left[k]["needs"] if n in left)
    return seen[seen.index(k):] + [k]


# --- choosing what comes next -----------------------------------------------

def pick(plan, done, active, lanes, among=None):
    """Stories that may start beside the active ones, most urgent first."""
    stories, chosen = plan["stories"], list(active)
    ranked = sorted((k for k in stories if k not in done and k not in chosen
                     and (among is None or k in among)),
                    key=lambda k: (not stories[k]["planned"], stories[k]["urgency"],
                                   -stories[k]["chain"]))
    for k in ranked:
        if len(chosen) >= lanes:
            break
        x = stories[k]
        if set(x["needs"]) <= set(done) and not any(
                c not in stories or stories[c]["pod"] == x["pod"]
                or overlap(stories[c]["touches"], x["touches"]) for c in chosen):
            chosen.append(k)
    return chosen[len(active):]


def simulate(plan, lanes):
    """(size points until everything is done, story -> its start)."""
    done = {k for k, x in plan["stories"].items() if x["done"]}
    running, begin, clock = {}, {}, 0
    while True:
        for k in pick(plan, done, list(running), lanes):
            running[k], begin[k] = clock + plan["stories"][k]["size"], clock
        if not running:
            return clock, begin
        clock = min(running.values())
        for k in [k for k, end in running.items() if end == clock]:
            done.add(k)
            del running[k]


def finished(plan, s):
    return {k for k, x in plan["stories"].items()
            if x["done"] or s["units"].get(k, {}).get("stage") == "done"}


def approved(root, method, s):
    """The plan in force, or None."""
    if s["phases"].get("schedule", {}).get("state") != "approved":
        return None
    return read(root, method)[0]


def stalled(plan, s):
    """Unstarted stories, each with the unfinished ones it waits for."""
    done = finished(plan, s)
    return {k: [n for n in x["needs"] if n not in done] for k, x in plan["stories"].items()
            if k not in done and k not in s["units"]}


def outside(files, touches):
    """Changed files that the plan did not name."""
    return [f for f in files if not overlap([f], touches)] if touches else []


# --- who is in which pod ----------------------------------------------------

def crew(root, method, team, plan):
    """pod -> {"dev", "reviewer"}. A fixed choice wins; otherwise vendors take turns,
    so that no subscription carries every lane, and the reviewer is another vendor."""
    def usable(role):
        need = getattr(method, "SKILLS", {}).get(role, ())
        found = [c["engine"] for c in turns.candidates(team, role)
                 if engines.status(c["engine"]) == "ready"
                 and all(engines.has_skill(c["engine"], k, root) for k in need)]
        if not found:
            raise RuntimeError("no signed-in CLI with BMAD's skills can be the " + role)
        return list(dict.fromkeys(found))

    out = {}
    for i, (name, p) in enumerate(plan["pods"].items()):
        fixed = dict({r: p[r] for r in ("dev", "reviewer") if p.get(r)},
                     **(team.get("pods") or {}).get(name, {}))
        dev = fixed.get("dev")
        if not dev:
            devs = usable("dev")
            dev = devs[i % len(devs)]
        reviewer = fixed.get("reviewer")
        if not reviewer:
            options = usable("reviewer")
            vendor = engines.VENDOR[_engine(dev)]
            reviewer = next((e for e in options if engines.VENDOR[e] != vendor), options[0])
        out[name] = {"dev": dev, "reviewer": reviewer}
    return out


def _engine(member):
    return member if isinstance(member, str) else member["engine"]


def approve(root, method, lanes=None):
    """Put pods, tests and lanes in team.json, where the user can change them at any time."""
    plan, wrong, _ = read(root, method)
    if wrong:
        raise RuntimeError("the schedule cannot be used yet: " + "; ".join(wrong))
    team = rs.team(root)
    team["pods"] = crew(root, method, team, plan)
    team.setdefault("test", plan["test"])
    if lanes:
        team["parallel"] = lanes
    rs.write(rs.path(root, "team.json"), json.dumps(team, indent=2) + "\n")


def forget_crew(root):
    team = rs.team(root)
    if [team.pop(k, None) for k in ("pods", "test")] != [None, None]:
        rs.write(rs.path(root, "team.json"), json.dumps(team, indent=2) + "\n")


# --- the picture ------------------------------------------------------------

def _state(sid, x, s):
    stage = s["units"].get(sid, {}).get("stage")
    if x["done"] or stage == "done":
        return "done"
    return {None: "waiting", "human": "stuck", "dropped": "left out"}.get(stage, "in progress")


def _cell(text):
    return re.sub(r"([*_])", r"\\\1", re.sub(r"[|\n`]", " ", str(text)).strip())


def draw(root, method, s=None):
    """Write `.bmad/schedule.md`. cmux shows it as a graph and follows changes."""
    s = s or rs.load(root)
    plan, wrong, remarks = read(root, method)
    if not plan:
        return {"problems": wrong}
    stories = plan["stories"]
    left = [k for k, x in stories.items() if _state(k, x, s) not in ("done", "left out")]
    for k in finished(plan, s):
        stories[k]["done"] = True
    loop = _weigh(stories)
    chain, k = [], max(left, key=lambda k: stories[k]["chain"]) if left and not loop else None
    while k:
        chain.append(k)
        k = stories[k]["then"]
    try:
        people = crew(root, method, rs.team(root), plan)
    except RuntimeError as e:
        people = {}
        wrong = wrong + [str(e)]
    remarks += ["pod %s: builder and reviewer are the same vendor" % n for n, c in people.items()
                if engines.VENDOR[_engine(c["dev"])] == engines.VENDOR[_engine(c["reviewer"])]]
    remarks += ["%s also changed files the plan did not name: %s" % (k, ", ".join(u["outside"][:6]))
                for k, u in s["units"].items() if u.get("outside")]
    lanes = [(n, simulate(plan, n)[0]) for n in range(1, max(1, len(plan["pods"])) + 1)]
    out = ["# Delivery schedule", "",
           "%d stories left, %d pods. Longest chain: %s." % (len(left), len(plan["pods"]), " → ".join(
               chain) or "none"), ""]
    out += ["**Problem:** " + _cell(x) for x in wrong] + [""] * bool(wrong)
    out += ["| Stories at once | Size points to the end |", "|---|---|"]
    out += ["| %d | %d |" % x for x in lanes]
    if len(lanes) > 1 and lanes[0][1] and lanes[-1][1] > 0.8 * lanes[0][1]:
        remarks.append("more lanes save little here, because the stories wait for each other. An "
                       "early story that only fixes the contract between pods often changes that")
    now = max(1, min(int(rs.team(root).get("parallel", 1)), len(plan["pods"])))
    out += ["", "S = 1, M = 2, L = 3 points. They compare plans; they are not hours.", "",
            "Set now: %d at once. Full test run before a story counts: `%s`"
            % (now, rs.team(root).get("test") or plan["test"]), "",
            "## Pods", "", "| Pod | Owns | Builder | Reviewer | Stories left |", "|---|---|---|---|---|"]
    for name, p in plan["pods"].items():
        c = people.get(name, {})
        out.append("| %s | %s | %s | %s | %d |" % (
            name, _cell(", ".join(_names(p.get("owns")) or [])),
            _engine(c["dev"]) if c else "?", _engine(c["reviewer"]) if c else "?",
            sum(stories[k]["pod"] == name for k in left)))
    out += ["", "## Graph", "", "```mermaid", "flowchart LR"]
    ident = {k: "s%d" % i for i, k in enumerate(stories)}
    for i, name in enumerate(list(plan["pods"]) + [None]):
        mine = [k for k, x in stories.items() if x["pod"] == name]
        if mine:
            out.append('  subgraph p%d["%s"]' % (i, name or "not in this plan"))
            for k in mine:
                title = stories[k]["title"]
                short = k.replace(title.replace(" ", "-"), "").strip("-") or k
                label = re.sub(r"[^\w .,:/()-]", " ", "%s: %s" % (short, title))[:60]
                out.append('    %s["%s"]:::%s' % (ident[k], label,
                                                  _state(k, stories[k], s).replace(" ", "_")))
            out.append("  end")
    links = [(n, k) for k, x in stories.items() for n in x["needs"] if n in ident]
    out += ["  %s --> %s" % (ident[a], ident[b]) for a, b in links]
    critical = [i for i, (a, b) in enumerate(links) if a in chain and stories[a]["then"] == b]
    if critical:
        out.append("  linkStyle %s stroke:#d97706,stroke-width:3px" % ",".join(map(str, critical)))
    out += ["  classDef waiting fill:#e5e7eb,color:#111827,stroke:#6b7280",
            "  classDef in_progress fill:#bfdbfe,color:#111827,stroke:#2563eb",
            "  classDef done fill:#bbf7d0,color:#111827,stroke:#16a34a",
            "  classDef stuck fill:#fecaca,color:#111827,stroke:#dc2626",
            "  classDef left_out fill:#ffffff,color:#6b7280,stroke:#9ca3af", "```", "",
            "Orange lines: the longest chain. Blue: in progress. Green: done. Red: needs you.", "",
            "## Order", "", "| Story | Pod | Needs | Size | Priority | Changes | State |",
            "|---|---|---|---|---|---|---|"]
    begin = simulate(plan, 1)[1]
    for k in sorted(stories, key=lambda k: (k in begin, begin.get(k, 0))):
        x = stories[k]
        out.append("| %s | %s | %s | %s | %s | %s | %s |" % (
            _cell(k), x["pod"] or "-", _cell(", ".join(x["needs"])) or "-",
            next(n for n, v in SIZE.items() if v == x["size"]) if x["planned"] else "-",
            x["priority"] if x["planned"] else "-",
            _cell(", ".join(x["touches"])) or "-", _state(k, x, s)))
    apart = ["%s and %s" % (a, b) for i, a in enumerate(left) for b in left[i + 1:]
             if stories[a]["pod"] != stories[b]["pod"]
             and overlap(stories[a]["touches"], stories[b]["touches"])]
    for title, lines in (("Never at the same time: they change the same files", apart),
                         ("Work no story covers", plan["gaps"]), ("Worth a look", remarks),
                         ("Record so far", record(s))):
        if lines:
            out += ["", "## " + title, ""] + ["- " + _cell(x) for x in lines]
    text = "\n".join(out) + "\n"
    try:
        with open(view_path(root)) as f:
            same = f.read() == text
    except OSError:
        same = False
    if not same:
        rs.write(view_path(root), text)
    return {"view": view_path(root), "problems": wrong, "gaps": plan["gaps"], "remarks": remarks,
            "points": dict(lanes)}
