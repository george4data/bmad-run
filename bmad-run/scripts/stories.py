"""What happens next: planning phases, then a build-review loop per story.

`advance` turns finished turns into the next set of steps. Steps with
do=dispatch are started by code. Every other step needs a decision, and says so.
Version differences live in `method`; nothing here names a BMAD version.
"""
import os
import time

import engines
import runstate as rs
import schedule
import turns

MAX_ATTEMPTS = 3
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
            u["findings"] = res["path"]
            u["stage"] = "fix"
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


def _suffix(uid, u, parallel):
    """Which pair of sessions takes a story: its pod's, its own, or the only one."""
    return ":" + u["pod"] if u.get("pod") else ":" + uid if parallel else ""


def _lanes(team, method):
    # BMAD 6 records no dependencies, and nothing tests a merge yet.
    return max(1, int(team.get("parallel", 1))) if method.INDEPENDENT else 1


def _stronger(team, s, u):
    """A setup this story has not tried: another engine, or the same one deeper."""
    tried, rest = u.get("tried", []), _resting(s)
    options = turns.candidates(team, "dev" + _suffix("", u, False))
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
    waiting = any(t["state"] in turns.OPEN for t in s["turns"].values())

    phase_steps = _phase_steps(root, method, s, team)
    if phase_steps is not None:
        steps += phase_steps
    else:
        steps += _unit_steps(root, method, s, team)
    if not steps:
        steps = [{"do": "wait"} if waiting else {"do": "finished"}]
    return steps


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
    steps, limit = [], _lanes(team, method)
    plan = schedule.approved(root, method, s)
    active = [k for k, u in s["units"].items() if u["stage"] not in ("done", "human", "dropped")]
    stuck = any(u["stage"] == "human" for u in s["units"].values())
    # A plan knows what a stuck story holds up. Without one, it may be everything.
    if len(active) < limit and (method.INDEPENDENT or plan or not stuck):
        ready = {u["id"]: u for u in method.units(root, s) if u["id"] not in s["units"]}
        for uid in schedule.pick(plan, schedule.finished(plan, s), active, limit, ready) \
                if plan else list(ready):
            if len(active) >= limit:
                break
            unit = ready[uid]
            if plan:
                x = plan["stories"][uid]
                unit.update(pod=x["pod"], scope=x["touches"])
            with rs.edit(root) as st:
                st["units"][unit["id"]] = dict(unit, stage="new")
            active.append(unit["id"])
    s = rs.load(root)
    for uid in active:
        steps += _unit_step(s, team, uid, s["units"][uid])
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
        if u["rounds"] > team.get("max_review_cycles", 2):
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
        return [dict(step, do="dispatch", job="finish")]
    return []


# --- carrying them out ------------------------------------------------------

def next_step(root, method):
    return advance(root, method)


def follow(root, method, timeout, now=time.monotonic):
    """Wait, and hand work from agent to agent until someone must decide.

    Returns (reports, started, attention). Build to review to fix to done needs
    no judgement, so it does not go through the coordinator.
    """
    end, started = now() + timeout, []
    while True:
        reports = turns.wait(root, max(0, end - now()), method)
        s = rs.load(root)
        if not reports or any(r["state"] in ("dialog", "secret") or not _is_current(s, r["turn"])
                              for r in reports):
            return reports, started, []
        out = start(root, method)
        started += out["started"]
        if out["attention"] or "then" not in out:
            return [], started, out["attention"]


def start(root, method):
    """Start everything that needs no decision; return what does."""
    with rs.one_at_a_time(root):
        return _start(root, method)


def _start(root, method):
    started, attention, failed = [], [], 0
    for _ in range(4):  # finishing a story frees the next one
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
    if any(t["state"] in turns.OPEN for t in rs.load(root)["turns"].values()):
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
        if _if_changed(s, name, setup) or s["agents"][name]["surface"] not in turns.bmux.surfaces():
            turns.open_agent(root, name, setup, cwd)
    except RuntimeError as e:
        return " (reviewer not ready: %s)" % e
    return ""


def _if_changed(s, name, setup):
    """The setup, unless the agent's open and unused session already has it."""
    a = s["agents"].get(name)
    same = a and a.get("fresh") and all(a.get(k) == setup.get(k) for k in ("engine", "model", "effort"))
    return None if same else setup


