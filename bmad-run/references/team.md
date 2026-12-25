# `.bmad/team.json`

`RUN init` writes it from the CLIs that are installed and signed in. Edit it any
time; the next session of a role uses the new values.

```json
{
  "version": 2,
  "max_review_cycles": 2,
  "parallel": 1,
  "roles": {
    "dev": {
      "engine": "claude", "model": "strong", "effort": "high",
      "fallback": [{"engine": "codex", "model": "strong", "effort": "high"}]
    }
  }
}
```

| Key | Meaning |
|---|---|
| `engine` | `claude`, `codex`, `grok` or `agy` |
| `model` | `strong`, `standard`, `fast`, or an exact model name |
| `effort` | `low`, `medium`, `high`, `xhigh`, `max`; lowered if the CLI lacks it |
| `flags` | Extra launch flags. Headless flags are refused |
| `fallback` | Used in order when the engine is signed out, out of quota, or failed a story |
| `max_review_cycles` | Rounds of changes before you are asked |
| `parallel` | Stories built at the same time, at most one per pod. See Lanes |
| `test` | The command that runs every test. Comes from the schedule. A story counts only when it passes |
| `pods` | Who builds and who reviews in each pod. Written when the schedule is approved |

## Pods

A pod is one builder and one reviewer that own an area of the code. It takes one
story at a time.

```json
"pods": {
  "backend": {"dev": "claude", "reviewer": "codex"},
  "ui": {"dev": "codex", "reviewer": {"engine": "claude", "model": "strong", "effort": "max"}}
}
```

- The script gives the builders of different pods different vendors, so that no
  subscription carries every lane, and each reviewer another vendor than its
  builder.
- A value is an engine name, or a full setup as under `roles`. Edit it any time;
  the pod's next story uses it.
- The sessions are called `dev:backend`, `reviewer:backend` and so on, also for
  `RUN dispatch` and `RUN message`.

## Lanes

`RUN approve schedule --lanes 2` builds two stories at once. Each pod works in
its own copy of the project under `.bmad/worktrees/<pod>`, so `_bmad/` and the
skills must be committed. The copy stays for the whole run: dependencies are
installed once. `RUN close --all` removes it, unless it holds unfinished work.

An approved story is joined with all finished work in its pod's copy, and `test`
runs there. Only then does it reach the shared branch, one story at a time. A
conflict or a failed test goes back to the pod's builder and then its reviewer;
after three times you decide. Files that git ignores, such as `.env`, are not
copied. If the tests need them, tell the builder where to find them.

Without an approved schedule or without `test`, stories are built one at a time.

## Details

- For Claude, `strong`, `standard` and `fast` mean the current Opus, Sonnet and
  Haiku. Other CLIs use their own default model, and `effort` sets the depth.
- `RUN check` warns when a CLI no longer lists a named model.
- The reviewer comes from another vendor than the builder whenever one is
  signed in. `check` warns when it is not.
- Codex runs in its workspace sandbox and asks before leaving it. The sandbox
  also protects git's folder, so a Codex builder asks for each commit, unless
  the user's own Codex settings allow it.
- Pushes, deploys, secrets and other human-only commands are forbidden for Codex
  in `.codex/rules/bmad-run.rules`, even if the user's own rules allow them.
- Permission bypass flags in `flags` are the user's choice alone. Never add them.
