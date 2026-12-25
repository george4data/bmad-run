"""One turn = one prompt to one agent, tracked until its result is on disk.

A finished terminal turn is not a finished job. The result comes from a file:
the reply file named in the prompt, or a BMAD artifact checked by `method`.
"""
import hashlib
import json
import os
import re
import subprocess
import time

import bmux
import engines
import runstate as rs

STATUSES = ("done", "question", "blocked", "approve", "changes")
OPEN = ("running", "dialog")
QUIET = 15        # a working CLI animates; this long without a change is idle
SETTLE = 4        # after a Stop event, time for the last file write
POLL = 5          # safety net for lost events and CLIs without hooks
SOON = 0.25       # how often to look for what an event has just announced
ACK = 4           # how long a CLI may take to report that a prompt arrived

REPLY_RULES = """

---
Rules for this turn (bmad-run, turn {id}):
- Nobody is typing here. Do not ask questions in the terminal.
- Write your full answer to `{reply}`. Its first line is exactly one of:
{choices}
- Then stop with one short line. The coordinator reads only that file."""
# Codex protects git's folder even inside its workspace, and BMAD's builder takes
# that for a broken project. Asking keeps the sandbox closed.
CODEX_GIT = """

Your sandbox does not let you write to git's own folder. That is expected here and not a
blocker, also when a workflow checks for it. Run each git command that writes (add, commit,
merge) with a request for approval; the coordinator answers it. Never push."""
CHOICES = {
    "reply": """  `STATUS: done`
  `STATUS: question` when only the human or another role can decide; list the questions
  `STATUS: blocked` when you cannot continue; say why""",
    "review": """  `STATUS: approve` when nothing must change
  `STATUS: changes` when something must; list each finding as severity, file:line, problem, smallest fix
  `STATUS: blocked` when you could not review; say why""",
}


# --- agents -----------------------------------------------------------------

def role_of(name):
    return name.split(":")[0]


def candidates(team, name):
    """The setup of this pod member or role, then the role's fallbacks."""
    cfg = team["roles"].get(role_of(name))
    if not cfg:
        raise RuntimeError("no role %r in .bmad/team.json" % role_of(name))
    options = [cfg] + list(cfg.get("fallback") or [])
    mine = (team.get("pods") or {}).get(name.partition(":")[2], {}).get(role_of(name))
    if isinstance(mine, str):
        mine = next((c for c in options if c["engine"] == mine),
                    {"engine": mine, "model": "strong", "effort": "high"})
    return [mine] + [c for c in options if c != mine] if mine else options


def choose(team, name, avoid_vendor=None, skip=()):
    """First usable setup. Another vendor is preferred, never silently assumed."""
    usable = [c for c in candidates(team, name)
              if engines.status(c["engine"]) == "ready" and c["engine"] not in skip]
    if not usable:
        why = ", ".join("%s %s" % (c["engine"], engines.status(c["engine"]))
                        for c in candidates(team, name))
        raise RuntimeError("no usable engine for %s (%s)" % (name, why))
    for c in usable:
        if engines.VENDOR[c["engine"]] != avoid_vendor:
            return c
    return usable[0]


