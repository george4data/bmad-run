"""The planning and build-review pipeline, with real git and scripted agents."""
import os
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "bmad-run", "scripts"))
sys.dont_write_bytecode = True
import common  # noqa: E402
import engines  # noqa: E402
import runstate as rs  # noqa: E402
import stories  # noqa: E402
import turns  # noqa: E402


class FakeMethod:
    """A tiny BMAD: a PRD phase, then the stories in `todo`."""

    def __init__(self, todo, planning=False):
        self.todo, self.planning, self.done, self.resets = todo, planning, [], []
        self.INDEPENDENT = False
        self.listed = []       # stories BMAD lists; three or more bring up the schedule

    def phases(self, root, s):
        return (common.idea_phases("analyst") + [
            {"id": "prd", "title": "PRD", "roles": ["pm"], "artifact": "out/prd.md", "gate": True}
        ]) if self.planning else []

    def find(self, root, patterns):
        return common.newest(root, patterns)

    def output_folder(self, root):
        return "out"

    def units(self, root, s):
        return [dict({"title": "t"}, **u) for u in self.todo if u["id"] not in self.done]

    def stories(self, root):
        return [dict({"title": "t", "after": []}, **x, done=x["id"] in self.done) for x in self.listed]

    def phase_prompt(self, root, s, ph, role, engine):
        return "phase " + ph["id"]

    def build_prompt(self, root, uid, u, engine, job):
        return "%s %s\n%s" % (job, uid, common.revision_note(u))

    def review_prompt(self, root, uid, u, engine, again):
        return common.review_prompt(uid, u, again, "lenses")

    def fix_prompt(self, root, uid, u):
        return common.fix_prompt(uid, u)

    def reset(self, root, uid, u):
        self.resets.append(uid)

    def mark_started(self, root, uid):
        rs.write(os.path.join(root, "out", "status"), "%s started\n" % uid)

    def mark_done(self, root, uid, u):
        self.done.append(uid)

    def closing(self, root, s):
        return []


