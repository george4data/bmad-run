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
| `parallel` | Stories built at the same time, each in its own worktree. Needs `_bmad/` and the skills committed |

- For Claude, `strong`, `standard` and `fast` mean the current Opus, Sonnet and
  Haiku. Other CLIs use their own default model, and `effort` sets the depth.
- `RUN check` warns when a CLI no longer lists a named model.
- The reviewer comes from another vendor than the builder whenever one is
  signed in. `check` warns when it is not.
- Codex runs in its workspace sandbox and asks before leaving it.
- Permission bypass flags in `flags` are the user's choice alone. Never add them.
