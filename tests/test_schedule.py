"""Checking, ordering and drawing the delivery schedule."""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "bmad-run", "scripts"))
sys.dont_write_bytecode = True
import engines  # noqa: E402
import runstate as rs  # noqa: E402
import schedule  # noqa: E402


class Method:
    def __init__(self, rows):
        self.rows = rows

    def output_folder(self, root):
        return "out"

    def stories(self, root):
        return self.rows


class Schedule(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.addCleanup(engines._cache.clear)
        for e in engines.ENGINES:
            engines._cache["status", e] = "ready" if e in ("claude", "codex") else "missing"
        setups = [{"engine": e, "model": "strong", "effort": "high"} for e in ("claude", "codex")]
        rs.write(rs.path(self.root, "team.json"), json.dumps({"roles": {
            "dev": dict(setups[0], fallback=setups[1:]),
            "reviewer": dict(setups[1], fallback=setups[:1])}}))

    def plan(self, rows, pods=("api", "ui"), after=None, done=(), **extra):
        """rows: id -> (pod, touches, needs, size, priority)"""
        method = Method([{"id": k, "title": "story %s" % k, "after": (after or {}).get(k, []),
                          "done": k in done} for k in rows])
        data = dict({"pods": {p: {"owns": [p + "/**"]} for p in pods}, "stories": {
            k: dict(zip(("pod", "touches", "needs", "size", "priority"), v)) for k, v in rows.items()},
            "test": "make test"}, **extra)
        rs.write(os.path.join(self.root, "out/schedule.json"), json.dumps(data))
        return method

    GOOD = {"a": ("api", ["api/a"], [], "S", 2), "b": ("api", ["api/b"], ["a"], "L", 2),
            "c": ("ui", ["ui/c"], ["a"], "S", 2), "d": ("ui", ["ui/d"], [], "S", 2)}

    def test_paths_that_may_meet(self):
        for a, b, meet in (("api/**", "api/cart/x.py", True), ("api/cart", "api/cart2", False),
                           ("src/*.py", "src/a.ts", True), ("**/lock", "web/x", True),
                           ("./api/x", "api/x/y", True), ("app.py", "api/x", False)):
            self.assertEqual(schedule.overlap([a], [b]), meet, (a, b))
        self.assertTrue(schedule.overlap([], ["x"]))

    def test_good_plan(self):
        self.assertEqual(schedule.problems(self.root, self.plan(self.GOOD)), [])

    def test_mistakes_are_named(self):
        bad = lambda **change: dict(self.GOOD, **change)
        for rows, text in ((bad(a=("api", ["api/a"], ["b"], "S", 2)), "loop: a -> b -> a"),
                           (bad(a=("api", ["api/a"], ["zz"], "S", 2)), "a needs zz"),
                           (bad(a=("web", ["api/a"], [], "S", 2)), "no pod 'web'"),
                           (bad(a=("api", [], [], "S", 2)), "`touches` is empty"),
                           (bad(a=("api", "api/a", [], "S", 2)), "`touches` must be a list"),
                           (bad(a=("api", ["api/a"], [], "XL", 2)), "`size`"),
                           (bad(a=("api", ["api/a"], [], "S", True + 8)), "`priority`")):
            self.assertIn(text, "; ".join(schedule.problems(self.root, self.plan(rows))))
        for command, text in ((None, "`test` must be"), ("git push && make test", "only the human")):
            self.assertIn(text, "; ".join(schedule.problems(self.root, self.plan(self.GOOD, test=command))))
        m = self.plan(self.GOOD)
        m.rows = m.rows[1:] + [{"id": "new", "title": "n", "after": [], "done": False}]
        text = "; ".join(schedule.problems(self.root, m))
        self.assertIn("a is not a story", text)
        self.assertIn("new is missing", text)
        for junk in ("[]", "{", '{"pods": {}, "stories": {}}', '{"pods": {"a": 1}, "stories": {}}'):
            rs.write(os.path.join(self.root, "out/schedule.json"), junk)
            self.assertTrue(schedule.problems(self.root, m), junk)

    def test_bmads_own_order_counts(self):
        plan = schedule.read(self.root, self.plan(self.GOOD, after={"d": ["c"]}))[0]
        self.assertEqual(plan["stories"]["d"]["needs"], ["c"])
        self.assertIn("loop", schedule.problems(self.root, self.plan(self.GOOD, after={"a": ["b"]}))[0])

    def test_what_starts_next(self):
        plan = schedule.read(self.root, self.plan(self.GOOD))[0]
        self.assertEqual(schedule.pick(plan, set(), [], 1), ["a"])        # it holds up the most
        self.assertEqual(schedule.pick(plan, set(), [], 3), ["a", "d"])
        self.assertEqual(schedule.pick(plan, {"a"}, ["d"], 3), ["b"])     # c shares d's pod
        shared = dict(self.GOOD, d=("ui", ["api/a/x"], [], "S", 2))
        plan = schedule.read(self.root, self.plan(shared))[0]
        self.assertEqual(schedule.pick(plan, set(), [], 3), ["a"])        # d changes a's files
        urgent = dict(self.GOOD, c=("ui", ["ui/c"], ["a"], "S", 1), b=("api", ["api/b"], [], "L", 2))
        plan = schedule.read(self.root, self.plan(urgent))[0]
        self.assertEqual(schedule.pick(plan, set(), [], 1), ["a"])        # c is urgent and needs a

    def test_a_story_outside_the_plan_runs_alone_and_last(self):
        m = self.plan(self.GOOD)
        m.rows.insert(0, {"id": "new", "title": "n", "after": [], "done": False})
        plan = schedule.read(self.root, m)[0]
        self.assertEqual(schedule.pick(plan, set(), [], 3), ["a", "d"])
        self.assertEqual(schedule.pick(plan, set("abcd"), [], 3), ["new"])
        self.assertEqual(schedule.pick(plan, set(), ["new"], 3), [])

    def test_gain_from_more_lanes(self):
        plan = schedule.read(self.root, self.plan(self.GOOD))[0]
        self.assertEqual([schedule.simulate(plan, n)[0] for n in (1, 2)], [6, 4])

    def test_same_files_without_an_order_are_pointed_out(self):
        rows = dict(self.GOOD, d=("ui", ["ui/c", "api/b"], [], "S", 2))
        remarks = schedule.read(self.root, self.plan(rows))[2]
        self.assertIn("d changes the same files as b, c, but the plan does not say which comes first",
                      remarks)
        rows["d"] = ("ui", ["ui/c", "api/b"], ["b", "c"], "S", 2)
        self.assertFalse([r for r in schedule.read(self.root, self.plan(rows))[2] if "same files" in r])

    def test_crew_uses_two_vendors(self):
        m = self.plan(self.GOOD)
        plan, team = schedule.read(self.root, m)[0], rs.team(self.root)
        self.assertEqual(schedule.crew(self.root, m, team, plan),
                         {"api": {"dev": "claude", "reviewer": "codex"},
                          "ui": {"dev": "codex", "reviewer": "claude"}})
        plan["pods"]["ui"]["dev"] = "claude"
        self.assertEqual(schedule.crew(self.root, m, team, plan)["ui"],
                         {"dev": "claude", "reviewer": "codex"})
        m.SKILLS = {"dev": ("not-installed",)}
        with self.assertRaises(RuntimeError):
            schedule.crew(self.root, m, team, schedule.read(self.root, m)[0])

    def test_picture(self):
        m = self.plan(self.GOOD, gaps=["nobody | writes the API contract"], done=("a",))
        m.rows[1]["title"] = 'say "hi"] | end'
        out = schedule.draw(self.root, m)
        with open(out["view"]) as f:
            text = f.read()
        for part in ("Longest chain: b.", ":::done", "s0 --> s1", "| api | api/\\*\\* | claude | codex | 1 |",
                     "Set now: 1 at once. Full test run before a story counts: `make test`",
                     "- nobody   writes the API contract", 's1["b: say  hi     end"]'):
            self.assertIn(part, text)

    def test_record_counts_real_results_only(self):
        s = {"units": {"a": {"stage": "done", "setup": {"engine": "codex"}, "rounds": 2,
                             "tried": ["claude/strong/high"]}, "b": {"stage": "building"}}}
        self.assertEqual(schedule.record(s), [
            "claude: 0 stories built, 0 rounds of review changes, 1 failed attempts",
            "codex: 1 stories built, 2 rounds of review changes, 0 failed attempts"])


if __name__ == "__main__":
    unittest.main()
