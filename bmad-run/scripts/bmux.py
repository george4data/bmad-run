"""cmux access for bmad-run: surfaces, events, typing, and permission dialogs.

Verified against cmux 0.65.2 on 2026-12-25:
- `send`, `send-key` and `paste` refuse while a question or dialog is open.
  Only `answer()` uses --force, and only after it has parsed the dialog.
- `agent.hook.PermissionRequest` fires at once; `Notification` about 6 s later.
- Every hook event arrives twice (phase received, then completed), and Claude
  Code logs two Stop events per turn. Waiting always starts from a sequence
  number taken before the prompt was sent, so an old Stop cannot match.
"""
import json
import os
import re
import selectors
import subprocess
import time

HOOKS = {
    "agent.hook.UserPromptSubmit": "started",
    "agent.hook.Stop": "stopped",
    "agent.hook.PermissionRequest": "dialog",
    "agent.hook.Notification": "notice",
    "agent.hook.SessionEnd": "ended",
}


class CmuxError(RuntimeError):
    pass


def cmux(*args, stdin=None, timeout=20, check=True):
    env = dict(os.environ, CMUX_QUIET="1")
    try:
        p = subprocess.run(["cmux", *args], input=stdin, env=env, timeout=timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except FileNotFoundError:
        raise CmuxError("cmux is not on PATH")
    except subprocess.TimeoutExpired:
        raise CmuxError("cmux %s timed out" % args[0])
    if check and p.returncode != 0:
        raise CmuxError((p.stderr or p.stdout).strip() or "cmux %s failed" % args[0])
    return p.stdout


def workspace():
    ws = os.environ.get("CMUX_WORKSPACE_ID")
    if not ws:
        raise CmuxError("not running inside cmux (CMUX_WORKSPACE_ID is unset)")
    return ws


def on(surface):
    return ["--workspace", workspace(), "--surface", surface]


# --- surfaces ---------------------------------------------------------------

def surfaces():
    """uuid -> surface record, for every window."""
    tree = json.loads(cmux("--json", "--id-format", "both", "tree", "--all"))
    return {s["id"]: s
            for w in tree.get("windows", []) for k in w.get("workspaces", [])
            for p in k.get("panes", []) for s in p.get("surfaces", [])}


def _surface_id(out, patience=5):
    """UUID of the surface cmux just created. The tree lists it a moment later."""
    m = re.search(r"surface:\d+", out)
    if not m:
        raise CmuxError("cmux did not report a new surface: " + out.strip())
    end = time.monotonic() + patience
    while time.monotonic() < end:
        for sid, s in surfaces().items():
            if s.get("ref") == m.group(0):
                return sid
        time.sleep(0.1)
    cmux("close-surface", "--workspace", workspace(), "--surface", m.group(0), check=False)
    raise CmuxError("new surface %s never appeared" % m.group(0))


MIN_COLS, MIN_ROWS = 70, 14


def plan_split(panes, own, mine, orientation):
    """Where the next agent goes: (direction, surface to split) or ("tab", pane).

    The first agent splits the orchestrator's pane. Later ones split the
    largest agent pane along its longer side, so the orchestrator shrinks once.
    """
    def fits(p, axis):
        f = p["pixel_frame"]
        if axis == "right":
            return f["width"] / 2 / (p.get("cell_width_points") or 8) >= MIN_COLS
        return f["height"] / 2 / (p.get("cell_height_points") or 17) >= MIN_ROWS

    def surface_of(p, wanted):
        return next(s for s in p["surface_ids"] if s in wanted)

    agents = [p for p in panes if set(p.get("surface_ids") or []) & set(mine)]
    if not agents:
        home = next(p for p in panes if own in (p.get("surface_ids") or []))
        first = "down" if orientation == "vertical" else "right"
        for d in (first, "right" if first == "down" else "down"):
            if fits(home, d):
                return d, own
        return "tab", home["id"]
    agents.sort(key=lambda p: -p["pixel_frame"]["width"] * p["pixel_frame"]["height"])
    for p in agents:
        f = p["pixel_frame"]
        order = ("right", "down") if f["width"] >= f["height"] else ("down", "right")
        for d in order:
            if fits(p, d):
                return d, surface_of(p, mine)
    fewest = min(agents, key=lambda p: len(p["surface_ids"]))
    return "tab", fewest["id"]


def open_terminal(mine, orientation="horizontal"):
    """Open a plain terminal for an agent and return its surface UUID."""
    ws, own = workspace(), os.environ.get("CMUX_SURFACE_ID", "")
    panes = json.loads(cmux("--json", "--id-format", "both", "list-panes",
                            "--workspace", ws))["panes"]
    where, anchor = plan_split(panes, own, mine, orientation)
    if where == "tab":
        out = cmux("new-surface", "--type", "terminal", "--pane", anchor,
                   "--workspace", ws, "--focus", "false")
    else:
        out = cmux("new-split", where, "--workspace", ws, "--surface", anchor,
                   "--focus", "false")
    return _surface_id(out)


def open_beside(surface):
    """A new terminal tab in the pane that holds `surface`."""
    for w in json.loads(cmux("--json", "--id-format", "both", "tree", "--all"))["windows"]:
        for k in w["workspaces"]:
            for p in k["panes"]:
                if any(s["id"] == surface for s in p["surfaces"]):
                    return _surface_id(cmux(
                        "new-surface", "--type", "terminal", "--pane", p["id"],
                        "--workspace", workspace(), "--focus", "false"))
    raise CmuxError("surface %s is gone" % surface)


def close(surface, force=False):
    cmux("close-surface", *on(surface), *(["--force"] if force else []))


def label(surface, title):
    cmux("rename-tab", *on(surface), title, check=False)


# --- reading and typing -----------------------------------------------------

def screen(surface, lines=40):
    out = cmux("read-screen", *on(surface), "--lines", str(lines), check=False)
    return "\n".join(l.rstrip() for l in out.splitlines())


def type_line(surface, text):
    """Type a shell command. For prompts use paste()."""
    cmux("send", *on(surface), "--", text)
    cmux("send-key", *on(surface), "enter")


def paste(surface, text):
    """Submit a prompt as one block. Fails over a draft or an open dialog."""
    cmux("paste", *on(surface), "--submit", stdin=text)


def notify(title, body, surface=None):
    extra = ["--surface", surface] if surface else []
    cmux("notify", "--title", title, "--body", body, *extra, check=False)


def tty_hides_input(tty):
    """True while a program such as sudo or ssh reads a hidden line."""
    if not tty or tty == "-":
        return False
    for flag in ("-f", "-F"):
        p = subprocess.run(["stty", "-a", flag, "/dev/" + tty], text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if p.returncode == 0:
            modes = re.split(r"[\s;]+", p.stdout)
            return "-echo" in modes and "icanon" in modes
    return False


SECRET_LINE = re.compile(r"(^|[^a-z])(password|passphrase|passcode|verification code|"
                         r"one-time code|otp|pin)([^a-z:][^:]*)?:\s*$", re.I)


def asks_secret(surface, tty=None):
    if tty_hides_input(tty):
        return True
    lines = [l for l in screen(surface, 5).splitlines() if l.strip()]
    return bool(lines and SECRET_LINE.search(lines[-1]))


# --- dialogs ----------------------------------------------------------------

MARK = r"[❯›▶●>]"
NUMBERED = re.compile(r"^\s*(?P<mark>%s)?\s*(?P<n>\d+)[.)]?\s+(?:\((?P<dot>[○●])\)\s*)?(?P<text>\S.*)$" % MARK)
CHOSEN = re.compile(r"^\s*%s\s+(?P<text>\S.*)$" % MARK)
YES_NO = re.compile(r"^(yes|no|allow|deny|reject|approve|trust|cancel|exit)\b", re.I)
LASTING = re.compile(r"always|don.?t ask|do not ask|all sessions|auto mode|switch to|"
                     r"remember|for this session|this session|bypass|never ask|project$", re.I)
ONCE = re.compile(r"^(yes|yes, proceed|yes, run it|yes, allow once|allow once|allow|approve|"
                  r"approve once|yes, just this once)\s*(\([a-z]\))?$", re.I)
NO = re.compile(r"^(no|deny|reject|cancel)\b", re.I)


# "Approve only if you trust it" also appears in ordinary command warnings.
TRUST_QUESTION = re.compile(r"trust (this|the) (folder|directory|workspace|project|files)|"
                            r"do you trust", re.I)
BORDER = re.compile(r"^\s*[╭┌]?[─━═]{20,}")


def _dialog_body(lines, first):
    """Everything between the dialog's top border and its options.

    The whole command must be here: it is what the danger check reads.
    """
    top = max(0, first - 25)
    for i in range(first - 1, max(-1, first - 80), -1):
        if BORDER.match(lines[i]):
            top = i + 1
            break
    return [l.strip() for l in lines[top:first]
            if l.strip() and not re.match(r"^[\s─╌━═╭╮╰╯-]+$", l)]


def parse_dialog(text):
    """The dialog at the bottom of a screen, or None.

    Needs a block of adjacent options with exactly one selected, so an answer
    that merely mentions "Always allow" is not mistaken for a question.
    """
    lines = [re.sub(r"[│┃|]", " ", l).rstrip() for l in text.splitlines()]
    blocks, block = [], []
    for i, line in enumerate(lines):
        m = NUMBERED.match(line)
        if m:
            option = {"text": m.group("text").strip(), "col": m.start("text"),
                      "selected": bool(m.group("mark")) or m.group("dot") == "●"}
        else:
            c = CHOSEN.match(line)
            body = c.group("text") if c else line.strip()
            option = ({"text": body, "selected": bool(c)}
                      if YES_NO.match(body) and len(body) < 90 else None)
        indent = len(line) - len(line.lstrip())
        if not option and block and line.strip() and indent >= block[-1][1].get("col", 999):
            block[-1][1]["text"] += " " + line.strip()  # a long option wrapped
            continue
        if option:
            block.append((i, option))
        elif block:
            blocks.append(block)
            block = []
    if block:
        blocks.append(block)
    for block in reversed(blocks):
        options = [o for _, o in block]
        if len(options) < 2 or sum(o["selected"] for o in options) != 1:
            continue
        if not any(YES_NO.match(o["text"]) for o in options):
            continue
        # A dialog sits at the bottom: only hints may follow it.
        if sum(1 for l in lines[block[-1][0] + 1:] if l.strip()) > 4:
            continue
        body = _dialog_body(lines, block[0][0])
        question = "\n".join(body)
        trust = any(re.search(r"\btrust\b", o["text"], re.I) for o in options) \
            or TRUST_QUESTION.search(question)
        kind = "trust" if trust else "permission"
        return {"kind": kind, "question": question, "options": options}
    return None


def pick(dialog, answer):
    """Index of the option for "once" or "deny". Raises if it is not certain."""
    options = dialog["options"]
    if answer == "deny":
        hits = [i for i, o in enumerate(options) if NO.match(o["text"])]
    else:
        hits = [i for i, o in enumerate(options)
                if ONCE.match(o["text"]) and not LASTING.search(o["text"])]
    if len(hits) != 1:
        raise CmuxError("cannot tell which option means %r: %s"
                        % (answer, " / ".join(o["text"] for o in options)))
    return hits[0]


def read_dialog(surface):
    return parse_dialog(screen(surface, 100))


def answer(surface, choice, settle=0.4):
    """Answer the open permission dialog once, or deny it.

    Moves the highlight with arrow keys and re-reads the screen before Enter,
    so option numbering, which differs between CLIs, never matters.
    """
    before = read_dialog(surface)
    if not before:
        raise CmuxError("no dialog is open")
    if before["kind"] == "trust":
        raise CmuxError("this is a folder-trust question; only the human answers it")
    target = pick(before, choice)
    current = next(i for i, o in enumerate(before["options"]) if o["selected"])
    key = "down" if target > current else "up"
    for _ in range(abs(target - current)):
        cmux("send-key", *on(surface), "--force", key)
        time.sleep(0.1)
    time.sleep(settle)
    now = read_dialog(surface)
    tail = lambda d: d["question"].splitlines()[-5:]
    if (not now or tail(now) != tail(before)
            or [o["text"] for o in now["options"]] != [o["text"] for o in before["options"]]
            or not now["options"][target]["selected"]):
        raise CmuxError("the dialog changed while answering; nothing was confirmed")
    cmux("send-key", *on(surface), "--force", "enter")
    return before["options"][target]["text"]


# --- events -----------------------------------------------------------------

def latest_seq():
    snap = json.loads(cmux("events", "--snapshot", "--category", "agent").splitlines()[0])
    return int(snap["resume"]["latest_seq"])


class Events:
    """One stream of agent events for all surfaces, with its own clock.

    The deadline never depends on heartbeats, and a closed stream reconnects
    from the last sequence seen.
    """

    def __init__(self, after):
        self.seq = after
        self.proc = None
        self.buf = b""
        self.sel = None

    def _open(self):
        self.proc = subprocess.Popen(
            ["cmux", "events", "--category", "agent", "--after", str(self.seq),
             "--no-ack", "--no-heartbeat"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        os.set_blocking(self.proc.stdout.fileno(), False)
        self.sel = selectors.DefaultSelector()
        self.sel.register(self.proc.stdout, selectors.EVENT_READ)
        self.buf = b""

    def read(self, seconds):
        """Events that arrive within `seconds`, as soon as there are any."""
        end = time.monotonic() + seconds
        while True:
            if self.proc is None:
                self._open()
            left = end - time.monotonic()
            ready = self.sel.select(max(0, left))
            if ready:
                chunk = os.read(self.proc.stdout.fileno(), 65536)
                if not chunk:
                    self.close()
                    if time.monotonic() >= end:
                        return []
                    time.sleep(min(0.5, max(0, end - time.monotonic())))
                    continue
                self.buf += chunk
                *lines, self.buf = self.buf.split(b"\n")
                found = [e for e in map(self._parse, lines) if e]
                if found:
                    return found
            if time.monotonic() >= end:
                return []

    def _parse(self, line):
        try:
            e = json.loads(line)
        except ValueError:
            return None
        if "seq" in e:
            self.seq = max(self.seq, int(e["seq"]))
        payload = e.get("payload") or {}
        if payload.get("phase") == "completed" or e.get("name") not in HOOKS:
            return None
        return {"seq": e.get("seq"), "kind": HOOKS[e["name"]],
                "surface": e.get("surface_id"), "tool": payload.get("tool_name"),
                "source": e.get("source")}

    def close(self):
        if self.sel:
            self.sel.close()
        if self.proc:
            self.proc.kill()
            self.proc.wait()
            self.proc.stdout.close()
        self.proc = self.sel = None
