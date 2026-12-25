"""What happens next: planning phases, then a build-review loop per story.

`advance` turns finished turns into the next set of steps. Steps with
do=dispatch are started by code. Every other step needs a decision, and says so.
Version differences live in `method`; nothing here names a BMAD version.
"""
import fnmatch
import json
import os
import shutil
import subprocess
import time

import checks
import engines
import runstate as rs
import schedule
import turns

MAX_ATTEMPTS = 3
MAX_FAILURES = 2       # failed test runs or conflicts a builder may repair by itself
PARKED = ("done", "human", "dropped", "new")
QUOTA_REST = 5 * 3600


# --- reading finished turns -------------------------------------------------

def reconcile(root, method):
    """Move phases and units on from turns that have finished."""
    with rs.edit(root) as s:
        for t in s["turns"].values():
            if t["state"] == "quota" and not t.get("counted"):
                t["counted"] = True
                s["spent"][t["engine"]] = time.time()
        for pid, p in s["phases"].items():
            if p["state"] == "running":
                _phase_result(s, pid, p)
        for uid, u in s["units"].items():
            if u.get("turn") and u["stage"] in ("planning", "building", "reviewing", "fixing"):
                _unit_result(root, method, s, uid, u)
            elif u["stage"] == "testing":
                _test_result(root, s, uid, u)


def _test_result(root, s, uid, u):
    out = checks.outcome(u["job"])
    if not out:
        return
    if out[0]:
        u["stage"] = "tested"
        return
    _send_back(root, uid, u, "tests", "The full test run failed: %s.\n\nCommand: `%s`\n"
               "Whole log: `%s`\n\nIts end:\n\n```\n%s\n```\n"
               % (out[1], u["job"]["command"], u["job"]["log"], checks.tail(u["job"])))


def _send_back(root, uid, u, why, text):
    """An approved story that does not fit with the finished work: repair, then review."""
    u["failures"] = u.get("failures", 0) + 1
    path = rs.path(root, "replies", "%s-%s-%d.md" % (why, uid.replace("/", "-"), u["failures"]))
    rs.write(path, text)
    u.update(stage="fix", failed=why, findings=path, why={
        "tests": "the full test run failed", "conflict": "it conflicts with finished work"}[why])


def _outcome(turn):
    """(state, result) of a finished turn, or None while it is open."""
    if turn["state"] in turns.OPEN:
        return None
    if turn["state"] == "no-result" and not turn.get("nudges"):
        return "nudge", {}
    return turn["state"], turn.get("result") or {}


def _phase_result(s, pid, p):
    outcomes = [_outcome(s["turns"][t]) for t in p["turns"]]
    if None in outcomes:
        return
    states = [o[0] for o in outcomes]
    if "nudge" in states:
        return
    if all(x == "done" for x in states):
        p["state"] = "finished"
        return
    at = next(i for i, x in enumerate(states) if x != "done")
    p["state"] = "question" if states[at] == "question" else "stuck"
    p["ask"], p["why"] = p["turns"][at], outcomes[at][1].get("summary", states[at])


def _unit_result(root, method, s, uid, u):
    turn = s["turns"][u["turn"]]
    out = _outcome(turn)
    if out is None or out[0] == "nudge":
        return
    state, res = out
    stage = u["stage"]
    u["why"] = res.get("summary", state)
    if state == "question":
        u.update(stage="question", resume=stage)
    elif stage == "reviewing":
        if state == "approve":
            u["stage"] = "approved"
        elif state == "changes":
            u["rounds"] = u.get("rounds", 0) + 1
            u.update(findings=res["path"], stage="fix", failed=None)
        else:
            u.setdefault("bad_reviewers", []).append(turn["engine"])
            u["stage"] = "review" if len(u["bad_reviewers"]) < 2 else "human"
    elif state == "done":
        if stage == "planning":
            u["stage"] = "spec-gate"
        else:
            u["stage"] = "review"
            u["answer"] = turn["reply"] if stage == "fixing" else None
    else:
        u["attempts"] = u.get("attempts", 0) + 1
        u.setdefault("tried", []).append(_key(u.get("setup") or {"engine": turn["engine"]}))
        u["stage"] = "human" if u["attempts"] >= MAX_ATTEMPTS else "retry"


def _key(setup):
    return "%s/%s/%s" % (setup["engine"], setup.get("model") or "", setup.get("effort") or "")


# --- choosing who works -----------------------------------------------------

def _resting(s):
    return [e for e, at in s["spent"].items() if time.time() - at < QUOTA_REST]


