# AGENTS.md — operator brief for muses-canvas

You are working with `muses-canvas`: the Hermes Webapp's window onto the **muses**
profile's infinite canvas. Read README.md first; this file is the short list of things
an agent must not get wrong.

Repo: `Hopers/designer-canvas` (plugin id `muses-canvas`). Maintained by the muses profile
since 2026-12-21 — its own skill `profiles/muses/skills/self-built/infinite-canvas-muses/`
is the usage + maintenance manual for the whole muses canvas stack.

## What this plugin is, and is not

- It is a **dashboard + desktop** plugin: `dashboard/plugin_api.py` (mounted by the Webapp
  under `/api/plugins/muses-canvas/`) and `desktop/plugin.js` (the `/muses-canvas` page).
- It has **no agent half**: no tools, no hooks. `__init__.py` is an empty `register()` and
  must stay that way. The muses profile's own clone of hermes-canvas is the agent half of
  this board.
- It serves exactly one directory, `<root>/profiles/muses/canvas`, derived from the constant
  `BOARD_PROFILE`. Never add a route parameter, profile option or env var that changes it.

## Hard rules

- **Never write to a live board while testing.** Use `tests/test_plugin_api.py` (scratch
  `HERMES_HOME`); the `--live` probe is read-only by construction. Never POST state,
  proposals or links against `<hermes root>/profiles/muses/canvas` or `<hermes root>/canvas`.
- **Never symlink `profiles/muses/canvas` to the default board.** The two boards share
  nothing, by design: separate state, assets, proposals, heartbeat, owner and signing key.
- **Editing `desktop/plugin.js` is a live deploy** (the Webapp reconciles within ~5 s and
  hot-reloads the plugin in every open Webapp). Editing `dashboard/plugin_api.py` needs a
  gateway restart to take effect.
- Sidebar text is exactly `Muses-Canvas` (codicon `symbol-color`); hermes-canvas next to it
  is exactly `Hermes-Canvas` (codicon `debug-breakpoint-log`, the filled diamond). Do not
  "fix" either name.
- Canvas content is server-local state — never commit a `canvas.html`, `state.json` or asset
  from a board. The live board (`profiles/muses/canvas/canvas.html`) is built by the muses
  agent half (`canvas_write` there), not by this plugin.

## Before you finish a change

Run both test layers and paste the counts:

```bash
`<hermes root>/hermes-agent/venv/bin/python tests/test_plugin_api.py --live`
tests/frontend/build.sh /tmp/muses-canvas-harness muses-canvas   # then open harness.html in a browser
```

Then `hermes plugins doctor muses-canvas` (expect `0 tool(s), 0 hook(s)`, OK).
