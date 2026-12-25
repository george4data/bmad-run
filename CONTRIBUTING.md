# Contributing to bmad-run

## Branches

`v6` and `v7` share everything except the BMAD adapter. On each branch these
files differ, and nothing else should:

- `bmad-run/scripts/method.py`: phases, stories, results and status
- `bmad-run/references/method.md`: what the coordinator must know about them
- `tests/test_method.py`

Make a shared change on one branch and bring it to the other with
`git cherry-pick`.

## Layout

| File in `bmad-run/scripts/` | Job |
|---|---|
| `bmad_run.py` | Commands, preflight, first setup |
| `stories.py` | What happens next: phases, then build, review, fix, escalate |
| `turns.py` | One prompt to one agent, the waiter, results, permission answers |
| `bmux.py` | Every cmux call: panes, typing, dialogs, events |
| `engines.py` | The four CLIs: launch line, sign-in, live model lists |
| `common.py` | Prompts and helpers both adapters use |
| `runstate.py` | `.bmad/` files, locking, git helpers |
| `approve_cmux_loops.py` | Hook that approves only bmad-run's own commands |
| `setup_project_hooks.sh` | Writes the permission rules into a project |

## Tests

```bash
bash tests/run.sh
```

It takes about ten seconds and needs no cmux, network or signed-in CLI. Set
`BMAD_SRC` to a checkout of BMAD to also test against its real scripts.

After a change to `bmux.py` or `turns.py`, also try it in a real cmux session.
The screen formats in the tests were copied from live sessions; when a CLI
changes its dialog, add the new screen as a test first.

## Rules

- Standard library only, Python 3.8+. YAML and TOML go through `uv run`.
- Never start a headless agent.
- Never press a key in a dialog that `parse_dialog` did not understand.
- `auto` must not approve more commands than `supervised`.
- `SKILL.md` is read at every start and stays under 8 KB. Put details in
  `references/`.
- When behaviour changes, update `SKILL.md`, `references/` and `README.md`
  together.
