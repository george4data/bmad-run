"""The BMAD 6 adapter. Set BMAD_SRC to a BMAD checkout to use its real scripts."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "bmad-run", "scripts"))
sys.dont_write_bytecode = True
import common  # noqa: E402
import method  # noqa: E402
import runstate as rs  # noqa: E402

SRC = os.environ.get("BMAD_SRC")
SPRINT = """# comment that must survive
project: x
development_status:
  epic-1: backlog
  1-1-add-item: backlog
  1-2-remove-item: backlog  # note
  epic-1-retrospective: optional
"""


class Project:
    """An empty BMAD 6 project in a temporary folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        subprocess.run(["git", "init", "-q", self.root], check=True)
        self.write("_bmad/_config/manifest.yaml",
                   "installation:\n  version: 6.12.4\n  installDate: x\nmodules: []\n")

    def write(self, name, text):
        path = os.path.join(self.root, name)
        rs.write(path, text)
        return path

    def read(self, name):
        with open(os.path.join(self.root, name)) as f:
            return f.read()

    def sprint(self, text=SPRINT):
        self.write("_bmad-output/implementation-artifacts/sprint-status.yaml", text)

    def turn(self, unit, check="build"):
        with rs.edit(self.root) as s:
            s["units"].setdefault(unit, {"id": unit})
        return {"unit": unit, "check": check, "sent": time.time() - 1, "cwd": self.root}


class Adapter(Project, unittest.TestCase):
    def test_versions(self):
        self.assertEqual(method.check(self.root)[0][0], "ok")
        self.write("_bmad/_config/manifest.yaml", "installation:\n  version: 6.9.1\n")
        self.assertIn("too old", method.check(self.root)[0][1])
        self.write("_bmad/method/scripts/tickets.py", "")
        self.assertIn("v7 branch", method.check(self.root)[0][1])
        shutil.rmtree(os.path.join(self.root, "_bmad"))
        self.assertEqual(method.check(self.root)[0][0], "FAIL")

    def test_sprint_stories_and_status(self):
        self.sprint()
        s = rs.load(self.root)
        self.assertEqual([u["id"] for u in method.units(self.root, s)],
                         ["1-1-add-item", "1-2-remove-item"])
        method.mark_started(self.root, "1-1-add-item")
        text = self.read("_bmad-output/implementation-artifacts/sprint-status.yaml")
        self.assertIn("  epic-1: in-progress\n  1-1-add-item: in-progress\n", text)
        self.assertIn("# comment that must survive", text)
        self.assertEqual(method.closing(self.root, s), [])
        self.assertEqual([(x["id"], x["done"], x["after"]) for x in method.stories(self.root)],
                         [("1-1-add-item", False, []), ("1-2-remove-item", False, [])])
        for uid in ("1-1-add-item", "1-2-remove-item"):
            method.mark_done(self.root, uid, {})
        self.assertEqual(method.units(self.root, s), [])
        self.assertIn("epic 1", method.closing(self.root, s)[0]["why"])

    def test_build_result_follows_the_spec_status(self):
        turn = self.turn("1-1-add-item")
        spec = "_bmad-output/implementation-artifacts/spec-1-1-add-item.md"
        self.assertIsNone(method.build_result(self.root, turn))
        self.write(spec, "---\nstatus: in-review\n---\n")
        self.assertIsNone(method.build_result(self.root, turn))
        path = self.write(spec, "---\nstatus: done # end\n---\n")
        self.assertEqual(method.build_result(self.root, turn)["state"], "done")
        self.assertEqual(rs.load(self.root)["units"]["1-1-add-item"]["spec"], path)
        self.write(spec, "---\nstatus: 'blocked'\n---\nBlocking condition: no subagents\n")
        got = method.build_result(self.root, turn)
        self.assertEqual((got["state"], got["summary"]), ("blocked", "Blocking condition: no subagents"))
        method.reset(self.root, "1-1-add-item", {"attempts": 1})
        self.assertFalse(os.path.exists(path))

    def test_old_spec_does_not_count(self):
        path = self.write("_bmad-output/implementation-artifacts/spec-1-1-add-item.md",
                          "---\nstatus: done\n---\n")
        os.utime(path, (1, 1))
        self.assertIsNone(method.build_result(self.root, self.turn("1-1-add-item")))

    def test_plan_checkpoint_accepts_ready_for_dev(self):
        self.write("_bmad-output/implementation-artifacts/spec-1-1-add-item.md",
                   "---\nstatus: ready-for-dev\n---\n")
        self.assertEqual(method.build_result(self.root, self.turn("1-1-add-item", "plan"))["state"], "done")
        self.assertIsNone(method.build_result(self.root, self.turn("1-1-add-item")))

    def test_prompts_name_the_skill_for_each_cli(self):
        self.write("_bmad-output/planning-artifacts/epics.md", "## Epic 1: x")
        u = {"id": "1-1-add-item", "title": "add item"}
        for engine, prefix in (("claude", "/"), ("codex", "$")):
            text = method.build_prompt(self.root, u["id"], u, engine, "plan")
            self.assertTrue(text.startswith(prefix + "bmad-build-auto Story 1-1 (add item)"))
            self.assertIn("Halt after planning.", text)

    def test_review_override_is_written_once(self):
        team = {"roles": {"dev": {"engine": "claude"}, "reviewer": {"engine": "codex"}}}
        rs.write(rs.path(self.root, "team.json"), rs.json.dumps(team))
        self.assertTrue(method.setup(self.root))
        self.assertEqual(method.setup(self.root), [])


