"""The planning and build-review pipeline, with real git and scripted agents."""
import os
import subprocess
import sys
import tempfile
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


class Pipeline(unittest.TestCase):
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

        def wait(root, timeout, method=None):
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

    def test_parallel_stories_use_worktrees_and_merge(self):
        self.write("_bmad/x", "x")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "bmad")
        self.team({"parallel": 2})
        m = FakeMethod([{"id": "1.1"}, {"id": "1.2"}, {"id": "1.3"}])
        self.start(m)
        one, two = self.sent
        self.assertEqual({one["agent"], two["agent"]}, {"dev:1.1", "dev:1.2"})
        self.assertNotEqual(one["cwd"], two["cwd"])
        self.assertEqual(rs.dirty(self.root), [])
        self.write("a.txt", "a", one["cwd"])
        self.git("add", "-A", cwd=one["cwd"])
        self.git("commit", "-qm", "a", cwd=one["cwd"])
        self.finish(turn=one["id"])
        self.start(m)
        self.finish("approve")
        self.start(m)
        self.assertTrue(os.path.exists(os.path.join(self.root, "a.txt")))
        self.assertFalse(os.path.exists(one["cwd"]))
        self.assertEqual(self.sent[-1]["unit"], "1.3")

    def test_merge_conflict_is_reported_and_undone(self):
        self.write("_bmad/x", "x")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "bmad")
        self.team({"parallel": 2})
        m = FakeMethod([{"id": "1.1"}])
        self.start(m)
        self.commit("theirs\n", self.sent[-1]["cwd"])
        self.commit("ours\n")
        self.finish()
        self.start(m)
        self.finish("approve")
        out = self.start(m)
        self.assertIn("conflicts", out["attention"][0]["why"])
        self.assertEqual(rs.dirty(self.root), [])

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


if __name__ == "__main__":
    unittest.main()