def _suffix(u):
    """Which pair of sessions takes a story: its pod's, or the only one."""
    return ":" + u["pod"] if u.get("pod") else ""


def _lanes(team, plan):
    """More than one story at a time needs a plan to follow and tests to trust."""
    wanted = int(team.get("parallel", 1))
    if wanted < 2 or not plan or not team.get("test"):
        return 1
    return min(wanted, len(plan["pods"]))


def _stronger(team, s, u):
    """A setup this story has not tried: another engine, or the same one deeper."""
    tried, rest = u.get("tried", []), _resting(s)
    options = turns.candidates(team, "dev" + _suffix(u))
    first = options[0]
    options = options[1:] + [dict(first, model="strong", effort="max")]
    for c in options:
        if engines.status(c["engine"]) == "ready" and c["engine"] not in rest \
                and _key(c) not in tried:
            return c
    return None


# --- the steps --------------------------------------------------------------

def advance(root, method):
    """Every step that can happen now, in order."""
    reconcile(root, method)
    s = rs.load(root)
    team = rs.team(root)
    steps = [{"do": "nudge", "turn": t["id"], "agent": t["agent"]}
             for t in s["turns"].values() if t["state"] == "no-result" and not t.get("nudges")
             and _is_current(s, t["id"])]
    steps += [{"do": "dialog", "turn": t["id"], "agent": t["agent"],
               "summary": (t.get("result") or {}).get("summary")}
              for t in s["turns"].values() if t["state"] == "dialog"]
    waiting = working(root)

    phase_steps = _phase_steps(root, method, s, team)
    if phase_steps is not None:
        steps += phase_steps
    else:
        steps += _unit_steps(root, method, s, team)
    if not steps:
        steps = [{"do": "wait"} if waiting else {"do": "finished"}]
    return steps


def working(root):
    """Is an agent or a test run busy?"""
    s = rs.load(root)
    return any(t["state"] in turns.OPEN for t in s["turns"].values()) or tests(root) != (False, [])


def tests(root):
    """(still running?, reports of finished runs) for the waiter."""
    jobs = {k: checks.outcome(u["job"]) for k, u in rs.load(root)["units"].items()
            if u["stage"] == "testing"}
    return None in jobs.values(), [{"unit": k, "state": "tests", "summary": out[1]}
                                   for k, out in jobs.items() if out]


def _is_current(s, tid):
    return any(tid in p["turns"] for p in s["phases"].values() if p["state"] == "running") \
        or any(u.get("turn") == tid for u in s["units"].values())


def _gate(s, gid, artifact, why):
    who = "you" if s["mode"] == "auto" else "human"
    return {"do": "gate", "gate": gid, "decided_by": who, "artifact": artifact, "why": why}


def _phases(root, method, s):
    yield from method.phases(root, s)
    yield from schedule.phases(root, method, s)


def _phase_steps(root, method, s, team):
    """Steps of the first unfinished planning phase; None when planning is over."""
    for ph in _phases(root, method, s):
        p = s["phases"].get(ph["id"])
        artifact = method.find(root, ph.get("artifact"))
        wrong = schedule.problems(root, method) if ph.get("check") and artifact and (
            p is None or p["state"] == "finished") else []
        if p is None and wrong:
            artifact = None
        if p and p["state"] in ("approved", "skipped"):
            continue
        again = p is not None and p["state"] == "redo"
        if p is None and artifact:
            if not ph.get("gate"):
                continue
            return [_gate(s, ph["id"], _to_read(root, method, s, ph, artifact),
                          "it already existed before this run")]
        if p is None or again:
            if ph.get("needs") and not os.path.exists(os.path.join(root, ph["needs"])):
                return [{"do": "ask-human", "why": ph["ask"], "write_to": ph["needs"]}]
            return [{"do": "dispatch", "phase": ph["id"], "role": r, "why": ph["title"]}
                    for r in ph["roles"]]
        if p["state"] == "running":
            return []
        if p["state"] == "question":
            return [{"do": "answer-question", "turn": p["ask"], "why": p["why"],
                     "read": s["turns"][p["ask"]]["reply"]}]
        if p["state"] == "stuck":
            return [{"do": "decide", "turn": p["ask"], "why": p["why"],
                     "choices": "redo %s | skip %s" % (ph["id"], ph["id"])}]
        if ph.get("artifact") and not artifact:
            return [{"do": "decide", "turn": p["turns"][-1], "why": "no %s was written" % ph["title"],
                     "choices": "redo %s | skip %s" % (ph["id"], ph["id"])}]
        if wrong and p.get("corrections", 0) < 2:
            return [{"do": "correct", "phase": ph["id"], "turn": p["turns"][-1],
                     "why": "; ".join(wrong)}]
        if wrong:
            return [{"do": "decide", "turn": p["turns"][-1], "why": "; ".join(wrong),
                     "choices": "redo %s | skip %s" % (ph["id"], ph["id"])}]
        if not ph.get("gate"):
            continue
        last = s["turns"][p["turns"][-1]]
        return [dict(_gate(s, ph["id"], _to_read(root, method, s, ph, artifact) or last["reply"],
                           ph["title"]),
                     summary=(last.get("result") or {}).get("summary"))]
    return None


