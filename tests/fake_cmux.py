#!/usr/bin/env python3
"""A stand-in for cmux. State lives in $FAKE_CMUX: screen, seq, calls, events."""
import json
import os
import sys
import time

D = os.environ["FAKE_CMUX"]
args = [a for a in sys.argv[1:]]


def read(name, default=""):
    try:
        with open(os.path.join(D, name)) as f:
            return f.read()
    except FileNotFoundError:
        return default


def put(name, text, mode="w"):
    with open(os.path.join(D, name), mode) as f:
        f.write(text)


verb = next((a for a in args if a in (
    "tree", "events", "read-screen", "send", "send-key", "paste", "close-surface",
    "agent", "new-split", "new-surface", "list-panes", "rename-tab", "notify")), "")
stdin = sys.stdin.read() if verb == "paste" else ""
if verb not in ("tree", "events", "read-screen"):
    put("calls", json.dumps(args + ([stdin] if stdin else [])) + "\n", "a")
if verb == "tree":
    ids = read("surfaces", "S1").split()
    print(json.dumps({"windows": [{"workspaces": [{"panes": [
        {"id": "P1", "surfaces": [{"id": i, "ref": "surface:%s" % i[1:]} for i in ids]}]}]}]}))
elif verb == "events" and "--snapshot" in args:
    print(json.dumps({"resume": {"latest_seq": int(read("seq", "100"))}}))
elif verb == "events":
    after = int(args[args.index("--after") + 1])
    sent = 0
    while True:
        lines = read("events").splitlines()
        for l in lines[sent:]:
            if json.loads(l)["seq"] > after:
                print(l, flush=True)
        sent = len(lines)
        time.sleep(0.05)
elif verb == "read-screen":
    print(read("screen"))
elif verb == "paste" and not os.path.exists(os.path.join(D, "deaf")):
    seq = int(read("seq", "100")) + 1
    put("seq", str(seq))
    put("events", json.dumps({"seq": seq, "name": "agent.hook.UserPromptSubmit", "surface_id": "S1",
                              "payload": {"phase": "received"}}) + "\n", "a")
elif verb == "send-key" and args[-1] in ("up", "down"):
    lines = read("screen").split("\n")
    at = next(i for i, l in enumerate(lines) if l.startswith(" ❯ "))
    to = at + (1 if args[-1] == "down" else -1)
    lines[at] = "   " + lines[at][3:]
    lines[to] = " ❯ " + lines[to][3:]
    put("screen", "\n".join(lines))
elif verb == "new-surface":
    put("surfaces", read("surfaces", "S1") + " S9")
    print("OK surface:9 pane:1 workspace:1")
