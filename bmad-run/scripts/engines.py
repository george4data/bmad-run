"""The four CLIs a role can run on: launch line, login state, and model names.

team.json names a model tier (strong, standard, fast) or an exact model.
Tiers are looked up in the CLI's own live list, so a retired model cannot
linger in a config file.
"""
import json
import os
import re
import shlex
import shutil
import subprocess

ENGINES = ("claude", "codex", "grok", "agy")
VENDOR = {"claude": "anthropic", "codex": "openai", "grok": "xai", "agy": "google"}
TIERS = ("strong", "standard", "fast")
EFFORTS = {
    "claude": ("low", "medium", "high", "xhigh", "max"),
    "codex": ("low", "medium", "high", "xhigh", "max", "ultra"),
    "grok": ("low", "medium", "high", "xhigh"),
    "agy": ("low", "medium", "high", "xhigh", "max"),
}
CLAUDE_TIER = {"strong": "opus", "standard": "sonnet", "fast": "haiku"}
# Never launched by bmad-run, whatever team.json says.
HEADLESS = {"claude": {"-p", "--print"}, "agy": {"-p", "--print", "--prompt"},
            "grok": {"-p", "--print", "--single"}, "codex": {"exec", "e"}}
CODEX_BYPASS = "--dangerously-bypass-approvals-and-sandbox"

_cache = {}


def _run(*cmd, timeout=20):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL, text=True, timeout=timeout)
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def installed(engine):
    return shutil.which(engine) is not None


def status(engine):
    """"ready", "missing" or "logged-out"."""
    if ("status", engine) not in _cache:
        _cache["status", engine] = _status(engine)
    return _cache["status", engine]


def _status(engine):
    if not installed(engine):
        return "missing"
    if engine == "claude":
        code, out = _run("claude", "auth", "status")
        try:
            return "ready" if json.loads(out).get("loggedIn") else "logged-out"
        except ValueError:
            return "ready" if code == 0 else "logged-out"
    if engine == "codex":
        code, out = _run("codex", "login", "status")
        return "ready" if code == 0 and "not logged in" not in out.lower() else "logged-out"
    if engine == "grok":
        _, out = _run("grok", "models")
        return "logged-out" if "not authenticated" in out.lower() or not out else "ready"
    return "ready" if models("agy") else "logged-out"


def models(engine):
    """Live model names, best first where the CLI says so. Empty if unknown."""
    if ("models", engine) in _cache:
        return _cache["models", engine]
    found = []
    if engine == "codex":
        _, out = _run("codex", "debug", "models", "--bundled")
        try:
            found = [m["slug"] for m in json.loads(out[out.index("{"):])["models"]
                     if m.get("visibility") != "hide"]
        except (ValueError, KeyError):
            pass
    elif engine == "grok":
        _, out = _run("grok", "models")
        found = re.findall(r"^\s*[*-]\s+(grok-[\w.-]+)", out, re.M)
    elif engine == "agy":
        _, out = _run("agy", "models")
        found = [l.split()[0] for l in out.splitlines()
                 if re.match(r"^[a-z][\w.]*-[\w.-]+(\s|$)", l)]
    _cache["models", engine] = found
    return found


def resolve(engine, model, effort):
    """(model or "", effort or "", problem or None) as they will be launched."""
    problem = None
    effort = (effort or "").lower()
    if effort and effort not in EFFORTS[engine]:
        ranked = ("low", "medium", "high", "xhigh", "max", "ultra")
        lower = [e for e in EFFORTS[engine]
                 if effort in ranked and ranked.index(e) < ranked.index(effort)]
        problem = "%s has no effort %r" % (engine, effort)
        effort = lower[-1] if lower else ""
    model = model or "strong"
    if engine == "claude":
        return CLAUDE_TIER.get(model, model), effort, problem
    live = models(engine)
    if model in TIERS:
        # Strong and standard use the CLI's default model; effort sets the depth.
        # Fast takes a model the vendor names as small, or else just lowers effort.
        name = ""
        if model == "fast":
            small = [m for m in live if {"luna", "mini", "flash", "lite"} & set(m.split("-"))]
            name = small[0] if small else ""
            effort = effort or "low"
        if engine == "agy" and name:
            name = _agy_slug(name, effort, live)
        return name, effort, problem
    if engine == "agy":
        model = _agy_slug(model, effort, live)
    if live and model not in live:
        problem = "%s does not list model %r" % (engine, model)
    return model, effort, problem


def _agy_slug(model, effort, live):
    base = re.sub(r"-(low|medium|high|xhigh|max)$", "", model)
    for candidate in ("%s-%s" % (base, effort), model):
        if candidate in live:
            return candidate
    return model


def check_flags(engine, flags):
    for f in flags or []:
        if f in HEADLESS[engine]:
            raise ValueError("%s %s is headless; bmad-run only starts visible sessions" % (engine, f))
        if f == CODEX_BYPASS:
            raise ValueError("bmad-run never uses %s" % f)


def command(engine, model="", effort="", flags=(), reviewer=False):
    """The shell line that starts an interactive session."""
    check_flags(engine, flags)
    model, effort, _ = resolve(engine, model, effort)
    parts = [engine]
    if engine == "codex":
        parts.append("--no-alt-screen")
    if model:
        parts += ["--model", model]
    if effort:
        parts += (["-c", 'model_reasoning_effort="%s"' % effort] if engine == "codex"
                  else ["--effort", effort])
    if engine == "codex" and "--sandbox" not in (flags or []):
        # A reviewer needs to write its diff and report files, so it gets the
        # workspace too. bmad-run checks afterwards that it left the code alone.
        parts += ["--sandbox", "workspace-write", "--ask-for-approval", "on-request"]
    parts += list(flags or [])
    line = " ".join(shlex.quote(p) for p in parts)
    if engine == "grok":
        # Grok otherwise highlights "always allow on all sessions".
        line = "GROK_DEFAULT_SELECTED_PERMISSION=allow_once " + line
    return line


def skill(engine, name):
    """How a prompt names a BMAD skill for this CLI."""
    return ("$" if engine == "codex" else "/") + name


def skill_dirs(engine):
    home = os.path.expanduser("~")
    shared = [".agents/skills", os.path.join(home, ".agents/skills")]
    return {
        "claude": [".claude/skills", os.path.join(home, ".claude/skills")],
        "codex": shared + [os.path.join(home, ".codex/skills")],
        "grok": shared + [".claude/skills", os.path.join(home, ".grok/skills")],
        "agy": shared + [os.path.join(home, ".gemini/antigravity-cli/skills")],
    }[engine]


def has_skill(engine, name, root):
    return any(os.path.isfile(os.path.join(root, d, name, "SKILL.md"))
               for d in skill_dirs(engine))


QUOTA = re.compile(r"usage limit|rate limit(ed)? reached|limit reached|out of (credits|quota)|"
                   r"quota exceeded|insufficient credits", re.I)


def out_of_quota(text):
    """Only the last lines count: an older mention is not the current state."""
    tail = [l for l in text.splitlines() if l.strip()][-8:]
    return bool(QUOTA.search("\n".join(tail)))