def _start_unit(root, method, step):
    s, team, uid = rs.load(root), rs.team(root), step["unit"]
    u, job = dict(s["units"][uid]), step["job"]
    parallel = _lanes(team, method) > 1
    suffix = _suffix(uid, u, parallel)
    if u["stage"] == "new":
        pair = ("dev" + suffix, "reviewer" + suffix)
        tidy(root, lambda n: turns.role_of(n) in ("dev", "reviewer") if parallel else n in pair)
    if job in ("plan", "build") and u["stage"] in ("new", "retry", "build"):
        prepare_tree(root, method, uid, u, parallel)
    cwd = u.get("cwd") or root

    if job == "review":
        builder = u["setup"]["engine"]
        again = u.get("rounds", 0) > 0 and u.get("reviewer") not in u.get("bad_reviewers", [])
        name = "reviewer" + suffix
        setup = turns.choose(team, name, engines.VENDOR[builder],
                             _resting(s) + u.get("bad_reviewers", []))
        prompt = method.review_prompt(root, uid, u, setup["engine"], again)
        t = turns.dispatch(root, name, prompt, "review", uid, fresh=not again, readonly=True,
                           setup=None if again else _if_changed(s, name, setup), cwd=cwd)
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
                           setup=_if_changed(s, name, setup), cwd=cwd, check=job)
        change = {"stage": "planning" if job == "plan" else "building",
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
    p = turns.subprocess.run(["git", "-C", root, *args], text=True,
                             stdout=turns.subprocess.PIPE, stderr=turns.subprocess.PIPE)
    if p.returncode:
        raise RuntimeError("git %s: %s" % (args[0], (p.stderr or p.stdout).strip()[-300:]))
    return p.stdout.strip()


def prepare_tree(root, method, uid, u, parallel):
    """A clean work branch to build on. Never discards anything."""
    outputs = method.output_folder(root)
    branch = rs.git(root, "symbolic-ref", "--short", "HEAD")
    if branch in ("main", "master") or not branch:
        _git(root, "switch", "-c", "bmad-run/work-%s" % time.strftime("%Y%m%d-%H%M%S"))
    if u["stage"] == "retry":
        _save_attempt(u.get("cwd") or root, uid, u)
        method.reset(root, uid, u)
    elif not parallel:
        _set_aside(root, uid)
    method.mark_started(root, uid)
    rs.commit(root, outputs, "docs: update BMAD planning files")
    others = rs.dirty(root)
    if others:
        raise RuntimeError("commit or ignore these files first; the builder needs a clean tree: "
                           + ", ".join(others[:8]))
    if parallel and not u.get("cwd"):
        if not rs.git(root, "ls-files", "_bmad"):
            raise RuntimeError("parallel stories need _bmad/ committed, or set parallel to 1")
        tree = rs.path(root, "worktrees", uid.replace("/", "-"))
        u["branch"] = "bmad-run/story-%s" % uid.replace("/", "-")
        _git(root, "worktree", "add", "-q", "-b", u["branch"], tree)
        u["cwd"] = tree
    if not u.get("base"):
        u["base"] = _git(u.get("cwd") or root, "rev-parse", "HEAD")
    if not u.get("cwd"):
        with rs.edit(root) as s:
            s["tree"] = uid


def _set_aside(root, uid):
    """Take a stuck or skipped story's unfinished work off the branch before the next one.

    Only the last story that used this folder: anything older has finished work on top.
    """
    s = rs.load(root)
    last = s.get("tree")
    u = s["units"].get(last)
    if last == uid or not u or u.get("stage") not in ("human", "dropped") or not u.get("base"):
        return
    if s["turns"].get(u.get("turn"), {}).get("state") in turns.OPEN:
        raise RuntimeError("%s was skipped but its agent still works in this folder; "
                           "wait for it or close it" % last)
    _save_attempt(root, last, u)
    with rs.edit(root) as st:
        # Without a base, a later `redo` starts fresh instead of stepping back again.
        st["units"][last].pop("base")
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
    _git(cwd, "switch", "-q", "-c", side)
    if rs.dirty(cwd):
        _git(cwd, "add", "-A")
        _git(cwd, "commit", "-q", "-m", "wip: unfinished attempt at %s" % uid)
    # Everything after `base` is now reachable from `side`; only then move back.
    _git(cwd, "branch", "-f", here, base)
    _git(cwd, "switch", "-q", here)
    u["saved"] = side


def finish(root, method, uid):
    """Merge a parallel story, record it as done, and commit the record."""
    u = rs.load(root)["units"][uid]
    changed = rs.git(u.get("cwd") or root, "diff", "--name-only", "%s..HEAD" % u["base"], "--", ".",
                     ":(exclude)" + method.output_folder(root)).splitlines() if u.get("base") else []
    if u.get("cwd"):
        left = rs.dirty(u["cwd"])
        if left:
            raise RuntimeError("%s left uncommitted files in %s: %s"
                               % (uid, u["cwd"], ", ".join(left[:5])))
        try:
            _git(root, "merge", "--no-ff", "-m", "Merge story %s" % uid, u["branch"])
        except RuntimeError as e:
            rs.git(root, "merge", "--abort")
            raise RuntimeError("%s conflicts with the work branch; ask dev to merge it in %s (%s)"
                               % (uid, u["cwd"], e))
        for role in ("dev", "reviewer"):
            turns.close_agent(root, role + _suffix(uid, u, True))
        _git(root, "worktree", "remove", u["cwd"])
    method.mark_done(root, uid, u)
    rs.commit(root, method.output_folder(root), "chore: mark story %s done" % uid)
    with rs.edit(root) as s:
        s["units"][uid].update(stage="done", outside=schedule.outside(changed, u.get("scope")))
    return "%s: done" % uid


# --- decisions --------------------------------------------------------------

def decide(root, method, gate, approved, notes=""):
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
            schedule.approve(root, method)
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
            st["units"][unit].update(stage="fix", rounds=1, findings=path)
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
            u.update(stage="retry" if u.get("base") else "new", rounds=0, bad_reviewers=[],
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
            s["units"][name]["stage"] = "dropped"
        else:
            s["phases"].setdefault(name, {"turns": []})["state"] = "skipped"
    rs.log(root, "approvals.jsonl", gate=name, skipped=True)
    return {"skipped": name}