class Scripted:
    """A project with real git, and agents that do what the test says."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "p")
        os.makedirs(self.root)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.write("app.py", "one\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")
        rs.exclude_run_files(self.root)
        self.team({})
        self.sent, self.closed = [], []
        for engine in engines.ENGINES:
            engines._cache["status", engine] = "ready" if engine != "grok" else "logged-out"
        self.patch(turns, "dispatch", self.dispatch)
        self.patch(turns, "close_agent", self.close_agent)
        self.opened = []
        self.patch(turns, "open_agent", self.open_agent)
        self.patch(turns, "nudge", lambda root, tid: self.sent.append({"nudge": tid}))
        self.addCleanup(engines._cache.clear)

    def patch(self, target, name, value):
        old = getattr(target, name)
        setattr(target, name, value)
        self.addCleanup(setattr, target, name, old)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-C", cwd or self.root, *args], check=True, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip()

    def write(self, name, text, cwd=None):
        path = os.path.join(cwd or self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def team(self, extra, dev=("claude", "codex", "agy")):
        def role(*order):
            made = [{"engine": e, "model": "strong", "effort": "high"} for e in order]
            return dict(made[0], fallback=made[1:])
        roles = {r: role("claude", "codex", "agy") for r in ("analyst", "pm", "architect")}
        roles.update(dev=role(*dev), reviewer=role("codex", "agy", "claude"))
        rs.write(rs.path(self.root, "team.json"),
                 rs.json.dumps(dict({"max_review_cycles": 2, "roles": roles}, **extra)))

    def dispatch(self, root, name, prompt, kind="reply", unit=None, fresh=False, readonly=False,
                 setup=None, cwd=None, check=None):
        with rs.edit(root) as s:
            engine = (setup or s["agents"].get(name) or
                      turns.choose(rs.team(root), name))["engine"]
            tid = "t%03d" % s["next_turn"]
            s["next_turn"] += 1
            t = {"id": tid, "agent": name, "engine": engine, "kind": kind, "unit": unit,
                 "reply": rs.path(root, "replies", tid + ".md"), "check": check,
                 "state": "running", "cwd": cwd or root}
            s["turns"][tid] = t
            s["agents"][name] = {"surface": tid, "engine": engine, "fresh": False}
        self.sent.append(dict(t, prompt=prompt, setup=setup, fresh=fresh, readonly=readonly))
        return t

    def open_agent(self, root, name, setup=None, cwd=None):
        self.opened.append((name, setup["engine"]))
        with rs.edit(root) as s:
            s["agents"][name] = dict(setup, surface=name, fresh=True)

    def scripted(self, *states):
        """Replace the waiter: each call finishes the running turn with the next state."""
        states = list(states)

        def wait(root, timeout, method=None, tests=None):
            self.finish(states.pop(0))
            t = self.sent[-1]
            return [{"turn": t["id"], "state": rs.load(root)["turns"][t["id"]]["state"]}]
        self.patch(turns, "wait", wait)

    def close_agent(self, root, name):
        self.closed.append(name)
        with rs.edit(root) as s:
            s["agents"].pop(name, None)

    def finish(self, state="done", turn=None, summary="ok"):
        tid = turn or self.sent[-1]["id"]
        with rs.edit(self.root) as s:
            t = s["turns"][tid]
            t.update(state=state, result={"state": state, "summary": summary, "path": t["reply"]})

    def start(self, m):
        return stories.start(self.root, m)

    def commit(self, text, cwd=None):
        self.write("app.py", text, cwd)
        self.git("commit", "-qam", "work", cwd=cwd)

    # --- stories ---



class Pipeline(Scripted, unittest.TestCase):
    def test_story_goes_from_build_to_done(self):
        m = FakeMethod([{"id": "1-1"}, {"id": "1-2"}])
        self.start(m)
        self.assertNotEqual(self.git("symbolic-ref", "--short", "HEAD"), "main")
        self.assertEqual(rs.dirty(self.root), [])
        self.commit("two\n")
        self.finish()
        self.start(m)
        review = self.sent[-1]
        self.assertEqual((review["kind"], review["engine"], review["readonly"]),
                         ("review", "codex", True))
        self.finish("approve")
        out = self.start(m)
        self.assertEqual(m.done, ["1-1"])
        self.assertIn("1-1: done", out["started"])
        self.assertEqual((self.sent[-1]["unit"], self.sent[-1]["fresh"]), ("1-2", True))
        self.assertEqual(out["then"], "wait")

    def test_handoffs_do_not_need_the_coordinator(self):
        m = FakeMethod([{"id": "1-1"}, {"id": "1-2", "done_checkpoint": True}])
        self.scripted("done", "changes", "done", "approve", "done", "approve")
        self.start(m)
        reports, started, attention = stories.follow(self.root, m, 60)
        self.assertEqual(reports, [])
        self.assertEqual([t["agent"] for t in self.sent],
                         ["dev", "reviewer", "dev", "reviewer", "dev", "reviewer"])
        self.assertEqual(m.done, ["1-1"])
        self.assertEqual([a["gate"] for a in attention], ["done:1-2"])
        self.assertIn("1-1: done", started)

    def test_coordinator_is_woken_for_a_dialog_or_its_own_question(self):
        m = FakeMethod([{"id": "1-1"}])
        self.scripted("dialog")
        self.start(m)
        self.assertEqual(stories.follow(self.root, m, 60)[0][0]["state"], "dialog")
        turns.dispatch(self.root, "pm", "what about pricing?")
        self.scripted("done")
        self.assertEqual(len(stories.follow(self.root, m, 60)[0]), 1)

    def test_reviewer_opens_while_the_builder_works(self):
        m = FakeMethod([{"id": "1-1"}])
        self.start(m)
        self.assertEqual(self.opened, [("reviewer", "codex")])
        self.finish()
        self.start(m)
        self.assertEqual(len(self.opened), 1)
        self.assertIsNone(self.sent[-1]["setup"])

    def test_changes_go_to_the_same_builder_and_reviewer(self):
        m = FakeMethod([{"id": "1-1"}])
        self.start(m)
        self.commit("two\n")
        self.finish()
        self.start(m)
        self.finish("changes")
        self.start(m)
        self.assertEqual((self.sent[-1]["agent"], self.sent[-1]["fresh"]), ("dev", False))
        self.finish()
        self.start(m)
        self.assertEqual((self.sent[-1]["agent"], self.sent[-1]["fresh"]), ("reviewer", False))
        self.assertIn("revised after your review", self.sent[-1]["prompt"])

    def test_review_rounds_are_limited(self):
        m = FakeMethod([{"id": "1-1"}])
        self.start(m)
        for _ in range(3):
            self.finish()
            self.start(m)
            self.finish("changes")
            out = self.start(m)
        self.assertIn("after 2 rounds", out["attention"][0]["why"])
        stories.decide(self.root, m, "done:1-1", True)
        self.start(m)
        self.assertEqual(m.done, ["1-1"])

    def test_blocked_story_escalates_and_keeps_the_attempt(self):
        m = FakeMethod([{"id": "1-1"}])
        self.start(m)
        base = self.git("rev-parse", "HEAD")
        self.commit("half\n")
        self.write("new.txt", "untracked")
        self.finish("blocked", summary="tests fail")
        self.start(m)
        self.assertEqual(self.sent[-1]["setup"]["engine"], "codex")
        self.assertIn("tests fail", self.sent[-1]["prompt"])
        self.assertEqual(self.git("rev-parse", "HEAD"), base)
        side = "bmad-run/attempt-1-1-1"
        self.assertEqual(self.git("show", side + ":app.py"), "half")
        self.assertEqual(self.git("show", side + ":new.txt"), "untracked")
        self.assertEqual(m.resets, ["1-1"])

    def test_never_an_unchanged_retry(self):
        self.team({}, dev=("claude",))
        m = FakeMethod([{"id": "1-1"}])
        self.start(m)
        self.finish("blocked")
        self.start(m)
        self.assertEqual(self.sent[-1]["setup"]["effort"], "max")
        self.finish("blocked")
        out = self.start(m)
        self.assertEqual(out["attention"][0]["do"], "decide")
        self.assertEqual(len(self.sent), 2)

    def test_stuck_story_holds_back_the_ones_after_it(self):
        for independent, sent in ((False, 3), (True, 4)):
            with self.subTest(independent=independent):
                m = FakeMethod([{"id": "1-1"}, {"id": "1-2"}])
                m.INDEPENDENT = independent
                self.sent.clear()
                with rs.edit(self.root) as s:
                    s["units"].clear()
                self.start(m)
                for _ in range(3):
                    self.finish("blocked")
                    self.start(m)
                self.assertEqual(len(self.sent), sent)

    def test_quota_moves_to_another_engine(self):
        m = FakeMethod([{"id": "1-1"}])
        self.start(m)
        self.finish("quota")
        self.start(m)
        self.assertEqual(self.sent[-1]["engine"], "codex")
        self.assertIn("claude", rs.load(self.root)["spent"])

    def test_failed_reviewer_is_replaced(self):
        m = FakeMethod([{"id": "1-1"}])
        self.start(m)
        self.finish()
        self.start(m)
        self.finish("blocked")
        self.start(m)
        self.assertEqual((self.sent[-1]["kind"], self.sent[-1]["engine"]), ("review", "agy"))

    def test_checkpoints_become_gates(self):
        m = FakeMethod([{"id": "1-1", "spec_checkpoint": True, "done_checkpoint": True}])
        self.start(m)
        self.assertEqual(self.sent[-1]["check"], "plan")
        self.finish()
        self.assertEqual(self.start(m)["attention"][0]["gate"], "spec:1-1")
        stories.decide(self.root, m, "spec:1-1", True)
        self.start(m)
        self.assertEqual(self.sent[-1]["check"], "build")
        self.finish()
        self.start(m)
        self.finish("approve")
        self.assertEqual(self.start(m)["attention"][0]["gate"], "done:1-1")
        self.assertEqual(m.done, [])
        stories.decide(self.root, m, "done:1-1", True)
        self.start(m)
        self.assertEqual(m.done, ["1-1"])

    def test_question_is_answered_in_the_same_session(self):
        m = FakeMethod([{"id": "1-1"}])
        self.start(m)
        self.finish("question")
        step = self.start(m)["attention"][0]
        self.assertEqual(step["do"], "answer-question")
        stories.reply(self.root, step["turn"], "Use UTC")
        self.assertEqual((self.sent[-1]["prompt"], self.sent[-1]["kind"]), ("Use UTC", "artifact"))
        self.finish()
        self.start(m)
        self.assertEqual(self.sent[-1]["kind"], "review")

    def test_human_edits_are_never_touched(self):
        self.write("app.py", "mine\n")
        out = self.start(FakeMethod([{"id": "1-1"}]))
        self.assertIn("app.py", out["attention"][0]["why"])
        self.assertEqual(self.sent, [])
        with open(os.path.join(self.root, "app.py")) as f:
            self.assertEqual(f.read(), "mine\n")

    def test_early_stop_is_nudged_once(self):
        m = FakeMethod([{"id": "1-1"}])
        self.start(m)
        self.finish("no-result")
        self.start(m)
        self.assertEqual(self.sent[-1], {"nudge": "t001"})

    # --- planning ---

    def test_planning_from_idea_to_approved_prd(self):
        m = FakeMethod([], planning=True)
        self.assertEqual(self.start(m)["attention"][0]["write_to"], common.IDEA)
        self.write(common.IDEA, "an idea")
        self.start(m)
        self.assertEqual(len(self.sent), 3)
        self.assertEqual({t["engine"] for t in self.sent}, {"claude", "codex", "agy"})
        self.assertEqual(self.start(m)["started"], [])
        for t in list(self.sent):
            self.finish(turn=t["id"])
        self.start(m)
        self.write(".bmad/direction.md", "go")
        self.finish()
        gate = self.start(m)["attention"][0]
        self.assertEqual((gate["gate"], gate["decided_by"]), ("direction", "human"))
        stories.decide(self.root, m, "direction", True)
        self.start(m)
        self.assertEqual(self.sent[-1]["prompt"], "phase prd")
        self.assertEqual(sorted(self.closed), ["analyst:view", "architect:view", "pm:view"])
        self.write("out/prd.md", "prd")
        self.finish()
        self.assertEqual(self.start(m)["attention"][0]["gate"], "prd")
        stories.decide(self.root, m, "prd", False, "add pricing")
        self.assertEqual(self.sent[-1]["prompt"], "add pricing")
        self.finish()
        self.start(m)
        stories.decide(self.root, m, "prd", True)
        self.assertEqual(self.start(m)["attention"], [{"do": "finished"}])

    def test_existing_document_still_needs_approval(self):
        m = FakeMethod([], planning=True)
        self.write("out/prd.md", "old")
        for name in ("views", "direction"):
            stories.skip(self.root, name)
        gate = self.start(m)["attention"][0]
        self.assertEqual(gate["gate"], "prd")
        self.assertIn("already existed", gate["why"])

    def test_missing_document_is_not_a_finished_phase(self):
        m = FakeMethod([], planning=True)
        for name in ("views", "direction"):
            stories.skip(self.root, name)
        self.start(m)
        self.finish()
        self.assertEqual(self.start(m)["attention"][0]["do"], "decide")
        stories.redo(self.root, "prd", "write it")
        self.start(m)
        self.assertEqual(len(self.sent), 2)

    def test_auto_mode_names_who_decides(self):
        m = FakeMethod([], planning=True)
        self.write("out/prd.md", "old")
        for name in ("views", "direction"):
            stories.skip(self.root, name)
        with rs.edit(self.root) as s:
            s["mode"] = "auto"
        self.assertEqual(self.start(m)["attention"][0]["decided_by"], "you")


def row(pod, touches, needs=(), size="M", priority=2):
    return {"pod": pod, "touches": [touches], "needs": list(needs), "size": size, "priority": priority}


class Pods(Scripted, unittest.TestCase):
    """The schedule, from the pm's priorities to stories built by their own pods."""

    PLAN = {"pods": {"api": {"owns": ["api/**"]}, "ui": {"owns": ["web/**"]}},
            "stories": {"a": row("api", "api/a/**"), "b": row("ui", "web/b/**", ["a"]),
                        "c": row("api", "api/c/**"), "d": row("ui", "web/d/**", priority=1)},
            "test": "sh check.sh"}

    def project(self, independent=False):
        ids = [{"id": i} for i in "abcd"]
        m = FakeMethod(ids)
        m.listed, m.INDEPENDENT = ids, independent
        return m

    def plan(self, plan=None):
        self.write("out/schedule.json", rs.json.dumps(plan or self.PLAN))

    def approved(self, m, plan=None):
        self.plan(plan)
        self.assertEqual(self.start(m)["attention"][0]["gate"], "schedule")
        stories.decide(self.root, m, "schedule", True)
        return self.start(m)

    def setUp(self):
        super().setUp()
        self.write("check.sh", "exit 0\n")
        self.write("_bmad/x", "x")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "bmad")

    def one(self, m):
        """Build and approve the story that is running."""
        self.finish("done")
        self.start(m)
        self.finish("approve")
        return self.settle(m)

    def settle(self, m):
        """Start, and go on until no test run is left."""
        out = self.start(m)
        for _ in range(200):
            running, ended = stories.tests(self.root)
            if not running and not ended:
                return out
            time.sleep(0.03)
            out = self.start(m)
        self.fail("the test run did not end")

    def last(self, unit, kind=None):
        return [t for t in self.sent if t["unit"] == unit and kind in (None, t["kind"])][-1]

    def build(self, m, unit, name, text, after=lambda: None):
        """One lane: commit a file, get it approved, and combine it."""
        t = self.last(unit)
        self.write(name, text, t["cwd"])
        self.git("add", "-A", cwd=t["cwd"])
        self.git("commit", "-q", "-m", name, cwd=t["cwd"])
        self.finish("done", turn=t["id"])
        self.start(m)
        after()
        self.finish("approve", turn=self.last(unit)["id"])
        return self.settle(m)

    def lanes(self, plan=None):
        self.team({"parallel": 2})
        m = self.project()
        self.approved(m, plan)
        return m

    def stage(self, unit):
        return rs.load(self.root)["units"][unit]["stage"]

    def test_planned_checked_and_approved(self):
        m = self.project()
        self.start(m)
        self.assertEqual((self.sent[-1]["agent"], "Rank" in self.sent[-1]["prompt"]), ("pm", True))
        self.finish()
        self.start(m)
        self.assertEqual(self.sent[-1]["agent"], "architect")
        self.assertIn(self.sent[0]["reply"], self.sent[-1]["prompt"])
        broken = rs.json.loads(rs.json.dumps(self.PLAN))
        broken["stories"]["a"]["needs"] = ["b"]
        self.plan(broken)
        self.finish()
        self.assertEqual(self.start(m)["attention"], [])     # the script sends it back by itself
        self.assertIn("loop: ", self.sent[-1]["prompt"])
        self.plan()
        self.finish()
        gate = self.start(m)["attention"][0]
        self.assertEqual((gate["gate"], gate["decided_by"]), ("schedule", "human"))
        with open(gate["artifact"]) as f:
            self.assertIn("```mermaid", f.read())
        stories.decide(self.root, m, "schedule", True)
        self.assertEqual(rs.team(self.root)["pods"], {"api": {"dev": "claude", "reviewer": "codex"},
                                                      "ui": {"dev": "codex", "reviewer": "agy"}})

    def test_a_file_that_stays_wrong_goes_to_the_coordinator(self):
        m = self.project()
        self.start(m)
        self.finish()
        self.start(m)
        self.write("out/schedule.json", "{")
        for _ in range(3):
            self.finish()
            out = self.start(m)
        self.assertEqual(out["attention"][0]["do"], "decide")
        self.assertEqual(len(self.sent), 4)
        with self.assertRaises(RuntimeError):
            stories.decide(self.root, m, "schedule", True)

    def test_stories_go_to_their_pod_in_the_planned_order(self):
        m = self.project()
        self.approved(m)
        for _ in "abcd":
            self.one(m)
        built = [(t["unit"], t["agent"], t["engine"]) for t in self.sent if t["kind"] == "artifact"]
        self.assertEqual(built, [("d", "dev:ui", "codex"), ("a", "dev:api", "claude"),
                                 ("b", "dev:ui", "codex"), ("c", "dev:api", "claude")])
        checked = [(t["unit"], t["agent"], t["engine"]) for t in self.sent if t["kind"] == "review"]
        self.assertEqual(checked[:2], [("d", "reviewer:ui", "agy"), ("a", "reviewer:api", "codex")])
        self.assertIn("`ui` pod", self.sent[0]["prompt"])
        with open(rs.path(self.root, "schedule.md")) as f:
            self.assertEqual(f.read().count(":::done"), 4)

    def test_the_user_can_change_a_pod(self):
        m = self.project()
        self.plan()
        self.start(m)
        stories.decide(self.root, m, "schedule", True)
        team = rs.team(self.root)
        team["pods"]["ui"] = {"dev": "claude", "reviewer": {"engine": "codex", "model": "x", "effort": "max"}}
        rs.write(rs.path(self.root, "team.json"), rs.json.dumps(team))
        self.start(m)
        self.assertEqual(self.sent[-1]["engine"], "claude")
        self.assertEqual(self.opened[-1], ("reviewer:ui", "codex"))
        self.assertEqual(turns.choose(team, "reviewer:ui")["effort"], "max")

    def test_one_at_a_time_unless_asked(self):
        self.approved(self.project())
        self.assertEqual([(t["unit"], t["cwd"]) for t in self.sent], [("d", self.root)])

    def test_no_lanes_without_a_schedule_or_tests(self):
        self.team({"parallel": 3, "test": "true"})
        m = FakeMethod([{"id": "1"}, {"id": "2"}])
        m.INDEPENDENT = True
        self.start(m)
        self.assertEqual(len(self.sent), 1)
        plan = {"pods": {"a": 1, "b": 2}}
        self.assertEqual([stories._lanes(t, plan) for t in (
            {"parallel": 3, "test": "x"}, {"parallel": 3}, {"test": "x"})], [2, 1, 1])

    def test_two_lanes_take_two_pods(self):
        m = self.lanes()
        self.assertEqual([(t["unit"], t["agent"]) for t in self.sent],
                         [("d", "dev:ui"), ("a", "dev:api")])    # c: same pod as a
        d, a = self.sent
        self.assertNotEqual(d["cwd"], a["cwd"])
        self.assertIn("ports 4200 to 4299", d["prompt"])
        self.assertTrue(os.path.exists(os.path.join(a["cwd"], ".claude/settings.local.json")))
        self.assertEqual(rs.dirty(a["cwd"]) + rs.dirty(self.root), [])
        self.build(m, "a", "api/a/x", "a")
        self.assertTrue(os.path.exists(os.path.join(self.root, "api/a/x")))
        self.assertEqual(self.stage("a"), "done")
        c = self.last("c")                      # nothing holds b back but its busy pod
        self.assertEqual((c["agent"], c["cwd"]), ("dev:api", a["cwd"]))
        self.assertTrue(os.path.exists(os.path.join(c["cwd"], "api/a/x")))
        self.assertNotIn("bmad-run/story-a", self.git("branch"))
        self.build(m, "d", "web/d/x", "d")
        self.assertEqual(self.last("b")["cwd"], d["cwd"])
        self.build(m, "c", "api/c/x", "c")
        out = self.build(m, "b", "web/b/x", "b")
        self.assertEqual(out["attention"], [{"do": "finished"}])
        self.assertEqual(stories.clear_trees(self.root), [])
        self.assertFalse(os.path.exists(a["cwd"]))

    def test_conflict_goes_back_to_the_builder_and_its_reviewer(self):
        m = self.lanes()
        self.build(m, "a", "shared", "from a\n")
        self.build(m, "d", "shared", "from d\n")
        fix, d = self.last("d"), rs.load(self.root)["units"]["d"]
        self.assertEqual((d["stage"], d["failed"], fix["agent"]), ("fixing", "conflict", "dev:ui"))
        self.assertIn("git merge " + self.git("rev-parse", "HEAD")[:7], fix["prompt"].replace(
            d["base"], d["base"][:7]))
        self.assertEqual(rs.dirty(fix["cwd"]) + rs.dirty(self.root), [])
        subprocess.run(["git", "-C", fix["cwd"], "merge", "-q", d["base"]], stdout=subprocess.DEVNULL)
        self.build(m, "d", "shared", "from a\nfrom d\n")
        self.assertEqual(self.stage("d"), "done")
        self.assertIn("other finished ones", self.last("d", "review")["prompt"])
        with open(os.path.join(self.root, "shared")) as f:
            self.assertEqual(f.read(), "from a\nfrom d\n")

    def test_generated_notes_never_cause_a_conflict_round(self):
        m = self.lanes()
        m.GENERATED = "epic-*-context.md"
        self.build(m, "a", "out/epic-1-context.md", "from a\n")
        self.build(m, "d", "out/epic-1-context.md", "from d\n")
        self.assertEqual((self.stage("a"), self.stage("d")), ("done", "done"))
        with open(os.path.join(self.root, "out/epic-1-context.md")) as f:
            self.assertEqual(f.read(), "from a\n")

    def test_stories_that_only_fail_together_never_reach_the_shared_branch(self):
        self.write("check.sh", "if [ -e api/a/x ] && [ -e web/d/x ]; then echo CLASH; exit 1; fi\n")
        self.git("commit", "-qam", "check")
        m = self.lanes()
        self.build(m, "a", "api/a/x", "a")
        self.build(m, "d", "web/d/x", "d")
        self.assertFalse(os.path.exists(os.path.join(self.root, "web/d/x")))
        fix = self.last("d")
        self.assertIn("full test run fails", fix["prompt"])
        with open(rs.load(self.root)["units"]["d"]["findings"]) as f:
            self.assertIn("CLASH", f.read())
        for n in range(2):                      # the builder does not manage to repair it
            out = self.build(m, "d", "web/d/y", "try %d" % n)
        self.assertEqual([(x["do"], x["unit"]) for x in out["attention"]], [("decide", "d")])
        self.assertIn("full test run failed", out["attention"][0]["why"])

    def test_one_combination_at_a_time(self):
        gate = os.path.join(self.root, ".bmad", "go")
        self.write("check.sh", "while [ ! -e '%s' ]; do sleep 0.05; done\n" % gate)
        self.git("commit", "-qam", "check")
        m = self.lanes()
        for unit in "da":
            self.finish("done", turn=self.last(unit)["id"])
        self.start(m)
        for unit in "da":
            self.finish("approve", turn=self.last(unit)["id"])
        out = self.start(m)
        self.assertEqual((self.stage("d"), self.stage("a"), out["then"]), ("testing", "approved", "wait"))
        self.assertEqual(stories.tests(self.root), (True, []))
        rs.write(gate, "")
        self.settle(m)
        self.assertEqual((self.stage("d"), self.stage("a")), ("done", "done"))

    def test_an_open_decision_does_not_stop_the_other_lane(self):
        m = self.project()
        m.todo[3]["done_checkpoint"] = True
        self.team({"parallel": 2})
        self.approved(m)
        self.finish("done", turn=self.last("d")["id"])
        self.start(m)
        steps = [("d", "approve"), ("a", "done"), ("a", "approve")]

        def wait(root, timeout, method=None, tests=None):
            for _ in range(200):
                running, ended = tests()
                if ended:
                    return ended
                if not running:
                    break
                time.sleep(0.03)
            if not steps:
                return []
            unit, state = steps.pop(0)
            t = self.last(unit)
            self.finish(state, turn=t["id"])
            return [{"turn": t["id"], "state": state}]
        self.patch(turns, "wait", wait)
        attention = stories.follow(self.root, m, 60)[2]
        self.assertEqual([x["gate"] for x in attention], ["done:d"])
        _, started, attention = stories.follow(self.root, m, 60)    # the human takes their time
        self.assertEqual(attention, [])
        self.assertIn("a: done", started)
        self.assertEqual(self.last("c")["agent"], "dev:api")
        self.assertEqual([x["gate"] for x in self.start(m)["attention"]], ["done:d"])

    def test_redo_waits_until_the_pod_is_free(self):
        m = self.project()
        self.approved(m)
        self.one(m)
        for _ in range(3):
            self.finish("blocked")
            self.start(m)
        self.assertEqual(self.sent[-1]["unit"], "c")
        stories.redo(self.root, "a", "")
        before = len(self.sent)
        self.start(m)
        self.assertEqual((len(self.sent), self.stage("a")), (before, "new"))
        self.one(m)
        self.assertEqual(self.sent[-1]["unit"], "a")

    def test_lanes_are_chosen_at_the_gate(self):
        m = self.project()
        self.plan()
        self.start(m)
        stories.decide(self.root, m, "schedule", True, lanes=2)
        self.start(m)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(rs.team(self.root)["test"], "sh check.sh")

    def test_uncommitted_bmad_stops_lanes_with_a_reason(self):
        self.git("rm", "-q", "--cached", "_bmad/x")
        self.write(".gitignore", "_bmad\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")
        self.team({"parallel": 2})
        out = self.approved(self.project())
        self.assertIn("must be committed", out["attention"][0]["why"])

    def test_a_stuck_story_holds_up_only_what_needs_it(self):
        m = self.project()
        self.approved(m)
        self.one(m)                                              # d is done, a is running
        for n in range(3):
            self.write("api/a%d.py" % n, "half finished")
            self.git("add", "-A")
            self.git("commit", "-q", "-m", "try %d" % n)
            self.finish("blocked")
            out = self.start(m)
        self.assertEqual(self.sent[-1]["unit"], "c")
        self.assertFalse(os.path.exists(os.path.join(self.root, "api")))
        self.assertIn("bmad-run/attempt-a-3", self.git("branch"))
        self.write("api/c.py", "good")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "c")
        out = self.one(m)
        self.assertEqual([x["unit"] for x in out["attention"] if x.get("unit")], ["a"])
        stories.redo(self.root, "a", "use the other table")
        self.start(m)
        self.assertEqual(self.sent[-1]["unit"], "a")
        self.assertTrue(os.path.exists(os.path.join(self.root, "api/c.py")))   # c's work stays
        self.assertIn("attempt-a-3", self.sent[-1]["prompt"])

    def test_waiting_for_a_skipped_story_is_reported(self):
        m = self.project()
        self.approved(m)
        self.one(m)
        self.finish("done")
        stories.skip(self.root, "a", m)
        self.start(m)
        out = self.one(m)
        self.assertIn("b waits for a", out["attention"][0]["why"])
        stories.skip(self.root, "b", m)
        self.assertEqual(self.start(m)["attention"], [{"do": "finished"}])

    def test_small_or_running_projects_are_not_asked_for_a_schedule(self):
        m = self.project()
        m.listed = m.listed[:2]
        self.start(m)
        self.assertEqual(self.sent[-1]["unit"], "a")
        m.listed = m.todo
        self.assertEqual(self.start(m)["attention"], [])
        self.assertNotIn("schedule", rs.load(self.root)["phases"])


if __name__ == "__main__":
    unittest.main()
