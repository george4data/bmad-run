"""The detached test run."""
import os
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "bmad-run", "scripts"))
sys.dont_write_bytecode = True
import checks  # noqa: E402


class Checks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def run_(self, command):
        return checks.start(self.root, "1/2", self.root, command)

    def end(self, job):
        for _ in range(300):
            out = checks.outcome(job)
            if out:
                return out
            time.sleep(0.02)
        self.fail("no outcome")

    def test_result_and_log(self):
        self.assertEqual(self.end(self.run_("true"))[0], True)
        job = self.run_("echo 'it broke'; exit 3")
        self.assertEqual(self.end(job), (False, "exit code 3"))
        self.assertEqual(checks.tail(job), "it broke")

    def test_an_old_result_never_counts_for_a_new_run(self):
        self.end(self.run_("true"))
        self.assertIsNone(checks.outcome(self.run_("sleep 0.3")))

    def test_stop_ends_everything_it_started(self):
        job = self.run_("sleep 77.125 & sleep 77.125")
        self.assertIsNone(checks.outcome(job))
        time.sleep(0.2)
        checks.stop(job)
        self.assertFalse(self.end(job)[0])
        left = subprocess.run(["pgrep", "-g", str(job["pid"])], stdout=subprocess.PIPE).stdout
        self.assertEqual(left, b"")

    def test_too_long(self):
        job = self.run_("sleep 60")
        job["started"] -= checks.LIMIT + 1
        self.assertIn("stopped after", checks.outcome(job)[1])


if __name__ == "__main__":
    unittest.main()
