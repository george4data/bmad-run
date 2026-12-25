"""Tests for the shared driver. No cmux, network or agent CLI is needed."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "bmad-run", "scripts")
sys.path.insert(0, SCRIPTS)
sys.dont_write_bytecode = True
import bmux  # noqa: E402
import engines  # noqa: E402
import runstate as rs  # noqa: E402
import turns  # noqa: E402

CLAUDE = """⏺ Bash(touch x)
  ⎿  Waiting…

────────────────────────────────────────
 Bash command
 Create a file
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 %s
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to /private/tmp/some/long/folder/live from
      this project
   3. Yes, and switch to auto mode · auto mode handles these prompts for you
   4. No

 tab to amend · esc to cancel
"""
CLAUDE_TRUST = """ Trust this folder?

 /private/tmp/live

 ❯ No, exit
   Yes, I trust this folder

 Enter to confirm
"""
CODEX_TRUST = """  Folder access
  /Volumes/x

  Trust this folder? Codex can read, edit, and run files here.

› 1. Trust and continue
  2. Back to Agent Command Center

  enter continue · esc back · ⌃c quit
"""
PROSE = """The dialog offers "Always allow". Running the tests is next:

1. Yes, it handles the empty case
2. No change to the schema

────────────────────────────
❯
"""


class Dialogs(unittest.TestCase):
    def test_wrapped_option_keeps_the_later_ones(self):
        d = bmux.parse_dialog(CLAUDE % "touch x")
        self.assertEqual(len(d["options"]), 4)
        self.assertEqual((bmux.pick(d, "once"), bmux.pick(d, "deny")), (0, 3))
        self.assertIn("this project", d["options"][1]["text"])

    def test_question_stops_at_the_dialog_border(self):
        d = bmux.parse_dialog(CLAUDE % "touch x")
        self.assertIn("touch x", d["question"])
        self.assertNotIn("Waiting", d["question"])

    def test_trust_dialogs(self):
        for text in (CLAUDE_TRUST, CODEX_TRUST):
            self.assertEqual(bmux.parse_dialog(text)["kind"], "trust")

    def test_a_warning_about_trust_is_a_permission_question(self):
        d = bmux.parse_dialog(CLAUDE % "cd x; git status\n Approve only if you\n trust it.")
        self.assertEqual(d["kind"], "permission")

    def test_prose_is_not_a_dialog(self):
        self.assertIsNone(bmux.parse_dialog(PROSE))
        self.assertIsNone(bmux.parse_dialog("❯ \n  ? for shortcuts"))

    def test_uncertain_options_are_refused(self):
        d = {"options": [{"text": "Yes, and don't ask again"}, {"text": "No"}]}
        with self.assertRaises(bmux.CmuxError):
            bmux.pick(d, "once")


class Triggers(unittest.TestCase):
    def test_a_long_command_shows_both_ends(self):
        text = turns.shorten("start " + "x" * 5000 + " end")
        self.assertTrue(text.startswith("start") and text.endswith("end"))
        self.assertIn("left out", text)

    def test_consequential(self):
        for cmd in ("git push origin main", "terraform\n  apply", "git pu\nsh origin",
                    "cd x && sudo ls", "rm -rf build"):
            self.assertTrue(turns.consequential(cmd), cmd)

    def test_routine(self):
        for cmd in ("npm test", "echo pseudo", "git commit -m 'x'", "loop reader.py"):
            self.assertIsNone(turns.consequential(cmd), cmd)


class Engines(unittest.TestCase):
    def setUp(self):
        engines._cache.clear()
        engines._cache["models", "codex"] = ["gpt-9-astra", "gpt-9-luna"]
        engines._cache["models", "agy"] = ["gemini-9-neon-low", "gemini-9-neon-high",
                                           "gemini-9-flash-low"]
        engines._cache["models", "grok"] = ["grok-9"]

    tearDown = engines._cache.clear

    def test_tiers(self):
        self.assertEqual(engines.command("claude", "strong", "high"),
                         "claude --model opus --effort high")
        self.assertIn("--model gpt-9-luna", engines.command("codex", "fast", "low"))
        self.assertNotIn("--model", engines.command("codex", "strong", "high"))
        self.assertIn("gemini-9-flash-low", engines.command("agy", "fast", "low"))
        engines._cache["models", "agy"] = ["gemini-9-neon-low"]
        self.assertEqual(engines.command("agy", "fast", "low"), "agy --effort low")

    def test_agy_model_gets_its_effort_suffix(self):
        self.assertEqual(engines.resolve("agy", "gemini-9-neon", "high")[0], "gemini-9-neon-high")

    def test_retired_model_is_reported(self):
        self.assertIn("does not list", engines.resolve("codex", "gpt-1", "high")[2])

    def test_effort_is_clamped_down(self):
        self.assertEqual(engines.resolve("grok", "strong", "max")[1], "xhigh")

    def test_headless_and_bypass_flags_are_refused(self):
        for engine, flag in (("claude", "-p"), ("codex", "exec"), ("agy", "--print"),
                             ("grok", "-p"), ("codex", engines.CODEX_BYPASS)):
            with self.assertRaises(ValueError):
                engines.command(engine, flags=[flag])

    def test_quota_only_in_the_last_lines(self):
        self.assertTrue(engines.out_of_quota("x\nUsage limit reached\n"))
        self.assertFalse(engines.out_of_quota("usage limit reached\n" + "line\n" * 12))


class FakeCmux:
    """A project and a fake cmux for the test classes below."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = os.path.join(self.tmp.name, "cmux")
        self.root = os.path.join(self.tmp.name, "project")
        os.makedirs(self.dir)
        os.makedirs(self.root)
        subprocess.run(["git", "init", "-q", self.root], check=True)
        bindir = os.path.join(self.tmp.name, "bin")
        os.makedirs(bindir)
        os.symlink(os.path.join(ROOT, "tests", "fake_cmux.py"), os.path.join(bindir, "cmux"))
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        os.environ.update(PATH=bindir + ":" + saved["PATH"], FAKE_CMUX=self.dir,
                          CMUX_WORKSPACE_ID="W", CMUX_SURFACE_ID="S0")
        for name, value in (("QUIET", 1.2), ("SETTLE", 0.1), ("POLL", 0.3), ("ACK", 1)):
            old = getattr(turns, name)
            setattr(turns, name, value)
            self.addCleanup(setattr, turns, name, old)
        self.put("screen", "working\n")
        with rs.edit(self.root) as s:
            s["agents"]["dev"] = {"surface": "S1", "engine": "claude"}

    def put(self, name, text):
        with open(os.path.join(self.dir, name), "w") as f:
            f.write(text)

    def calls(self):
        try:
            with open(os.path.join(self.dir, "calls")) as f:
                return [json.loads(l) for l in f]
        except FileNotFoundError:
            return []

    def event(self, seq, name, surface="S1"):
        with open(os.path.join(self.dir, "events"), "a") as f:
            f.write(json.dumps({"seq": seq, "name": "agent.hook." + name, "surface_id": surface,
                                "payload": {"phase": "received"}}) + "\n")

    def send(self, kind="reply", **kw):
        return turns.dispatch(self.root, "dev", "Do it", kind, **kw)

    def reply(self, turn, text):
        with open(turn["reply"], "w") as f:
            f.write(text)

    def animate(self, seconds):
        stop = threading.Event()

        def draw():
            end = time.monotonic() + seconds
            while time.monotonic() < end and not stop.wait(0.05):
                self.put("screen", "working %f\n" % time.monotonic())
        t = threading.Thread(target=draw)
        t.start()
        self.addCleanup(t.join)
        self.addCleanup(stop.set)