def _to_read(root, method, s, ph, artifact):
    return schedule.draw(root, method, s).get("view", artifact) if ph.get("check") else artifact


def _unit_steps(root, method, s, team):
    steps, plan = [], schedule.approved(root, method, s)
    active = [k for k, u in s["units"].items() if u["stage"] not in PARKED]
    limit = _lanes(team, plan)
    if any(not s["units"][k].get("cwd") for k in active):
        limit = 1          # it is being built in the shared folder, where stories are merged
    stuck = any(u["stage"] == "human" for u in s["units"].values())
    # A plan knows what a stuck story holds up. Without one, it may be everything.
    if len(active) < limit and (method.INDEPENDENT or plan or not stuck):
        ready = {k: u for k, u in s["units"].items() if u["stage"] == "new"}
        ready.update((u["id"], u) for u in method.units(root, s) if u["id"] not in s["units"])
        for uid in schedule.pick(plan, schedule.finished(plan, s), active, limit, ready) \
                if plan else list(ready)[:limit - len(active)]:
            unit = dict(ready[uid], stage="new")
            if plan:
                x, pods = plan["stories"][uid], list(plan["pods"])
                unit.update(pod=x["pod"], scope=x["touches"],
                            lane=pods.index(x["pod"]) if limit > 1 and x["pod"] else None)
            with rs.edit(root) as st:
                st["units"][uid] = unit
            active.append(uid)
    s = rs.load(root)
    queue = any(s["units"][k]["stage"] in ("testing", "tested") for k in active)
    for uid in active:
        for step in _unit_step(s, team, uid, s["units"][uid]):
            if step.get("job") == "combine":
                if queue:
                    continue       # one at a time, so that what was tested is what is merged
                queue = True
            steps.append(step)
    for uid, u in s["units"].items():
        if u["stage"] == "human":
            steps.append({"do": "decide", "unit": uid, "why": u.get("why"),
                          "choices": "redo %s | skip %s" % (uid, uid)})
    if not steps and not active:
        steps += method.closing(root, s)
        waiting = schedule.stalled(plan, s) if plan and not steps else {}
        if waiting:
            steps.append({"do": "decide", "why": "nothing can start: " + "; ".join(
                "%s waits for %s" % (k, ", ".join(v) or "BMAD to list it as ready")
                for k, v in waiting.items()),
                "choices": "redo schedule | redo or skip one of these stories"})
    return steps


def _unit_step(s, team, uid, u):
    stage, step = u["stage"], {"unit": uid}
    if stage == "new":
        if u.get("human_work"):
            return [dict(step, do="ask-human", why="a person does this one: " + u["title"])]
        plan = u.get("spec_checkpoint")
        return [dict(step, do="dispatch", role="dev", job="plan" if plan else "build")]
    if stage == "spec-gate":
        return [_gate(s, "spec:" + uid, u.get("spec"), "check the plan before code is written")]
    if stage == "build":
        return [dict(step, do="dispatch", role="dev", job="build")]
    if stage == "retry":
        if not _stronger(team, s, u):
            return [dict(step, do="decide", why="no untried model left: %s" % u["why"],
                         choices="redo %s | skip %s" % (uid, uid))]
        return [dict(step, do="dispatch", role="dev", job="build", why="escalated: " + u["why"])]
    if stage == "review":
        return [dict(step, do="dispatch", role="reviewer", job="review")]
    if stage == "fix":
        if u.get("failed") and u["failures"] > MAX_FAILURES:
            return [dict(step, do="decide", why="%s, %d times" % (u["why"], u["failures"]),
                         read=u["findings"], choices="redo %s | skip %s" % (uid, uid))]
        if not u.get("failed") and u["rounds"] > team.get("max_review_cycles", 2):
            return [dict(step, do="decide", why="review still wants changes after %d rounds"
                         % (u["rounds"] - 1), read=u["findings"],
                         choices="approve done:%s | redo %s" % (uid, uid))]
        return [dict(step, do="dispatch", role="dev", job="fix")]
    if stage == "question":
        return [dict(step, do="answer-question", turn=u["turn"], why=u["why"],
                     read=s["turns"][u["turn"]]["reply"])]
    if stage == "approved":
        if u.get("done_checkpoint"):
            return [_gate(s, "done:" + uid, u.get("spec"), "sign off the finished story")]
        return [dict(step, do="dispatch", job="combine" if u.get("cwd") or team.get("test")
                     else "finish")]
    if stage == "tested":
        return [dict(step, do="dispatch", job="finish")]
    return []


