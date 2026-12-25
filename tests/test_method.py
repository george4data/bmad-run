"""The BMAD 7 adapter. Set BMAD_SRC to a BMAD checkout to use its real scripts."""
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
HOME = "_bmad-output/initiative-shop"
EPIC = HOME + "/tickets/epic-cart"
FILES = {
    "_bmad/config.toml": '[core]\noutput_folder = "{project-root}/_bmad-output"\n'
                         'active_initiative = "initiative-shop"\n',
    HOME + "/initiative-shop.md": '---\ntype: initiative\ntitle: "Shop"\n---\n# Shop\n',
    HOME + "/tickets/tickets.toml": 'next_id = 2\n[[epic]]\nid = 1\nslug = "epic-cart"\n'
                                    'title = "Cart"\ndescription = "d"\n',
    EPIC + "/epic-cart.md": '---\ntype: epic\ntitle: "Cart"\nparent: initiative-shop\n---\n# Cart\n'
                            '## Requirements\n- E01-REQ-01: x\n',
    EPIC + "/tickets/tickets.toml": """next_id = 5
[[entry]]
id = 1
type = "story"
title = "Add item"
description = "d"
[[entry]]
id = 2
type = "story"
title = "Remove item"
description = "d"
after = [1]
done_checkpoint = true
[[entry]]
id = 3
type = "story"
title = "Pay"
description = "d"
risk = "high"
plan_checkpoint = true
[[entry]]
id = 4
type = "story"
title = "Totals"
description = "d"
refine = true
""",
}


class Project:
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        subprocess.run(["git", "init", "-q", self.root], check=True)

    def write(self, name, text):
        path = os.path.join(self.root, name)
        rs.write(path, text)
        return path


class Adapter(Project, unittest.TestCase):
    def test_a_v6_project_is_left_alone(self):
        self.write("_bmad/_config/manifest.yaml", "installation:\n  version: 6.12.4\n")
        level, text = method.check(self.root)[0]
        self.assertEqual(level, "FAIL")
        self.assertIn("/bmad migrate", text)

    def test_missing_bmad(self):
        self.assertIn("not installed", method.check(self.root)[0][1])

    def test_builder_contract(self):
        text = method.build_prompt(self.root, "1.1", {"id": "1.1"}, "claude", "plan")
        for part in ("/bmad-agent-dev auto", "ticket 1.1", "workflow.interactive=false",
                     "workflow.review=none", "workflow.commit=local", "Halt after planning."):
            self.assertIn(part, text)

    def test_reviewer_also_checks_requirements(self):
        u = {"id": "1.1", "title": "t", "base": "abc", "result_file": "/r.md"}
        text = method.review_prompt(self.root, "1.1", u, "codex", False)
        self.assertIn("each requirement", text)
        self.assertIn("/r.md", text)


@unittest.skipUnless(SRC, "BMAD_SRC is not set")
class RealScripts(Project, unittest.TestCase):
    def setUp(self):
        super().setUp()
        skills = os.path.join(SRC, "skills")
        shutil.copytree(os.path.join(skills, "core-tools/bmad/scripts"),
                        os.path.join(self.root, "_bmad/scripts"))
        shutil.copytree(os.path.join(skills, "method/bmod-method/scripts"),
                        os.path.join(self.root, "_bmad/method/scripts"))
        for name, text in FILES.items():
            self.write(name, text)

    def turn(self, uid, check="build"):
        with rs.edit(self.root) as s:
            s["units"].setdefault(uid, {"id": uid})
        return {"unit": uid, "check": check, "sent": time.time() - 1, "cwd": self.root}

    def test_check(self):
        self.assertNotIn("FAIL", [level for level, _ in method.check(self.root)])

    def test_every_skill_exists(self):
        names = set(method.SKILL_OF.values()) | {n for g in method.SKILLS.values() for n in g}
        have = {os.path.basename(b) for b, _, f in os.walk(os.path.join(SRC, "skills")) if "SKILL.md" in f}
        self.assertLessEqual(names | {"bmad-retrospective", "bmad-project-context", "bmad"}, have)

    def test_ready_stories_and_their_gates(self):
        units = method.units(self.root, rs.load(self.root))
        self.assertEqual([(u["id"], u["spec_checkpoint"], u["done_checkpoint"]) for u in units],
                         [("1.1", False, False), ("1.3", True, True)])

    def test_schedule_gets_bmads_own_order(self):
        self.write(HOME + "/tickets/tickets.toml", FILES[HOME + "/tickets/tickets.toml"].replace(
            "next_id = 2", "next_id = 3") + '[[epic]]\nid = 2\nslug = "epic-pay"\ntitle = "Pay"\n'
            'description = "d"\nafter = [{ epic = "epic-cart", needs = "a cart" }]\n')
        pay = HOME + "/tickets/epic-pay"
        self.write(pay + "/epic-pay.md", '---\ntype: epic\ntitle: "Pay"\nparent: initiative-shop\n'
                   'after: [epic-cart]\n---\n# Pay\n## Requirements\n- E02-REQ-01: x\n')
        entry = '[[entry]]\nid = %d\ntype = "story"\ntitle = "t"\ndescription = "d"\n%s'
        self.write(pay + "/tickets/tickets.toml", "next_id = 3\n" + entry % (1, "")
                   + entry % (2, 'after = [1, "1.2"]\n'))
        got = {x["id"]: x["after"] for x in method.stories(self.root)}
        cart = ["1.1", "1.2", "1.3", "1.4"]
        self.assertEqual((got["1.1"], got["1.2"], got["2.1"]), ([], ["1.1"], cart))
        self.assertEqual(sorted(got["2.2"]), cart + ["2.1"])

    def test_ticket_from_build_to_done(self):
        turn = self.turn("1.1")
        self.assertIsNone(method.build_result(self.root, turn))
        method.tickets(self.root, "mark", "1.1", "in-progress", "--baseline", "abc")
        self.assertIsNone(method.build_result(self.root, turn))
        method.tickets(self.root, "mark", "1.1", "built")
        self.assertEqual(method.build_result(self.root, turn)["state"], "done")
        method.mark_done(self.root, "1.1", {})
        self.assertIn("1.2", [u["id"] for u in method.units(self.root, rs.load(self.root))])

    def test_blocked_ticket_can_be_tried_again(self):
        turn = self.turn("1.1")
        method.tickets(self.root, "mark", "1.1", "blocked", "--blocked", "no database")
        self.assertEqual(method.build_result(self.root, turn)["summary"], "no database")
        method.reset(self.root, "1.1", {})
        self.assertNotIn("1.1", [t["ref"] for t in method.tickets(self.root, "next")["blocked"]])

    def test_unrefined_stories_are_named_at_the_end(self):
        self.assertIn("1.4", method.closing(self.root, rs.load(self.root))[0]["why"])


if __name__ == "__main__":
    unittest.main()