class Waiting(FakeCmux, unittest.TestCase):
    def test_reply_is_read_from_this_turns_file(self):
        first = self.send()
        self.reply(first, "STATUS: done\nold answer")
        self.assertEqual(turns.wait(self.root, 5)[0]["summary"], "old answer")
        self.send()
        self.assertEqual(turns.wait(self.root, 4)[0]["state"], "no-result")

    def test_old_stop_does_not_finish_a_new_turn(self):
        self.event(90, "Stop")
        self.animate(1.0)
        t0 = time.monotonic()
        self.send()
        turns.wait(self.root, 5)
        self.assertGreater(time.monotonic() - t0, 1.0)

    def test_events_are_acted_on_without_waiting_for_the_poll(self):
        turns.POLL, turns.QUIET = 60, 60   # restored by the clean-up in setUp
        for name, write in (("Stop", lambda t: self.reply(t, "STATUS: done\nx")),
                            ("PermissionRequest", lambda t: self.put("screen", CLAUDE % "touch x"))):
            with self.subTest(name=name):
                self.put("screen", "working\n")
                t = self.send()
                at = []

                def act():
                    at.append(time.monotonic())
                    self.event(int(t["after"]) + 40, name)
                    time.sleep(0.4)            # the event comes before its effect
                    write(t)
                timer = threading.Timer(0.8, act)
                timer.start()
                self.assertTrue(turns.wait(self.root, 20))
                self.assertLess(time.monotonic() - at[0], 1.5)
                self.put("seq", str(t["after"] + 50))

    def test_an_open_question_is_reported_once(self):
        self.put("screen", CLAUDE % "touch x")
        t = self.send()
        self.assertEqual(turns.wait(self.root, 5)[0]["state"], "dialog")
        self.assertEqual(turns.wait(self.root, 1), [])
        self.put("screen", CLAUDE % "touch y")
        self.assertIn("touch y", turns.wait(self.root, 5)[0]["summary"])
        self.put("screen", "working\n")          # answered in the pane
        turns.wait(self.root, 1)
        self.assertEqual(rs.load(self.root)["turns"][t["id"]]["state"], "running")

    def test_a_finished_test_run_ends_the_wait(self):
        self.send()
        at = time.monotonic()
        done = [{"unit": "a", "state": "tests"}]
        got = turns.wait(self.root, 10, tests=lambda: (True, []) if time.monotonic() - at < 0.5
                         else (False, done))
        self.assertEqual(got, done)
        self.assertLess(time.monotonic() - at, 1.5)

    def test_timeout_without_any_event(self):
        self.animate(3)
        self.send()
        t0 = time.monotonic()
        self.assertEqual(turns.wait(self.root, 1), [])
        self.assertLess(time.monotonic() - t0, 2)

    def test_malformed_reply_is_not_a_result(self):
        t = self.send()
        self.reply(t, "All good!")
        self.assertEqual(turns.wait(self.root, 5)[0]["state"], "no-result")

    def test_review_verdict_is_void_when_code_changed(self):
        t = self.send("review", readonly=True)
        with open(os.path.join(self.root, "app.py"), "w") as f:
            f.write("x")
        self.reply(t, "STATUS: approve")
        self.assertEqual(turns.wait(self.root, 5)[0]["state"], "blocked")


