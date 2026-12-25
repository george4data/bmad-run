#!/usr/bin/env python3
"""bmad-run: drive BMAD agents in visible cmux panes.

  check                      is everything installed, signed in and compatible?
  init [auto|supervised] [--max] [--layout horizontal|vertical]
  start                      start all work that needs no decision; print the rest
  next                       only show the steps, start nothing
  dispatch ROLE [--review] [--fresh] [--readonly] [--unit U]   prompt on stdin
  wait [--timeout S]         one waiter for every agent. Hands stories from builder
                             to reviewer itself; returns when you must decide
  wait --all | --once        only report: when all are finished, or at the first
  nudge TURN                 ask an agent that stopped early to finish
  answer TURN once|deny      answer a routine permission dialog
  approve GATE | reject GATE record a gate decision (reject reads notes on stdin)
  approve schedule --lanes N  and build up to N stories at the same time
  reply TURN                 answer an agent's question (answer on stdin)
  redo NAME | skip NAME      restart or leave out a phase or story
  schedule                   check and redraw the delivery schedule
  message FROM TO TEXT       a note for a teammate, at once when it can be
  status                     who is doing what
  close ROLE | close --all   end sessions this run opened
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bmux  # noqa: E402
import engines  # noqa: E402
import runstate as rs  # noqa: E402
import turns  # noqa: E402

WAIT_TIMEOUT = 5400


def load_method():
    try:
        import method
    except ModuleNotFoundError as e:
        if e.name != "method":
            raise
        raise RuntimeError("this checkout has no BMAD adapter; use the v6 or v7 branch")
    return method


def show(data):
    print(json.dumps(data, ensure_ascii=False))


# --- setup ------------------------------------------------------------------

AUTHORS = ("claude", "codex", "grok", "agy")
REVIEWERS = ("codex", "grok", "agy", "claude")


def default_team(roles, profile, ready):
    """roles: name -> (tier, effort). The reviewer starts with another vendor."""
    if not ready:
        raise RuntimeError("no signed-in agent CLI found (claude, codex, grok, agy)")
    out = {}
    for name, (tier, effort) in roles.items():
        if profile == "max":
            tier, effort = "strong", "xhigh"
        order = [e for e in (REVIEWERS if name == "reviewer" else AUTHORS) if e in ready]
        setups = [{"engine": e, "model": tier, "effort": effort} for e in order]
        out[name] = dict(setups[0], fallback=setups[1:])
    return {"version": 2, "profile": profile, "max_review_cycles": 2, "roles": out}


def init(root, mode, profile, layout):
    method = load_method()
    team_file = rs.path(root, "team.json")
    if os.path.exists(team_file):
        print("kept   .bmad/team.json")
    else:
        ready = [e for e in engines.ENGINES if engines.status(e) == "ready"]
        team = default_team(method.ROLES, profile, ready)
        rs.write(team_file, json.dumps(team, indent=2) + "\n")
        print("wrote  .bmad/team.json")
    with rs.edit(root) as s:
        s["mode"] = mode or s["mode"]
        s["layout"] = layout or s["layout"]
        print("mode   %s, layout %s" % (s["mode"], s["layout"]))
    # The permission guard reads this file.
    rs.write(rs.path(root, "autonomy"), (mode or rs.load(root)["mode"]) + "\n")
    hooks = turns.subprocess.run(
        ["bash", os.path.join(os.path.dirname(os.path.abspath(__file__)), "setup_project_hooks.sh"),
         root], stdout=turns.subprocess.PIPE, stderr=turns.subprocess.STDOUT, text=True)
    print("rules  %s" % ("permission rules are in place" if hooks.returncode == 0
                         else "FAILED: " + hooks.stdout.strip()[-300:]))
    added = rs.exclude_run_files(root)
    if added:
        print("hid    %s from git status" % ", ".join(added))
    for line in method.setup(root):
        print(line)


def check(root):
    """Print one line per check. Returns the number of failures."""
    failures = 0

    def line(level, text):
        nonlocal failures
        failures += level == "FAIL"
        print("%-4s %s" % (level, text))

    try:
        bmux.workspace()
        bmux.latest_seq()
        line("ok", "cmux is reachable")
    except (bmux.CmuxError, ValueError, KeyError) as e:
        line("FAIL", "cmux: %s" % e)
    line(*(("ok", "uv is installed") if engines.shutil.which("uv")
           else ("FAIL", "uv is missing; BMAD's scripts need it (https://docs.astral.sh/uv/)")))
    if not rs.git(root, "rev-parse", "--git-dir"):
        line("FAIL", "%s is not a git repository" % root)
    try:
        method = load_method()
        for level, text in method.check(root):
            line(level, text)
    except RuntimeError as e:
        method = None
        line("FAIL", str(e))
    states = {e: engines.status(e) for e in engines.ENGINES}
    for e, st in states.items():
        if st != "missing":
            line("ok" if st == "ready" else "warn", "%s is %s" % (e, st))
    if "ready" not in states.values():
        line("FAIL", "no agent CLI is signed in")
    try:
        team = rs.team(root)
    except RuntimeError:
        line("warn", "no .bmad/team.json yet; `init` writes it")
        return failures
    chosen = {}
    for name in team["roles"]:
        try:
            setup = turns.choose(team, name)
        except RuntimeError as e:
            line("FAIL", str(e))
            continue
        chosen[name] = setup["engine"]
        if setup["engine"] != team["roles"][name]["engine"]:
            line("warn", "%s falls back to %s" % (name, setup["engine"]))
        try:
            engines.check_flags(setup["engine"], setup.get("flags"))
        except ValueError as e:
            line("FAIL", "%s: %s" % (name, e))
        problem = engines.resolve(setup["engine"], setup.get("model"), setup.get("effort"))[2]
        if problem:
            line("warn", "%s: %s" % (name, problem))
        for skill in (method.SKILLS.get(name, ()) if method else ()):
            if not engines.has_skill(setup["engine"], skill, root):
                line("FAIL", "%s (%s) cannot find skill %s; run BMAD's "
                     "installer again and select this CLI" % (name, setup["engine"], skill))
    if int(team.get("parallel", 1)) > 1 and not (team.get("pods") and team.get("test")):
        line("warn", "`parallel` needs an approved schedule and a `test` command; "
             "until then stories are built one at a time")
    if "reviewer" in chosen and "dev" in chosen and \
            engines.VENDOR[chosen["reviewer"]] == engines.VENDOR[chosen["dev"]]:
        line("warn", "builder and reviewer are the same vendor")
    return failures


def status(root):
    s = rs.load(root)
    live = bmux.surfaces()
    print("mode %s" % s["mode"])
    for name, a in s["agents"].items():
        t = [t for t in s["turns"].values() if t["agent"] == name]
        last = "%s %s" % (t[-1]["id"], t[-1]["state"]) if t else "no turns"
        pane = live.get(a["surface"], {}).get("ref", "pane closed")
        print("%-14s %-7s %-20s %s" % (name, a["engine"], pane, last))
    for unit, u in s["units"].items():
        if u.get("stage") != "done":
            print("%-14s %s%s" % (unit, u.get("stage"), " (pod %s)" % u["pod"] if u.get("pod") else ""))


# --- entry ------------------------------------------------------------------

def parser():
    p = argparse.ArgumentParser(prog="bmad_run.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project", help="project root (default: found from here)")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("check", "next", "start", "status", "schedule"):
        sub.add_parser(name)
    c = sub.add_parser("init")
    c.add_argument("mode", nargs="?", choices=("auto", "supervised"))
    c.add_argument("--max", action="store_true")
    c.add_argument("--layout", choices=("horizontal", "vertical"))
    c = sub.add_parser("dispatch")
    c.add_argument("role")
    c.add_argument("--unit")
    for flag in ("--review", "--fresh", "--readonly"):
        c.add_argument(flag, action="store_true")
    c = sub.add_parser("wait")
    c.add_argument("--all", action="store_true")
    c.add_argument("--once", action="store_true")
    c.add_argument("--timeout", type=float, default=WAIT_TIMEOUT)
    c = sub.add_parser("nudge")
    c.add_argument("turn")
    c = sub.add_parser("answer")
    c.add_argument("turn")
    c.add_argument("choice", choices=("once", "deny"))
    for name in ("approve", "reject", "reply", "redo", "skip"):
        c = sub.add_parser(name)
        c.add_argument("name", metavar={"reply": "TURN"}.get(name, "NAME"))
        if name == "approve":
            c.add_argument("--lanes", type=int, choices=(1, 2, 3))
    c = sub.add_parser("message")
    c.add_argument("sender")
    c.add_argument("target")
    c.add_argument("text")
    c = sub.add_parser("close")
    c.add_argument("role", nargs="?")
    c.add_argument("--all", action="store_true")
    return p


def run(a):
    root = os.path.abspath(a.project) if a.project else rs.find_root()
    if a.cmd == "check":
        return 1 if check(root) else 0
    if a.cmd == "init":
        init(root, a.mode, "max" if a.max else "balanced", a.layout)
    elif a.cmd == "status":
        status(root)
    elif a.cmd == "schedule":
        import schedule
        show(schedule.draw(root, load_method()))
    elif a.cmd in ("next", "start", "approve", "reject", "reply", "redo", "skip"):
        import stories
        method = load_method()
        notes = "" if sys.stdin.isatty() or a.cmd not in ("reject", "reply", "redo") \
            else sys.stdin.read().strip()
        show({"next": lambda: stories.next_step(root, method),
              "start": lambda: stories.start(root, method),
              "approve": lambda: stories.decide(root, method, a.name, True, lanes=a.lanes),
              "reject": lambda: stories.decide(root, method, a.name, False, notes),
              "reply": lambda: stories.reply(root, a.name, notes),
              "redo": lambda: stories.redo(root, a.name, notes),
              "skip": lambda: stories.skip(root, a.name, method)}[a.cmd]())
    elif a.cmd == "dispatch":
        prompt = sys.stdin.read()
        if not prompt.strip():
            raise RuntimeError("the prompt goes on stdin")
        t = turns.dispatch(root, a.role, prompt, "review" if a.review else "reply",
                           a.unit, a.fresh, a.readonly or a.review)
        show({"turn": t["id"], "agent": t["agent"], "engine": t["engine"]})
    elif a.cmd == "wait":
        try:
            method = load_method()
        except RuntimeError:
            method = None
        import stories
        if not stories.working(root):
            show({"state": "idle", "summary": "no agent is working"})
            return 3
        if method and not (a.all or a.once):
            reports, started, attention = stories.follow(root, method, a.timeout)
            if started or attention:
                show({"started": started, "attention": attention})
        else:
            reports, attention = turns.wait(root, a.timeout, method, a.all), []
        for r in reports:
            show(r)
        return 0 if reports or attention else 2
    elif a.cmd == "nudge":
        turns.nudge(root, a.turn)
        show({"turn": a.turn, "state": "running"})
    elif a.cmd == "answer":
        show({"turn": a.turn, "chose": turns.answer(root, a.turn, a.choice)})
    elif a.cmd == "message":
        show({"delivered": turns.message(root, a.sender, a.target, a.text)})
    elif a.cmd == "close":
        names = list(rs.load(root)["agents"]) if a.all else [a.role]
        if names == [None]:
            raise RuntimeError("name a role, or use --all")
        for n in names:
            turns.close_agent(root, n)
        if a.all:
            import stories
            for tree in stories.clear_trees(root):
                print("kept   %s, it holds unfinished work" % tree)
    return 0


def main():
    try:
        return run(parser().parse_args())
    except (RuntimeError, ValueError, KeyError) as e:
        print("error: %s" % (e if not isinstance(e, KeyError) else "unknown %s" % e),
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
