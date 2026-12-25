"""Files under .bmad/: run state, team, replies, and the git exclude rule."""
import contextlib
import fcntl
import json
import os
import subprocess
import tempfile
import time

OURS = (".bmad/", ".codex/hooks.json", ".codex/rules/bmad-run.rules", ".grok/hooks/bmad-run-pretooluse.json",
        ".claude/settings.local.json")


def find_root(start=None):
    """The project root: the nearest folder with .bmad or _bmad, else git's."""
    here = os.path.abspath(start or os.getcwd())
    d = here
    while True:
        if os.path.isdir(os.path.join(d, ".bmad")) or os.path.isdir(os.path.join(d, "_bmad")):
            return d
        if os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)
    return git(here, "rev-parse", "--show-toplevel") or here


def git(root, *args):
    p = subprocess.run(["git", "-C", root, *args], text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return p.stdout.strip() if p.returncode == 0 else ""


def path(root, *parts):
    return os.path.join(root, ".bmad", *parts)


def write(target, text):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target))
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, target)


def _load(root):
    try:
        with open(path(root, "run.json")) as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    for key in ("agents", "turns", "phases", "units", "notes", "spent"):
        data.setdefault(key, {})
    data.setdefault("mode", "supervised")
    data.setdefault("layout", "horizontal")
    data.setdefault("next_turn", 1)
    return data


def load(root):
    return _load(root)


@contextlib.contextmanager
def edit(root):
    """Load, change and save the state while holding a lock."""
    os.makedirs(path(root), exist_ok=True)
    with open(path(root, "run.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = _load(root)
        yield data
        write(path(root, "run.json"), json.dumps(data, indent=1) + "\n")


@contextlib.contextmanager
def only_waiter(root):
    os.makedirs(path(root), exist_ok=True)
    with open(path(root, "wait.lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("a waiter is already running; it covers every agent")
        yield


@contextlib.contextmanager
def one_at_a_time(root):
    """`start` from the waiter and from the coordinator must not overlap."""
    os.makedirs(path(root), exist_ok=True)
    with open(path(root, "start.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def team(root):
    try:
        with open(path(root, "team.json")) as f:
            return json.load(f)
    except FileNotFoundError:
        raise RuntimeError("no .bmad/team.json; run `init` first")


def log(root, name, **fields):
    os.makedirs(path(root), exist_ok=True)
    fields["at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    with open(path(root, name), "a") as f:
        f.write(json.dumps(fields) + "\n")


def exclude_run_files(root):
    """Keep run files out of git status. BMAD's builder needs a clean tree."""
    target = git(root, "rev-parse", "--git-path", "info/exclude")
    if not target:
        return []
    target = os.path.join(root, target)
    try:
        with open(target) as f:
            have = f.read()
    except FileNotFoundError:
        have = ""
    missing = [p for p in OURS if p not in have.splitlines()]
    if missing:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "a") as f:
            f.write(("" if have.endswith("\n") or not have else "\n")
                    + "# bmad-run\n" + "\n".join(missing) + "\n")
    return missing


def code_fingerprint(root, outputs=("_bmad-output",)):
    """Changes when tracked code, HEAD, or the set of untracked files changes."""
    skip = [":(exclude)" + o for o in outputs] + [":(exclude).bmad"]
    return "\n".join((git(root, "rev-parse", "HEAD"),
                      git(root, "status", "--porcelain", "--", ".", *skip),
                      git(root, "diff", "HEAD", "--", ".", *skip)))


def dirty(root, skip=()):
    """Changed or untracked paths, ignoring those under `skip`."""
    p = subprocess.run(["git", "-C", root, "status", "--porcelain", "-z", "-uall", "--no-renames"],
                       text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    paths = [e[3:] for e in p.stdout.split("\0") if e]
    return [f for f in paths if not any(f == d or f.startswith(d.rstrip("/") + "/") for d in skip)]


def commit(root, folder, message):
    """Commit only what changed under `folder`. True if there was anything."""
    if not git(root, "status", "--porcelain", "--", folder):
        return False
    for args in (("add", "--", folder), ("commit", "-q", "-m", message, "--", folder)):
        p = subprocess.run(["git", "-C", root, *args], text=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if p.returncode:
            raise RuntimeError("git %s failed: %s" % (args[0], p.stderr.strip()[-300:]))
    return True