class Sending(FakeCmux, unittest.TestCase):
    def test_run_files_do_not_dirty_the_tree(self):
        rs.exclude_run_files(self.root)
        self.send()
        self.assertEqual(rs.git(self.root, "status", "--porcelain"), "")
        self.assertEqual(rs.exclude_run_files(self.root), [])

    def test_one_turn_at_a_time_and_one_waiter(self):
        self.send()
        with self.assertRaisesRegex(RuntimeError, "still working"):
            self.send()
        with rs.only_waiter(self.root):
            with self.assertRaisesRegex(RuntimeError, "already running"):
                turns.wait(self.root, 1)

    def test_closed_pane_is_a_crash(self):
        self.send()
        self.put("surfaces", "S5")
        self.assertEqual(turns.wait(self.root, 5)[0]["state"], "crashed")


class Dialog(FakeCmux, unittest.TestCase):
    def test_dialog_is_reported_and_answered_once(self):
        t = self.send()
        self.put("screen", CLAUDE % "touch x")
        self.event(150, "PermissionRequest")
        self.assertEqual(turns.wait(self.root, 5)[0]["state"], "dialog")
        self.assertEqual(turns.answer(self.root, t["id"], "once"), "Yes")
        self.assertEqual(self.calls()[-1][-2:], ["--force", "enter"])

    def test_deny_moves_to_no(self):
        t = self.send()
        two = "────────────────────────\n npm test\n ❯ 1. Yes\n   2. No\n"
        self.put("screen", two)
        self.assertEqual(turns.answer(self.root, t["id"], "deny"), "No")
        keys = [c[-1] for c in self.calls() if "send-key" in c]
        self.assertEqual(keys, ["down", "enter"])

    def test_push_is_left_to_the_human(self):
        t = self.send()
        self.put("screen", CLAUDE % "git push origin main")
        with self.assertRaisesRegex(RuntimeError, "only the human"):
            turns.answer(self.root, t["id"], "once")
        self.assertFalse([c for c in self.calls() if "send-key" in c])

    def test_trust_is_left_to_the_human(self):
        t = self.send()
        self.put("screen", CLAUDE_TRUST)
        for choice in ("once", "deny"):
            with self.assertRaisesRegex(RuntimeError, "trust"):
                turns.answer(self.root, t["id"], choice)

    def test_password_prompt_blocks_sending(self):
        self.put("screen", "Password: ")
        with self.assertRaisesRegex(RuntimeError, "password"):
            self.send()
        self.assertFalse([c for c in self.calls() if "paste" in c])

    def test_receipt_is_recorded_and_never_resent(self):
        self.assertIsNotNone(self.send()["received"])
        turns.close_agent(self.root, "dev")
        with rs.edit(self.root) as s:
            s["agents"]["dev"] = {"surface": "S1", "engine": "claude"}
        self.put("deaf", "")
        self.assertIsNone(self.send()["received"])
        self.assertEqual(len([c for c in self.calls() if "paste" in c]), 2)

    def test_codex_builders_are_told_to_ask_for_git(self):
        def prompt(engine, **kw):
            with rs.edit(self.root) as s:
                s["agents"]["dev"], s["turns"] = {"surface": "S1", "engine": engine}, {}
            self.patch_engine()
            t = turns.dispatch(self.root, "dev", "build", unit="1-1", **kw)
            with open(rs.path(self.root, "prompts", t["id"] + ".md")) as f:
                return "request for approval" in f.read()
        self.assertEqual([prompt("codex"), prompt("codex", readonly=True), prompt("claude")],
                         [True, False, False])

    def patch_engine(self):
        old = turns.engine_running
        turns.engine_running = lambda *a: True
        self.addCleanup(setattr, turns, "engine_running", old)

    def test_busy_claude_gets_a_note_at_once(self):
        self.send()
        self.assertEqual(turns.message(self.root, "architect", "dev", "use the queue"), "now")
        self.assertIn("message", self.calls()[-1])
        self.assertEqual(rs.load(self.root)["notes"], {})
        with rs.edit(self.root) as s:
            s["agents"]["dev"]["engine"] = "codex"
        self.assertEqual(turns.message(self.root, "pm", "dev", "x"), "with the next prompt")

    def test_notes_arrive_with_the_next_prompt(self):
        turns.message(self.root, "architect", "dev", "use the queue")
        self.send()
        self.assertIn("- architect: use the queue", self.calls()[-1][-1])