# --- carrying them out ------------------------------------------------------

def next_step(root, method):
    return advance(root, method)


def follow(root, method, timeout, now=time.monotonic):
    """Wait, and hand work from agent to agent until someone must decide.

    Returns (reports, started, attention). Build to review to fix to done needs
    no judgement, so it does not go through the coordinator. A decision that was
    already handed out does not stop the other lanes a second time.
    """
    end, started = now() + timeout, []
    while True:
        reports = turns.wait(root, max(0, end - now()), method, tests=lambda: tests(root))
        s = rs.load(root)
        if not reports or any(r["state"] in ("dialog", "secret") or
                              r["state"] != "tests" and not _is_current(s, r["turn"])
                              for r in reports):
            return reports, started, []
        told = set(s.get("told", []))
        out = start(root, method)
        started += out["started"]
        if "then" not in out or {
                _key_of(x) for x in out["attention"] if x["do"] != "dialog"} - told:
            return [], started, out["attention"]


def _key_of(step):
    return json.dumps(step, sort_keys=True)


def start(root, method):
    """Start everything that needs no decision; return what does."""
    with rs.one_at_a_time(root):
        out = _start(root, method)
        with rs.edit(root) as s:
            s["told"] = [_key_of(x) for x in out["attention"]]
        return out


def _start(root, method):
    started, attention, failed = [], [], 0
    for _ in range(8):  # finishing a story frees the next one
        steps = advance(root, method)
        todo = [x for x in steps if x["do"] in ("dispatch", "nudge", "correct")]
        attention = [x for x in steps if x["do"] not in ("dispatch", "nudge", "correct", "wait")]
        if not todo:
            break
        again = False
        for x in todo:
            try:
                note, finished = _carry_out(root, method, x)
                started.append(note)
                again = again or finished
            except RuntimeError as e:
                failed += 1
                attention.append({"do": "fix", "why": str(e), "step": x})
        if failed or not again:
            break
    out = {"started": started, "attention": attention}
    if working(root):
        out["then"] = "wait"
    if rs.load(root)["phases"].get("schedule", {}).get("state") == "approved":
        try:
            schedule.draw(root, method)
        except RuntimeError as e:   # the work has started; a stale picture must not hide that
            out["note"] = "schedule.md was not updated: %s" % e
    return out


def _carry_out(root, method, step):
    if step["do"] == "correct":
        t = _continue(root, step["turn"], "A script found this in your file. Correct it: "
                      + step["why"], phase=step["phase"])
        with rs.edit(root) as s:
            p = s["phases"][step["phase"]]
            p["corrections"] = p.get("corrections", 0) + 1
        return "%s: sent back to %s (%s)" % (step["phase"], t["agent"], t["turn"]), False
    if step["do"] == "nudge":
        turns.nudge(root, step["turn"])
        return "nudged %(agent)s (%(turn)s)" % step, False
    if "phase" in step:
        return _start_phase_role(root, method, step), False
    if step["job"] == "combine":
        return combine(root, method, step["unit"]), True
    if step["job"] == "finish":
        return finish(root, method, step["unit"]), True
    return _start_unit(root, method, step), False


def tidy(root, keep):
    """Close idle sessions of finished phases, so panes stay readable."""
    s = rs.load(root)
    busy = {t["agent"] for t in s["turns"].values() if t["state"] in turns.OPEN}
    for name in list(s["agents"]):
        if name not in busy and not keep(name):
            turns.close_agent(root, name)


