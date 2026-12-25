"""The project's full test run, detached so that no agent's handoff waits for it."""
import os
import signal
import subprocess
import tempfile
import time

import runstate as rs

LIMIT = 30 * 60
RUNNER = 'bash -c "$1" >"$2" 2>&1 </dev/null; echo $? >"$3.part" && mv "$3.part" "$3"'


_mine = {}      # runs this process started; others belong to an earlier waiter


def start(root, uid, cwd, command):
    os.makedirs(rs.path(root, "tests"), exist_ok=True)
    # A folder of its own: an older result must never count for a newer run.
    stem = os.path.join(tempfile.mkdtemp(prefix=uid.replace("/", "-") + "-",
                                         dir=rs.path(root, "tests")), "run")
    job = {"command": command, "log": stem + ".log", "code": stem + ".exit", "started": time.time()}
    p = subprocess.Popen(["bash", "-c", RUNNER, "bmad-run-tests", command, job["log"], job["code"]],
                         cwd=cwd, start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _mine[p.pid] = p
    job["pid"] = p.pid
    return job


def outcome(job):
    """None while it runs, then (passed, what happened)."""
    try:
        with open(job["code"]) as f:
            code = f.read().strip()
        return code == "0", "exit code " + code
    except OSError:
        pass
    if time.time() - job["started"] > LIMIT:
        stop(job)
        return False, "stopped after %d minutes" % (LIMIT // 60)
    if not _alive(job["pid"]) and not os.path.exists(job["code"]):
        return False, "the test run was killed"
    return None


def _alive(pid):
    if pid in _mine:
        return _mine[pid].poll() is None
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def stop(job):
    """End a test run this program started, with everything it started."""
    if job and not os.path.exists(job["code"]) and _alive(job["pid"]):
        try:
            os.killpg(job["pid"], signal.SIGTERM)
        except OSError:
            pass


def tail(job, lines=60):
    try:
        with open(job["log"], errors="replace") as f:
            return "".join(f.readlines()[-lines:]).strip() or "(no output)"
    except OSError:
        return "(no log)"
