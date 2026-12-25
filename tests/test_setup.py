"""Installer, project hooks, and the Codex side of the permission guard."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(ROOT, "bmad-run")
FOLDERS = {"claude": ".claude/skills", "codex": ".agents/skills", "agy": ".agents/skills",
           "grok": ".grok/skills"}


class Install(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.realpath(tmp.name)

    def install(self, target):
        subprocess.run(["bash", os.path.join(SKILL, "install.sh"), "--target", target],
                       cwd=self.dir, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def load(self, name):
        with open(os.path.join(self.dir, name)) as f:
            return json.load(f)

    def test_every_cli_gets_a_working_copy(self):
        for target, folder in FOLDERS.items():
            self.install(target)
            base = os.path.join(self.dir, folder, "bmad-run")
            for name in ("SKILL.md", "references/pause-triggers.json", "scripts/bmad_run.py"):
                self.assertTrue(os.path.exists(os.path.join(base, name)), (target, name))
            out = subprocess.run([sys.executable, "-B", os.path.join(base, "scripts/bmad_run.py"), "--help"],
                                 stdout=subprocess.PIPE, text=True)
            self.assertIn("one waiter", out.stdout)

    def test_rules_are_written_once(self):
        self.install("claude")
        first = self.load(".claude/settings.local.json")
        self.install("claude")
        self.assertEqual(first, self.load(".claude/settings.local.json"))
        rules = first["permissions"]
        self.assertTrue(any("bmad_run.py" in r for r in rules["allow"]))
        self.assertIn("Bash(uv run _bmad/scripts/:*)", rules["allow"])
        self.assertIn("Bash(git push:*)", rules["ask"])
        self.assertIn("Bash(sudo:*)", rules["deny"])
        self.assertNotIn("Bash(git branch:*)", rules["ask"])
        self.assertIn("Bash(git branch -D:*)", rules["ask"])
        self.assertNotIn("Bash(git reset:*)", rules["ask"])
        self.assertIn("Bash(git reset * --hard*)", rules["ask"])

    def test_codex_hooks_keep_the_users_own(self):
        os.makedirs(os.path.join(self.dir, ".codex"))
        mine = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "true"}]}]}}
        with open(os.path.join(self.dir, ".codex/hooks.json"), "w") as f:
            json.dump(mine, f)
        self.install("codex")
        self.install("codex")
        hooks = self.load(".codex/hooks.json")["hooks"]
        self.assertEqual(hooks["Stop"], mine["hooks"]["Stop"])
        for event in ("PreToolUse", "PermissionRequest"):
            ours = [h for g in hooks[event] for h in g["hooks"] if "approve_cmux" in h["command"]]
            self.assertEqual(len(ours), 1)


class CodexGuard(unittest.TestCase):
    def decide(self, event, command):
        out = subprocess.run(
            [sys.executable, os.path.join(SKILL, "scripts/approve_cmux_loops.py")], text=True,
            input=json.dumps({"hook_event_name": event, "tool_name": "Bash",
                              "tool_input": {"command": command}}),
            env=dict(os.environ, BMAD_HOOK_PROVIDER="codex"), stdout=subprocess.PIPE).stdout
        return "allow" if '"allow"' in out else "deny" if '"deny"' in out else ""

    def test_decisions(self):
        for event, command, want in (
                ("PermissionRequest", "cmux ping", "allow"),
                ("PreToolUse", "cmux ping", ""),
                ("PermissionRequest", "npm test", ""),
                ("PreToolUse", "rm -rf build", "deny"),
                ("PreToolUse", 'cmux send "$(rm -rf /)"', "deny"),
                ("PermissionRequest", "git push --force", "deny")):
            self.assertEqual(self.decide(event, command), want, (event, command))


class CodexRules(unittest.TestCase):
    """A personal `allow git push` must not reach the agents of a run."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        subprocess.run(["bash", os.path.join(SKILL, "scripts/setup_project_hooks.sh"), tmp.name],
                       check=True, stdout=subprocess.DEVNULL)
        self.rules = os.path.join(tmp.name, ".codex/rules/bmad-run.rules")
        self.personal = os.path.join(tmp.name, "personal.rules")
        with open(self.personal, "w") as f:
            f.write('prefix_rule(pattern=["git"], decision="allow")\n')

    def test_human_only_commands_are_listed(self):
        with open(self.rules) as f:
            text = f.read()
        for command in ('["git", "push"]', '["npm", "publish"]', '["sudo"]', '["terraform", "apply"]'):
            self.assertIn("pattern=%s, decision=\"forbidden\"" % command, text)
        self.assertNotIn('["rmdir"]', text)

    @unittest.skipUnless(shutil.which("codex"), "codex is not installed")
    def test_codex_puts_them_above_personal_rules(self):
        for command, want in (("git push origin main", "forbidden"), ("git reset --hard", "forbidden"),
                              ("git commit -m x", "allow")):
            out = subprocess.run(["codex", "execpolicy", "check", "--rules", self.personal, "--rules",
                                  self.rules, *command.split()], stdout=subprocess.PIPE, text=True).stdout
            self.assertEqual(json.loads(out)["decision"], want, command)


class Docs(unittest.TestCase):
    def test_startup_text_stays_small(self):
        size = os.path.getsize(os.path.join(SKILL, "SKILL.md"))
        self.assertLess(size, 8000, "SKILL.md is read at every start; move details to references/")

    def test_documented_commands_exist(self):
        import re
        help_text = subprocess.run([sys.executable, "-B", os.path.join(SKILL, "scripts/bmad_run.py"), "--help"],
                                   stdout=subprocess.PIPE, text=True).stdout
        known = set(re.search(r"\{([\w,]+)\}", help_text).group(1).split(","))
        for name in ["SKILL.md"] + ["references/" + n for n in os.listdir(os.path.join(SKILL, "references"))]:
            with open(os.path.join(SKILL, name)) as f:
                used = set(re.findall(r"`RUN (\w+)", f.read()))
            self.assertLessEqual(used, known, name)


if __name__ == "__main__":
    unittest.main()
