# AGENTS.md — operator brief for muses-canvas

You are working with `muses-canvas`: the **muses** profile's infinite canvas in one package —
the agent half (tools + hooks) and the Webapp half (REST + sidebar page). Read README.md first;
this file is the short list of things an agent must not get wrong.

Repo: `Hopers/designer-canvas` (plugin id, toolset and REST namespace `muses-canvas`). Maintained
by the muses profile since 2026-12-21 — its own skill
`profiles/muses/skills/self-built/infinite-canvas-muses/` is the usage + maintenance manual for the
whole muses canvas stack.

## What this plugin is

- **One package, one install, one board.** The package is cloned once, into
  `<root>/profiles/muses/plugins`. The muses plugin manager loads its tools + hooks; the Webapp
  reaches its REST + page through the muses plugin host (the page scopes every request with
  `?profile=muses`; the gateway forwards it). It serves `<root>/profiles/muses/canvas` and nothing
  else. Nothing of it belongs in `<root>/plugins` or in the launch profile's config — never add a
  second install "so the Webapp can mount it".
- **Location decides the half.** `__init__.register()` registers the agent half only when
  `paths.agent_half_active()` is true — the loading profile's home is `<root>/profiles/muses`.
  Under the launch profile, and under any other profile, it registers nothing. Never make it
  unconditional; never read the home from `os.environ` for that decision (a multiplexed gateway
  keeps the launch home there for every profile); never gate it on a request, an env var or a
  config flag.
- It serves exactly one directory, derived from the constant `BOARD_PROFILE`. Never add a route
  parameter, profile option or env var that changes it.
- `agent.py` is a vendored fork of hermes-canvas 1.7.0 (MIT). Upstream fixes are cherry-picked
  into it by hand. Never import hermes-canvas from here, never pull another repo into this one.
- `hermes plugins doctor muses-canvas` says `0 tool(s), 0 hook(s)` on this install — the
  validator probes under a throwaway home, where the gate is closed. That is expected; the
  manifest therefore declares no `provides_*`. `tests/test_agent_gate.py` is the real check.
- **The entry is profile-gated on purpose** (`entryAllowed` in `desktop/plugin.js`): the sidebar
  row and the palette command exist only while `host.state.profile` is `muses`; the page route is
  permanent. Never make the entry registration unconditional — it is what guarantees the canvas
  is opened from a muses session, so the board-owner binding is right. Never gate the route.

## Hard rules

- **Never write to a live board while testing.** Use `tests/test_plugin_api.py` (scratch
  `HERMES_HOME`); the `--live` probe is read-only by construction. Never POST state,
  proposals or links against `<hermes root>/profiles/muses/canvas` or `<hermes root>/canvas`.
- **Never symlink `profiles/muses/canvas` to the default board.** The two boards share
  nothing, by design: separate state, assets, proposals, heartbeat, owner and signing key.
- **Board traffic is profile-scoped by the page, never by the SDK.** Every REST request and the
  canvas frame URL carry `profile=muses` and the token as **`ct`**. Never key the token `token` (the
  gateway strips that name before forwarding) and never route board traffic through `ctx.rest` (it
  follows the tab's *selected* profile, so an open canvas would break the moment the window
  switches profile). Pinned by `tests/frontend/harness.html`.
- **Editing `desktop/plugin.js` is a live deploy** (the Webapp reconciles within ~5 s and
  hot-reloads the plugin in every open Webapp). `dashboard/plugin_api.py` is live too: the muses
  plugin host re-imports it when its source digest changes. `__init__.py`, `paths.py` and `agent.py`
  need a gateway restart — a restart that also interrupts the launch profile. Say so first; never
  restart it on your own.
- Sidebar text is exactly `Muses-Canvas` (codicon `symbol-color`); the launch profile's own
  hermes-canvas next to it is exactly `Hermes-Canvas` (codicon `debug-breakpoint-log`). Do not
  "fix" either name.
- Canvas content is server-local state — never commit a `canvas.html`, `state.json` or asset
  from a board. The live board is built by the muses skill from the board's own `build/`, not by
  this plugin.

## Before you finish a change

Run both python layers and paste the counts (from an environment without a stray `PYTHONPATH`):

```bash
<hermes root>/hermes-agent/venv/bin/python tests/test_agent_gate.py          # 16/16
<hermes root>/hermes-agent/venv/bin/python tests/test_plugin_api.py --live   # 42/42 (44 with a sibling hermes-canvas)
tests/frontend/build.sh /tmp/muses-canvas-harness                            # then open harness.html in a browser: PASS 40/40
```

If you touched the gate, also load the package with the real manager under two scratch homes
(`PluginManager.discover_and_load()` + `list_plugins()`): `3 tools, 4 hooks` under
`<scratch>/profiles/muses`, `0, 0` under `<scratch>`. Doctor cannot show this.