def _start_phase_role(root, method, step):
    s, team = rs.load(root), rs.team(root)
    if step["phase"] != "views" and "views" in s["phases"] and \
            s["phases"].get("direction", {}).get("state") in ("approved", "skipped"):
        tidy(root, lambda n: not n.endswith(":view"))
    ph = next(p for p in _phases(root, method, s) if p["id"] == step["phase"])
    name, setup = step["role"], None
    if ph.get("vary"):
        # Independent views are worth more from different vendors.
        name = "%s:view" % step["role"]
        options = [c for c in turns.candidates(team, step["role"])
                   if engines.status(c["engine"]) == "ready" and c["engine"] not in _resting(s)]
        setup = options[ph["roles"].index(step["role"]) % len(options)] if options else None
    setup = setup or turns.choose(team, name, skip=_resting(s))
    prompt = schedule.prompt(root, method, s, ph) if ph["id"] in ("priorities", "schedule") \
        else method.phase_prompt(root, s, ph, step["role"], setup["engine"])
    t = turns.dispatch(root, name, prompt, fresh=True, setup=_if_changed(s, name, setup))
    with rs.edit(root) as st:
        p = st["phases"].setdefault(ph["id"], {"turns": []})
        p["state"] = "running"
        p["turns"].append(t["id"])
    return "%s: %s on %s (%s)" % (ph["id"], name, t["engine"], t["id"])


def _warm_reviewer(root, team, uid, u, suffix, cwd):
    """Open the reviewer's session while the builder works, so review starts at once.

    It also brings up a sign-in or trust question early. It costs no tokens.
    """
    s, name = rs.load(root), "reviewer" + suffix
    try:
        setup = turns.choose(team, name, engines.VENDOR[u["engine"]], _resting(s))
        if _if_changed(s, name, setup, cwd) or s["agents"][name]["surface"] not in turns.bmux.surfaces():
            turns.open_agent(root, name, setup, cwd)
    except RuntimeError as e:
        return " (reviewer not ready: %s)" % e
    return ""


def _if_changed(s, name, setup, cwd=None):
    """The setup, unless the agent's open and unused session already has it."""
    a = s["agents"].get(name)
    same = a and a.get("fresh") and (not cwd or a.get("cwd", cwd) == cwd) and all(a.get(k) == setup.get(k) for k in ("engine", "model", "effort"))
    return None if same else setup


def _start_unit(root, method, step):
    s, team, uid = rs.load(root), rs.team(root), step["unit"]
    u, job = dict(s["units"][uid]), step["job"]
    lane = u.get("lane") is not None
    suffix = _suffix(u)
    if u["stage"] == "new":
        pair = ("dev" + suffix, "reviewer" + suffix)
        tidy(root, lambda n: turns.role_of(n) in ("dev", "reviewer") if lane else n in pair)
    if job in ("plan", "build") and u["stage"] in ("new", "retry", "build"):
        prepare_tree(root, method, uid, u)
    cwd = u.get("cwd") or root

    if job == "review":
        builder = u["setup"]["engine"]
        again = bool(u.get("reviewed")) and u.get("reviewer") not in u.get("bad_reviewers", [])
        name = "reviewer" + suffix
        setup = turns.choose(team, name, engines.VENDOR[builder],
                             _resting(s) + u.get("bad_reviewers", []))
        prompt = method.review_prompt(root, uid, u, setup["engine"], again)
        t = turns.dispatch(root, name, prompt, "review", uid, fresh=not again, readonly=True,
                           setup=None if again else _if_changed(s, name, setup, cwd), cwd=cwd)
        change = {"stage": "reviewing", "reviewer": t["engine"],
                  "reviewed": rs.git(cwd, "rev-parse", "HEAD")}
    elif job == "fix":
        name = "dev" + suffix
        t = turns.dispatch(root, name, method.fix_prompt(root, uid, u), unit=uid, cwd=cwd)
        change = {"stage": "fixing"}
    else:
        name = "dev" + suffix
        setup = _stronger(team, s, u) if u["stage"] == "retry" else \
            u.get("setup") or turns.choose(team, name, skip=_resting(s))
        prompt = method.build_prompt(root, uid, u, setup["engine"], job)
        t = turns.dispatch(root, name, prompt, "artifact", uid, fresh=True,
                           setup=_if_changed(s, name, setup, cwd), cwd=cwd, check=job)
        change = {"stage": "planning" if job == "plan" else "building", "reviewed": None,
                  "setup": {k: setup.get(k) for k in ("engine", "model", "effort", "flags")}}
    with rs.edit(root) as st:
        for k in ("base", "cwd", "branch", "saved"):
            if k in u:
                st["units"][uid][k] = u[k]
        st["units"][uid].update(change, turn=t["id"])
    note = _warm_reviewer(root, team, uid, t, suffix, cwd) if job == "build" else ""
    return "%s: %s by %s (%s)%s" % (uid, job, t["engine"], t["id"], note)


# --- git --------------------------------------------------------------------