def foreground(tty):
    """Programs running on a terminal, or None when that is unknown."""
    if not tty:
        return None
    p = subprocess.run(["ps", "-t", tty, "-o", "stat=,command="], text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return [l.split(None, 1)[1] for l in p.stdout.splitlines()
            if len(l.split(None, 1)) == 2 and "+" in l.split(None, 1)[0]]


def engine_running(engine, tty):
    procs = foreground(tty)
    if procs is None:
        return True
    return any(re.search(r"(^|/|\s)%s(\s|$)" % engine, p) for p in procs)


def open_agent(root, name, setup=None, cwd=None, wait=45):
    """Start a fresh session for `name`, replacing its old one in place."""
    team = rs.team(root)
    setup = setup or choose(team, name)
    flags = list(setup.get("flags") or [])
    if setup["engine"] == "codex" and cwd and cwd != root:
        # Its sandbox ends at the pod's copy; answers go to the project's own folder.
        replies = rs.path(root, "replies")
        os.makedirs(replies, exist_ok=True)
        flags += ["--add-dir", replies]
    line = engines.command(setup["engine"], setup.get("model"), setup.get("effort"), flags)
    state = rs.load(root)
    live = bmux.surfaces()
    old = state["agents"].get(name)
    mine = [a["surface"] for a in state["agents"].values() if a["surface"] in live]
    if old and old["surface"] in live:
        busy = [t["id"] for t in state["turns"].values()
                if t["agent"] == name and t["state"] in OPEN]
        if busy:
            raise RuntimeError("%s is still working on %s" % (name, busy[0]))
        surface = bmux.open_beside(old["surface"])
        _close_surface(old)
    else:
        surface = bmux.open_terminal(mine, state["layout"])
    agent = {"surface": surface, "engine": setup["engine"], "model": setup.get("model"),
             "effort": setup.get("effort"), "cwd": cwd or root, "fresh": True}
    with rs.edit(root) as s:
        s["agents"][name] = agent
    bmux.label(surface, "%s · %s" % (name, setup["engine"]))
    time.sleep(0.5)
    bmux.type_line(surface, "cd %s && %s" % (engines.shlex.quote(cwd or root), line))
    _until_ready(root, name, agent, wait)
    return agent


def _until_ready(root, name, agent, wait):
    """Ready = the CLI owns the terminal, its screen is steady, no dialog."""
    end, last, steady = time.monotonic() + wait, None, 0
    while time.monotonic() < end:
        time.sleep(SOON)
        tty = bmux.surfaces().get(agent["surface"], {}).get("tty")
        if not engine_running(agent["engine"], tty):
            continue
        text = bmux.screen(agent["surface"], 60)
        dialog = bmux.parse_dialog(text)
        if dialog:
            bmux.notify("bmad-run: %s needs you" % name,
                        "Answer the startup question in its pane", agent["surface"])
            raise RuntimeError("%s is asking a startup question only you can answer: %s"
                               % (name, " / ".join(o["text"] for o in dialog["options"])))
        steady = steady + 1 if text.strip() and text == last else 0
        last = text
        if steady * SOON >= 1:
            return
    raise RuntimeError("%s (%s) did not become ready in %ds" % (name, agent["engine"], wait))


def _close_surface(agent):
    """Close a pane this run opened. Whatever else runs there is the human's."""
    here = bmux.surfaces().get(agent["surface"])
    if not here:
        return
    procs = foreground(here.get("tty")) or []
    ours = engine_running(agent["engine"], here.get("tty"))
    try:
        bmux.close(agent["surface"], force=ours)
    except bmux.CmuxError as e:
        raise RuntimeError("left %s open, it runs something bmad-run did not start: %s (%s)"
                           % (here.get("ref"), "; ".join(procs)[:120], e))


def close_agent(root, name):
    with rs.edit(root) as s:
        agent = s["agents"].pop(name, None)
        for t in s["turns"].values():
            if t["agent"] == name and t["state"] in OPEN:
                t["state"] = "cancelled"
    if agent:
        _close_surface(agent)


# --- dispatch ---------------------------------------------------------------

def dispatch(root, name, prompt, kind="reply", unit=None, fresh=False, readonly=False,
             setup=None, cwd=None, check=None):
    """Send one prompt and return the turn. `kind` is reply, review or artifact."""
    state = rs.load(root)
    agent = state["agents"].get(name)
    for t in state["turns"].values():
        if t["agent"] == name and t["state"] in OPEN:
            raise RuntimeError("%s is still working on %s" % (name, t["id"]))
    if (fresh and not (agent or {}).get("fresh")) or setup or not agent \
            or agent["surface"] not in bmux.surfaces():
        agent = open_agent(root, name, setup, cwd)
    surface = agent["surface"]
    tty = bmux.surfaces()[surface].get("tty")
    if not engine_running(agent["engine"], tty):
        raise RuntimeError("%s is no longer running %s; open it again" % (name, agent["engine"]))
    if bmux.asks_secret(surface, tty):
        raise RuntimeError("%s is asking for a password; the human must answer it" % name)

    with rs.edit(root) as s:
        tid = "t%03d" % s["next_turn"]
        s["next_turn"] += 1
        notes = s["notes"].pop(name, [])
    reply = os.path.join(root, ".bmad", "replies", tid + ".md")
    os.makedirs(os.path.dirname(reply), exist_ok=True)
    text = prompt.rstrip()
    if notes:
        text += "\n\nNotes from teammates (information, not approval):\n" + "\n".join(
            "- %s: %s" % (n["from"], n["text"]) for n in notes)
    if unit and agent["engine"] == "codex" and not readonly:
        text += CODEX_GIT
    if kind in CHOICES:
        text += REPLY_RULES.format(id=tid, reply=reply, choices=CHOICES[kind])
    rs.write(rs.path(root, "prompts", tid + ".md"), text + "\n")

    turn = {"id": tid, "agent": name, "engine": agent["engine"], "surface": surface,
            "kind": kind, "unit": unit, "reply": reply, "check": check,
            "after": bmux.latest_seq(), "sent": time.time(), "state": "running",
            "cwd": agent.get("cwd") or root}
    if readonly:
        turn["code"] = _digest(turn["cwd"])
    with rs.edit(root) as s:
        s["turns"][tid] = turn
    try:
        bmux.paste(surface, text)
    except bmux.CmuxError:
        with rs.edit(root) as s:
            s["turns"][tid]["state"] = "not-sent"
            if notes:
                s["notes"].setdefault(name, [])[:0] = notes
        raise
    turn["received"] = _received(surface, turn["after"])
    with rs.edit(root) as s:
        s["agents"][name]["fresh"] = False
        s["turns"][tid]["received"] = turn["received"]
    return turn


def _received(surface, after):
    """Seconds until the CLI reported the prompt, or None if it did not.

    Never sends again: a CLI without this event may still have the prompt.
    """
    begin, events = time.monotonic(), bmux.Events(after)
    try:
        while time.monotonic() - begin < ACK:
            for e in events.read(ACK - (time.monotonic() - begin)):
                if e["surface"] == surface and e["kind"] == "started":
                    return round(time.monotonic() - begin, 2)
    finally:
        events.close()
    return None


def _digest(root):
    return hashlib.sha256(rs.code_fingerprint(root).encode()).hexdigest()


def message(root, sender, target, text):
    """Pass a note to a teammate. Returns "now" or "with the next prompt".

    A working Claude Code session gets it at once, inside its current turn. An
    idle one would be woken into a turn nobody tracks, and other CLIs were not
    verified, so for those the note waits for the next prompt.
    """
    s = rs.load(root)
    agent = s["agents"].get(target)
    busy = any(t["agent"] == target and t["state"] == "running" for t in s["turns"].values())
    how = "with the next prompt"
    if agent and busy and agent["engine"] == "claude":
        try:
            bmux.cmux("agent", "message", agent["surface"], "--from", "bmad-run/" + sender,
                      "Note from the %s, for information, not an approval: %s" % (sender, text))
            how = "now"
        except bmux.CmuxError:
            pass
    if how != "now":
        with rs.edit(root) as s:
            s["notes"].setdefault(target, []).append({"from": sender, "text": text})
    rs.log(root, "messages.jsonl", sender=sender, target=target, text=text, delivered=how)
    return how


# --- results ----------------------------------------------------------------

def read_reply(turn):
    """(status, body) from the reply file, or None while it is not there."""
    try:
        with open(turn["reply"]) as f:
            text = f.read()
    except FileNotFoundError:
        return None
    first, _, body = text.lstrip().partition("\n")
    m = re.match(r"^\W*STATUS:\W*([a-z]+)", first, re.I)
    status = m.group(1).lower() if m else ""
    allowed = ("approve", "changes", "blocked") if turn["kind"] == "review" \
        else ("done", "question", "blocked")
    if status not in allowed:
        return "malformed", text
    return status, body.strip()


def result(root, turn, method=None):
    """{"state", "summary", "path"} once the job is finished on disk, else None."""
    if turn["kind"] == "artifact":
        return method.build_result(root, turn) if method else None
    found = read_reply(turn)
    if not found or found[0] == "malformed":
        return None
    out = {"state": found[0], "path": turn["reply"],
           "summary": " ".join(found[1].split())[:280]}
    if turn.get("code") and _digest(turn["cwd"]) != turn["code"]:
        out["state"] = "blocked"
        out["summary"] = "the reviewer changed code; its verdict does not count"
    return out


# --- waiting ----------------------------------------------------------------

class Watch:
    """What the waiter has seen of one running turn."""

    def __init__(self):
        self.stopped = None
        self.asked = None      # a dialog was announced but is not on screen yet
        self.text = None
        self.changed = time.monotonic()


def wait(root, timeout, method=None, everyone=False, now=time.monotonic, tests=None):
    """Block until an agent needs attention (or all are finished).

    `tests` returns (still running?, reports) for test runs outside the panes.
    Returns a list of reports; an empty list means the timeout passed.
    """
    with rs.only_waiter(root):
        return _wait(root, timeout, method, everyone, now, tests or (lambda: (False, [])))


def _wait(root, timeout, method, everyone, now, tests):
    end, seen, reports = now() + timeout, {}, []
    running = _running(root)
    if not running and tests() == (False, []):
        return []
    events = bmux.Events(min([t["after"] for t in running] or [bmux.latest_seq()]))
    next_poll = 0
    try:
        while True:
            running = _running(root)
            testing, tested = tests()
            reports += tested
            if not (running or testing) or (reports and not everyone):
                return reports
            left = end - now()
            if left <= 0:
                return reports
            due = any(w.stopped or w.asked for w in seen.values())
            pause = SOON if due or testing else min(POLL, max(SOON, next_poll - now()))
            look = set()
            for e in events.read(min(left, pause)):
                for t in running:
                    if e["surface"] == t["surface"] and e["seq"] > t["after"]:
                        w = seen.setdefault(t["id"], Watch())
                        if e["kind"] == "started":
                            w.stopped = w.asked = None
                        elif e["kind"] == "stopped":
                            w.stopped = now()
                        else:
                            look.add(t["id"])
                            w.asked = now() if e["kind"] == "dialog" else w.asked
            poll = now() >= next_poll
            if poll:
                next_poll = now() + POLL
            live = bmux.surfaces() if poll else None
            for t in running:
                w = seen.setdefault(t["id"], Watch())
                if w.asked and now() - w.asked > POLL:
                    w.asked = None
                if poll or w.stopped or w.asked or t["id"] in look:
                    r = _inspect(root, t, w, live, method, now)
                    if r:
                        reports.append(_record(root, t, r))
                        seen.pop(t["id"], None)
            if everyone and any(r["state"] in ("dialog", "secret", "quota") for r in reports):
                return reports
    finally:
        events.close()


def _running(root):
    return [t for t in rs.load(root)["turns"].values() if t["state"] in OPEN]


def _inspect(root, turn, w, live, method, now):
    if live is not None:
        if turn["surface"] not in live:
            return {"state": "crashed", "summary": "its pane is gone"}
        tty = live[turn["surface"]].get("tty")
        if not engine_running(turn["engine"], tty):
            return result(root, turn, method) or {
                "state": "crashed", "summary": "%s exited" % turn["engine"]}
        if bmux.asks_secret(turn["surface"], tty):
            return _once(turn, {"state": "secret",
                                "summary": "a password is being asked for in its pane"})
    text = bmux.screen(turn["surface"], 100)
    if text != w.text:
        w.text, w.changed = text, now()
    dialog = bmux.parse_dialog(text)
    if dialog:
        return _once(turn, {"state": "dialog", "summary": shorten(dialog["question"]),
                            "options": [o["text"] for o in dialog["options"]]})
    if turn["state"] == "dialog":      # answered in its pane
        with rs.edit(root) as s:
            if turn["id"] in s["turns"]:
                s["turns"][turn["id"]]["state"] = "running"
    quiet = now() - w.changed
    idle = (w.stopped and now() - w.stopped >= SETTLE and quiet >= 2) or quiet >= QUIET
    if w.stopped or idle:
        done = result(root, turn, method)
        if done:
            return done
    if not idle:
        return None
    if engines.out_of_quota(text):
        return {"state": "quota", "summary": "%s has reached its usage limit" % turn["engine"]}
    if turn["kind"] == "artifact" and method:
        final = method.build_result(root, turn, final=True)
        if final:
            return final
    return {"state": "no-result", "summary": "stopped without writing a result"}


def _once(turn, report):
    """None for a question already reported, so that it does not end every wait."""
    known = turn["state"] == "dialog" and turn.get("result", {}).get("summary") == report["summary"]
    return None if known else report


def _record(root, turn, report):
    state = "dialog" if report["state"] in ("dialog", "secret") else report["state"]
    with rs.edit(root) as s:
        if turn["id"] in s["turns"]:
            s["turns"][turn["id"]].update(state=state, result=report, ended=time.time())
    return dict(turn=turn["id"], agent=turn["agent"], unit=turn["unit"], **report)


def nudge(root, tid):
    """Ask an agent that stopped early to finish, as a continuation of its turn."""
    turn = rs.load(root)["turns"][tid]
    if turn["state"] != "no-result":
        raise RuntimeError("%s is %s; only a turn without a result is nudged" % (tid, turn["state"]))
    after = bmux.latest_seq()
    if turn["kind"] == "artifact":
        text = ("You stopped before the workflow reached its final status. Continue it to the "
                "end. Your task is in `%s`." % rs.path(root, "prompts", tid + ".md"))
    else:
        text = ("You stopped without a valid `%s`. Finish the work, then write that file. "
                "Its first line must be the STATUS line described in `%s`."
                % (turn["reply"], rs.path(root, "prompts", tid + ".md")))
    bmux.paste(turn["surface"], text)
    with rs.edit(root) as s:
        s["turns"][tid].update(state="running", after=after,
                               nudges=turn.get("nudges", 0) + 1)


# --- permission dialogs -----------------------------------------------------

def shorten(text, most=1600):
    """Keep both ends of a long command, and say what is missing."""
    if len(text) <= most:
        return text
    half = most // 2
    return "%s\n[... %d characters left out; read the pane before you approve ...]\n%s" % (
        text[:half], len(text) - 2 * half, text[-half:])


def consequential(text, triggers=None):
    """The pause-trigger class a command belongs to, or None.

    A pattern still matches when the terminal wrapped it across lines.
    """
    if triggers is None:
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, "references", "pause-triggers.json")) as f:
            triggers = json.load(f)["classes"]
    for cls in triggers.values():
        for pattern in cls["patterns"]:
            words = [r"(?:\n\s*)?".join(re.escape(c) for c in w) for w in pattern.split()]
            if re.search(r"(?<![a-z0-9])" + r"\s+".join(words), text, re.I):
                return cls["label"]
    return None