@unittest.skipUnless(SRC, "BMAD_SRC is not set")
class RealScripts(Project, unittest.TestCase):
    """The same adapter against BMAD's own files."""

    def setUp(self):
        super().setUp()
        shutil.copytree(os.path.join(SRC, "src/scripts"), os.path.join(self.root, "_bmad/scripts"))
        self.write("_bmad/config.toml", '[core]\noutput_folder = "{project-root}/docs"\n[modules.bmm]\n'
                   'planning_artifacts = "{project-root}/docs/plan"\n'
                   'implementation_artifacts = "{project-root}/docs/build"\n')

    def skill(self, name):
        for base, _, files in os.walk(os.path.join(SRC, "src")):
            if os.path.basename(base) == name and "SKILL.md" in files:
                return base

    def test_every_skill_exists(self):
        names = set(method.SKILL_OF.values()) | {n for g in method.SKILLS.values() for n in g}
        for name in names | {"bmad-retrospective", "bmad-correct-course", "bmad-qa-generate-e2e-tests"}:
            self.assertTrue(self.skill(name), name)

    def test_real_sprint_file(self):
        epics = self.write("docs/plan/epics.md", "## Epic 1: Cart\n### Story 1.1: Add item\nx\n")
        script = os.path.join(self.skill("bmad-sprint-planning"), "scripts/sprint_plan.py")
        status = os.path.join(self.root, "docs/build/sprint-status.yaml")
        os.makedirs(os.path.dirname(status))
        common.uv(self.root, script, "generate", "--epic-file", epics, "--status-file", status,
                  "--stories-dir", os.path.dirname(status), "--project", "x", "--date", "12-25-2026 09:00")
        self.assertEqual([u["id"] for u in method.units(self.root, rs.load(self.root))], ["1-1-add-item"])
        method.mark_done(self.root, "1-1-add-item", {})
        report = common.uv(self.root, script, "validate", "--status-file", status)
        self.assertTrue(report.get("ok"), report)

    def test_override_leaves_two_builder_checks(self):
        team = {"roles": {"dev": {"engine": "claude"}, "reviewer": {"engine": "codex"}}}
        rs.write(rs.path(self.root, "team.json"), rs.json.dumps(team))
        method.setup(self.root)
        merged = common.uv(self.root, "_bmad/scripts/resolve_customization.py", "--skill",
                           self.skill("bmad-build-auto"), "--project-root", self.root, "--key", "workflow")
        layers = (merged.get("workflow") or merged)["review_layers"]
        self.assertEqual([l["id"] for l in layers if l["instruction"].strip()],
                         ["verification-gap", "intent-alignment"])

    def test_spec_story_list(self):
        self.write("docs/specs/spec-cart/SPEC.md", "# s")
        self.write("docs/specs/spec-cart/stories.yaml",
                   '- id: "1"\n  title: Add\n  description: d\n  spec_checkpoint: true\n'
                   '  invoke_dev_with: >-\n    Use the queue.\n- id: "2"\n  title: Remove\n  description: d\n')
        self.write("docs/specs/spec-cart/stories/2-remove.md", "---\nstatus: done\n---\n")
        s = rs.load(self.root)
        self.assertEqual(method.phases(self.root, s), [])
        units = method.units(self.root, s)
        self.assertEqual([(u["id"], u["spec_checkpoint"]) for u in units], [("spec-cart/1", True)])
        self.assertIn("Use the queue.", method.build_prompt(self.root, units[0]["id"], units[0], "claude", "build"))


if __name__ == "__main__":
    unittest.main()