def _git(root, *args):
    p = subprocess.run(["git", "-C", root, *args], text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode:
        raise RuntimeError("git %s: %s" % (args[0], (p.stderr or p.stdout).strip()[-300:]))
    return p.stdout.strip()


def prepare_tree(root, method, uid, u):
    """A clean work branch to build on. Never discards anything."""
    outputs = method.output_folder(root)
    branch = rs.git(root, "symbolic-ref", "--short", "HEAD")
    if branch in ("main", "master") or not branch:
        _git(root, "switch", "-c", "bmad-run/work-%s" % time.strftime("%Y%m%d-%H%M%S"))
    tree = rs.path(root, "worktrees", u["pod"]) if u.get("lane") is not None else root
    if u["stage"] == "retry":
        _save_attempt(u.get("cwd") or root, uid, u)
        method.reset(root, uid, u)
    else:
        _set_aside(root, uid, tree)
    method.mark_started(root, uid)
    rs.commit(root, outputs, "docs: update BMAD planning files")
    others = rs.dirty(root)
    if others:
        raise RuntimeError("commit or ignore these files first; the builder needs a clean tree: "
                           + ", ".join(others[:8]))
    if tree != root and not u.get("cwd"):
        u.update(cwd=tree, branch=_pod_tree(root, method, uid, tree))
    if not u.get("base"):
        u["base"] = _git(u.get("cwd") or root, "rev-parse", "HEAD")
    with rs.edit(root) as s:
        s.setdefault("trees", {})[tree] = uid


def _pod_tree(root, method, uid, tree):
    """Put the pod's own copy of the project on a new branch for this story.

    The copy stays from story to story: its dependencies are installed once, and
    a CLI asks once whether the folder is trusted.
    """
    base = "bmad-run/story-" + uid.replace("/", "-")
    branch, n = base, 1
    while rs.git(root, "rev-parse", "--verify", "-q", "refs/heads/" + branch):
        n += 1
        branch = "%s-%d" % (base, n)
    if os.path.isdir(tree):
        left = rs.dirty(tree)
        if left:
            raise RuntimeError("%s has uncommitted files: %s" % (tree, ", ".join(left[:5])))
        old = rs.git(tree, "symbolic-ref", "--short", "HEAD")
        _git(tree, "switch", "-q", "-c", branch, _git(root, "rev-parse", "HEAD"))
        if old.startswith("bmad-run/story-"):
            rs.git(tree, "branch", "-d", old)       # refuses when it is not merged
        return branch
    if not rs.git(root, "ls-files", "_bmad"):
        raise RuntimeError("each lane works in its own copy, so _bmad/ and the skills must be "
                           "committed; or set `parallel` to 1")
    _git(root, "worktree", "prune")
    _git(root, "worktree", "add", "-q", "-b", branch, tree)
    # Files git ignores: BMAD's personal settings and the permission rules.
    ignored = rs.git(root, "ls-files", "-o", "-i", "--exclude-standard", "--", "_bmad",
                     ".claude/settings.local.json").splitlines()
    for name in ignored:
        if name.endswith((".toml", ".yaml", ".json", ".md")):
            os.makedirs(os.path.dirname(os.path.join(tree, name)), exist_ok=True)
            shutil.copy2(os.path.join(root, name), os.path.join(tree, name))
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "setup_project_hooks.sh")
    p = subprocess.run(["bash", script, tree], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True)
    if p.returncode:
        raise RuntimeError("no permission rules in %s: %s" % (tree, p.stdout.strip()[-200:]))
    return branch


def clear_trees(root):
    """Remove the pods' copies when nobody works there. git keeps any with open changes."""
    busy = {u.get("cwd") for u in rs.load(root)["units"].values() if u["stage"] not in PARKED}
    folder, kept = rs.path(root, "worktrees"), []
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        tree = os.path.join(folder, name)
        if tree not in busy:
            rs.git(root, "worktree", "remove", tree)
        if os.path.exists(tree):
            kept.append(tree)
    return kept


def _set_aside(root, uid, tree):
    """Take a stuck or skipped story's unfinished work off a folder before the next one.

    Only the last story that used it: anything older has finished work on top.
    """
    s = rs.load(root)
    last = s.get("trees", {}).get(tree)
    u = s["units"].get(last)
    if last == uid or not u or u.get("stage") not in ("human", "dropped") or not u.get("base"):
        return
    if s["turns"].get(u.get("turn"), {}).get("state") in turns.OPEN:
        raise RuntimeError("%s was skipped but its agent still works in this folder; "
                           "wait for it or close it" % last)
    _save_attempt(tree, last, u)
    with rs.edit(root) as st:
        # Without these, a later `redo` starts fresh instead of stepping back again.
        for k in ("base", "cwd", "branch"):
            st["units"][last].pop(k, None)
        if u.get("saved"):
            st["units"][last]["saved"] = u["saved"]