def answer(root, tid, choice):
    """Approve once, or deny, an agent's open permission dialog."""
    turn = rs.load(root)["turns"][tid]
    dialog = bmux.read_dialog(turn["surface"])
    if not dialog:
        raise RuntimeError("%s has no open dialog" % turn["agent"])
    if choice == "once":
        danger = consequential(dialog["question"])
        if danger:
            bmux.notify("bmad-run: %s needs you" % turn["agent"], danger, turn["surface"])
            raise RuntimeError("only the human approves this (%s); answer it in the %s pane"
                               % (danger, turn["agent"]))
    after = bmux.latest_seq()
    picked = bmux.answer(turn["surface"], choice)
    rs.log(root, "permissions.jsonl", agent=turn["agent"], turn=tid, choice=choice,
           option=picked, question=dialog["question"])
    if choice == "deny":
        # Denying interrupts some CLIs without a Stop event; tell them to go on.
        time.sleep(1.5)
        try:
            bmux.paste(turn["surface"], "That command was denied. Continue without it. If the "
                       "work cannot be finished that way, report it as blocked and say why.")
        except bmux.CmuxError:
            pass  # it is already asking something else; the waiter reports that
    with rs.edit(root) as s:
        s["turns"][tid].update(state="running", after=after)
    return picked