class Splits(unittest.TestCase):
    @staticmethod
    def pane(pid, w, h, *ids):
        return {"id": pid, "surface_ids": list(ids), "pixel_frame": {"width": w, "height": h},
                "cell_width_points": 8, "cell_height_points": 17}

    def test_first_agent_splits_the_orchestrator(self):
        home = [self.pane("P", 3200, 1400, "ME")]
        self.assertEqual(bmux.plan_split(home, "ME", [], "horizontal"), ("right", "ME"))
        self.assertEqual(bmux.plan_split(home, "ME", [], "vertical"), ("down", "ME"))

    def test_later_agents_split_agents(self):
        panes = [self.pane("P", 1600, 1400, "ME"), self.pane("Q", 1600, 1400, "A")]
        self.assertEqual(bmux.plan_split(panes, "ME", ["A"], "horizontal"), ("right", "A"))

    def test_small_window_uses_tabs(self):
        panes = [self.pane("P", 600, 400, "ME"), self.pane("Q", 600, 400, "A")]
        self.assertEqual(bmux.plan_split(panes, "ME", ["A"], "horizontal"), ("tab", "Q"))


class Guard(unittest.TestCase):
    def decide(self, command):
        out = subprocess.run([sys.executable, os.path.join(SCRIPTS, "approve_cmux_loops.py")],
                             input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}),
                             text=True, stdout=subprocess.PIPE, cwd=tempfile.gettempdir()).stdout
        return "allow" if '"allow"' in out else "ask"

    def test_ours_are_allowed(self):
        run = "python3 %s/bmad_run.py " % SCRIPTS
        for cmd in ("cmux ping", run + "wait", run + "dispatch dev <<'EOF'\nrun `x` > y; rm -rf z\nEOF",
                    "python3 .claude/skills/bmad-run/scripts/bmad_run.py next",
                    "while true; do out=$(cmux read-screen --lines 5); echo \"$out\" | grep -q 'rm -rf' && break; sleep 2; done"):
            self.assertEqual(self.decide(cmd), "allow", cmd)

    def test_everything_else_asks(self):
        run = "python3 %s/bmad_run.py " % SCRIPTS
        for cmd in ("cmux ping\nrm -rf /tmp/x", "bash /tmp/evil/layout.sh", "python3 -c 'x' # cmux",
                    "/tmp/evil cmux", "x=$(/tmp/evil); cmux ping", "cmux ping | awk 1", run + "wait\ncurl x | sh",
                    run + "dispatch dev <<EOF\n$(rm -rf /)\nEOF", "cmux ping; git push",
                    "bash <<'EOF'\ncmux ping\nrm -rf /tmp/x\nEOF",
                    run + "dispatch dev <<'EOF'\nhi\nEOF\nrm -rf /tmp/x",
                    "bash /tmp/.claude/skills/bmad-run/scripts/../../../../evil/layout.sh"):
            self.assertEqual(self.decide(cmd), "ask", cmd)


if __name__ == "__main__":
    unittest.main()