def _save_attempt(cwd, uid, u):
    """Put a failed attempt's commits and edits on a side branch, then step back."""
    base = u.get("base")
    head = rs.git(cwd, "rev-parse", "HEAD")
    if not base or (head == base and not rs.dirty(cwd)):
        return
    here = _git(cwd, "symbolic-ref", "--short", "HEAD")
    side = "bmad-run/attempt-%s-%d" % (uid.replace("/", "-"), u.get("attempts", 1))
    _git(cwd, "checkout", "-q", "-b", side)      # `switch` refuses in the middle of a merge
    if rs.dirty(cwd):
        _git(cwd, "add", "-A")
        _git(cwd, "commit", "-q", "-m", "wip: unfinished attempt at %s" % uid)
    # Everything after `base` is now reachable from `side`; only then move back.
    _git(cwd, "branch", "-f", here, base)
    _git(cwd, "switch", "-q", here)
    u["saved"] = side


def _unmerged(cwd):
    return rs.git(cwd, "diff", "--name-only", "--diff-filter=U").splitlines()


def _keep_finished_notes(cwd, method):
    """Settle a conflict that is only in notes BMAD generates: keep the finished ones."""
    files = _unmerged(cwd)
    if not files or not all(fnmatch.fnmatch(os.path.basename(f), getattr(method, "GENERATED", ""))
                            for f in files):
        return False
    _git(cwd, "checkout", "-q", "--theirs", "--", *files)
    _git(cwd, "add", "--", *files)
    return True


def combine(root, method, uid):
    """Join a story with the finished work in its own folder, and test the result there.

    The shared branch only ever receives what passed, so it cannot break.
    """
    u = dict(rs.load(root)["units"][uid])
    cwd = u.get("cwd") or root
    left = rs.dirty(cwd, () if u.get("cwd") else (method.output_folder(root),))
    if left:
        raise RuntimeError("%s left uncommitted files in %s: %s" % (uid, cwd, ", ".join(left[:5])))
    note = "combined"
    if u.get("cwd"):
        head = _git(root, "rev-parse", "HEAD")
        title = "Combine %s with the finished stories" % uid
        try:
            try:
                _git(cwd, "merge", "-q", "-m", title, head)
            except RuntimeError:
                if not _keep_finished_notes(cwd, method):
                    raise
                _git(cwd, "commit", "-q", "-m", title)
            u["reviewed"] = _git(cwd, "rev-parse", "HEAD")
        except RuntimeError as e:
            files = _unmerged(cwd)
            rs.git(cwd, "merge", "--abort")
            if not files:
                raise RuntimeError("%s cannot be combined with the finished work: %s" % (uid, e))
            _send_back(root, uid, u, "conflict", "Merging the finished stories (commit %s) into this "
                       "one conflicts in:\n\n%s\n\nWhat they did: `git log %s..%s`\n"
                       % (head, "\n".join("- `%s`" % f for f in files), u["base"], head))
            u["reviewed"] = head       # the reviewer sees the whole story on the new base
            note = "conflict in %s, back to its builder" % ", ".join(files[:3])
        u.update(base=head, onto=head)
    command = rs.team(root).get("test")
    if u["stage"] != "fix":
        u["stage"] = "tested"
        if command:
            u.update(stage="testing", job=checks.start(root, uid, cwd, command))
            note = "full test run"
    with rs.edit(root) as s:
        s["units"][uid].update(u)
    return "%s: %s" % (uid, note)


def finish(root, method, uid):
    """Bring a tested story to the shared branch, and record it as done."""
    u = rs.load(root)["units"][uid]
    outputs = method.output_folder(root)
    code = ("--", ".", ":(exclude)" + outputs)
    if u.get("cwd"):
        # Starting another story may have committed planning files; code must be as tested.
        moved = rs.git(root, "diff", "--name-only", "%s..HEAD" % u["onto"], *code)
        try:
            if moved:
                raise RuntimeError("the shared branch changed during the test run")
            _git(root, "merge", "-q", "--no-ff", "-m", "Merge story %s" % uid, u["branch"])
        except RuntimeError as e:
            rs.git(root, "merge", "--abort")
            with rs.edit(root) as s:
                s["units"][uid]["stage"] = "approved"
            return "%s: combining again (%s)" % (uid, e)
    changed = rs.git(u.get("cwd") or root, "diff", "--name-only", "%s..HEAD" % u["base"],
                     *code).splitlines() if u.get("base") else []
    method.mark_done(root, uid, u)
    rs.commit(root, outputs, "chore: mark story %s done" % uid)
    with rs.edit(root) as s:
        s["units"][uid].update(stage="done", outside=schedule.outside(changed, u.get("scope")))
    return "%s: done" % uid


# --- decisions --------------------------------------------------------------

def decide(root, method, gate, approved, notes="", lanes=None):
    """Record a gate decision. A rejection sends the notes to the author."""
    s = rs.load(root)
    kind, _, uid = gate.partition(":")
    if kind in ("spec", "done") and uid in s["units"]:
        u = s["units"][uid]
        if not approved:
            return _continue(root, u["turn"] if kind == "spec" else None, notes, unit=uid)
        if kind == "spec" and u["stage"] != "spec-gate" or \
                kind == "done" and u["stage"] not in ("approved", "fix"):
            raise RuntimeError("%s is at %s; there is nothing to approve" % (uid, u["stage"]))
        with rs.edit(root) as st:
            if kind == "spec":
                st["units"][uid]["stage"] = "build"
            else:
                st["units"][uid].update(stage="approved", done_checkpoint=False)
    else:
        ph = next((p for p in _phases(root, method, s) if p["id"] == gate), None)
        if not ph:
            raise RuntimeError("no gate %r" % gate)
        p = s["phases"].get(gate)
        if not approved:
            if not p:
                return redo(root, gate, notes)
            return _continue(root, p["turns"][-1], notes, phase=gate)
        if ph.get("check"):
            schedule.approve(root, method, lanes)
        with rs.edit(root) as st:
            st["phases"].setdefault(gate, {"turns": []})["state"] = "approved"
    rs.log(root, "approvals.jsonl", gate=gate, approved=approved,
           by="orchestrator" if s["mode"] == "auto" else "human", notes=notes)
    return {"gate": gate, "approved": approved}


def _continue(root, tid, notes, phase=None, unit=None):
    """Send notes or an answer to the agent that wrote a turn, in its session."""
    if not notes:
        raise RuntimeError("say what should change (on stdin)")
    s = rs.load(root)
    if unit and not tid:
        path = rs.path(root, "replies", "signoff-%s.md" % unit.replace("/", "-"))
        rs.write(path, "Changes requested at sign-off:\n\n%s\n" % notes)
        with rs.edit(root) as st:
            st["units"][unit].update(stage="fix", rounds=1, findings=path, failed=None)
        return {"unit": unit, "next": "fix"}
    old = s["turns"][tid]
    t = turns.dispatch(root, old["agent"], notes, old["kind"], old["unit"], check=old.get("check"))
    with rs.edit(root) as st:
        if phase:
            p = st["phases"][phase]
            p["turns"] = [t["id"] if x == tid else x for x in p["turns"]]
            p["state"] = "running"
        if unit:
            u = st["units"][unit]
            u.update(turn=t["id"], stage=u.get("resume") or
                     {"spec-gate": "planning"}.get(u["stage"], u["stage"]))
    return {"turn": t["id"], "agent": t["agent"]}


def reply(root, tid, text):
    """Answer an agent's STATUS: question in the same session."""
    s = rs.load(root)
    phase = next((k for k, p in s["phases"].items() if tid in p["turns"]), None)
    unit = s["turns"][tid]["unit"]
    return _continue(root, tid, text, phase, unit if unit in s["units"] else None)


def redo(root, name, notes=""):
    """Start a phase or story again from the beginning, in a new session."""
    if name == "schedule":
        schedule.forget_crew(root)
    with rs.edit(root) as s:
        if name in s["units"]:
            u = s["units"][name]
            checks.stop(u.get("job") if u["stage"] == "testing" else None)
            u.update(failures=0, failed=None, stage="retry" if u.get("base") else "new", rounds=0, bad_reviewers=[],
                     tried=[], attempts=u.get("attempts", 0) if u.get("base") else 0, notes=notes)
            u["why"] = notes or "started again"
        else:
            s["phases"].pop(name, None)
            s["phases"][name] = {"state": "redo", "turns": [], "notes": notes}
    return {"redo": name}


def skip(root, name, method=None):
    story = method and name not in rs.load(root)["units"] and next(
        (x for x in method.stories(root) if x["id"] == name), None)
    with rs.edit(root) as s:
        if story:
            s["units"][name] = {"id": name, "title": story["title"]}
        if name in s["units"]:
            u = s["units"][name]
            checks.stop(u.get("job") if u.get("stage") == "testing" else None)
            u["stage"] = "dropped"
        else:
            s["phases"].setdefault(name, {"turns": []})["state"] = "skipped"
    rs.log(root, "approvals.jsonl", gate=name, skipped=True)
    return {"skipped": name}
