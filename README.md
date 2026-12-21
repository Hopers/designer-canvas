# designer-canvas (plugin id `muses-canvas`)

**Muses-Canvas** — the muses profile's infinite canvas in **one package**: the agent half the muses
agent calls (`canvas_read` / `canvas_propose` / `canvas_write` + four board↔session hooks) and the
Webapp half the person uses (sidebar page `/muses-canvas` + REST `/api/plugins/muses-canvas/*`).
Both serve one directory, `<hermes root>/profiles/muses/canvas`.

GitHub repo: **`Hopers/designer-canvas`**. Plugin id, toolset and REST namespace are all
`muses-canvas` — one name for the whole stack. Maintained by the **muses** profile since 2026-12-21
(its skill `infinite-canvas-muses` is the usage + maintenance manual). The default profile's
Hermes-Canvas (repo `hermes-canvas-plugin`) is a separate product for a separate board.

## One package, one install, one board

The package is installed **once**, in the muses profile's own home, and both halves are live there:

```
<root>/profiles/muses/plugins/muses-canvas        ← the only install
  __init__.register()      → paths.agent_half_active() is True here
  agent.py                 canvas_read / canvas_propose / canvas_write      ──┐
                           + pre_llm_call / post_llm_call / on_session_end / post_compaction
  dashboard/plugin_api.py  /api/plugins/muses-canvas/*    runs in the muses  │   <root>/profiles/muses/canvas/
  desktop/plugin.js       sidebar page  /muses-canvas       plugin host     │     canvas.html · state.json · assets/
                                                                               ┘     proposals/ · links.json ·
                                                                                     last-poll.json · .asset-secret
                                                                                     · build/ (the board's engine)
```

**How the Webapp reaches a plugin that is not in the launch profile's home.** The gateway that hosts
the Webapp imports dashboard plugin code for the launch profile alone; for any other served profile
it forwards — a request carrying `?profile=<name>` gets *that* profile's own plugins, discovered
under its own home, gated by its own `plugins.enabled`, and run in its own plugin host
(`hermes_cli/web_server_plugin_profiles.py`). The desktop half therefore puts `profile=muses` on
every request it makes and on the canvas frame's URL; the gateway hands each one to the muses
plugin host, where `dashboard/plugin_api.py` runs with `HERMES_HOME=profiles/muses`. The scope is a
constant of the page, not taken from the tab: an open canvas keeps working whichever profile the
window switches to — which is also why board traffic does not use `ctx.rest` (it follows the tab's
selected profile).

Three consequences of the forwarding are pinned by tests:

- the canvas token travels as **`ct`**, never as `token` — the gateway treats `token` as one of its
  own credential names and strips it before forwarding (a legacy `token` that does reach the module
  is still honoured);
- responses are buffered and served from the gateway's origin: the canvas document's own CSP,
  `no-store` and content type survive; `Set-Cookie` would not (none is set);
- nothing of this plugin is installed in the launch home and no launch-home config names it. The
  profile's own copy wins a same-name conflict, so a stale copy there could only ever answer
  unscoped requests — which the page no longer sends.

`paths.agent_half_active()` compares the loading profile's home — `hermes_constants.get_hermes_home()`,
the context-local home, not `os.environ` (a multiplexed gateway keeps the launch home there for
every profile) — with the board's own profile directory. Under any other profile, the launch
profile included, `register()` returns before touching `ctx`: no tools, no hooks, nothing that
could read another profile's `canvas/` or claim the muses board for a session that is not muses.
`tests/test_agent_gate.py` pins this, and so does the real loader:

```
HERMES_HOME=<scratch>/profiles/muses   →  muses-canvas  3 tools, 4 hooks
HERMES_HOME=<scratch>                  →  muses-canvas  0 tools, 0 hooks
```

`agent.py` is a vendored fork of hermes-canvas 1.7.0 (MIT, commit `ec6839f`), maintained here;
upstream fixes are cherry-picked by hand. A tool call resolves its board as `$HERMES_HOME/canvas`
of the *calling* profile — under muses that is the directory above.

> `hermes plugins doctor muses-canvas` reports `0 tool(s), 0 hook(s)` on this install: the
> validator probes registration under a throwaway `HERMES_HOME`, where the gate is — correctly —
> closed. That is why the manifest declares no `provides_tools` / `provides_hooks`: a declaration
> would warn on every doctor run. The gate test is the check that matters.

## Routes (all under `/api/plugins/muses-canvas/`)

| Route | Purpose |
|---|---|
| `GET /view` | The board as its own document (own CSP, `no-store`); mints and injects `window.__CANVAS_TOKEN__` when the query has none |
| `GET /token` | Short-lived HMAC token for the frame (12 h); the desktop half fetches it with the plugin's scope on the query |
| `GET/POST/DELETE /state` | `state.json` — the board's shapes; atomic writes |
| `POST /asset`, `GET /asset/{name}` | Pasted originals under `assets/`, untouched |
| `GET /proposals` | Pending proposals from the muses agent + the session status light; also writes the heartbeat `last-poll.json` |
| `POST /proposals/{id}/ack` | The canvas applied a proposal: the inbox file is deleted |
| `POST /link` | Register the board owner (`links.json`) — the muses hooks feed that session |
| `GET /status` | Board path, sizes, existence — names the board (`muses`) and the process answering (`served_by`) |
| `GET /canvas` | HTML as JSON (the Electron `srcdoc` path) |

No route takes a profile or a path. The board directory is derived from `BOARD_PROFILE = "muses"`
at call time; nothing a browser sends can point the plugin elsewhere.

Every token-bearing route reads the token from the query key `ct` (`TOKEN_KEY` in
`dashboard/plugin_api.py`); a legacy `token` is accepted when it reaches the module.

## Isolation from the default board

Everything lives under `profiles/muses/canvas/`: state, assets, proposals, heartbeat, session
status, owner — and the signing key. Tokens minted for one board are rejected by the other
(covered by `tests/test_plugin_api.py`, which also cross-checks against a sibling hermes-canvas).

## Board owner (the `/link` rule)

The desktop half registers the window's focused chat as the board owner **only when that chat
belongs to the muses profile** (read from `host.state.profile`). A default-profile chat registered
here would never match in the muses hooks and would hide the real owner, so it is not sent; the
toolbar says `仅 muses 会话可绑定` instead.

A second window parked on the canvas has no focused chat (that value lives in the window, not
across tabs) — the toolbar shows `未绑定会话` and keeps re-checking on every 4 s canvas poll. To
bind a session: in the window where a **muses** chat is focused, click the `Muses-Canvas` rail
entry once, then go back to the chat. The next poll registers it. (The agent half's A mode also
claims the board for the latest muses chat on its own.)

## Install / enable on this host

1. **Clone once** into `<root>/profiles/muses/plugins/muses-canvas` and list `muses-canvas` in the
   muses profile's `plugins.enabled`. That single entry is the consent for both halves: the muses
   plugin manager loads the agent half (tools + hooks, at the next gateway start), and it is what
   lets the gateway forward `?profile=muses` requests for this plugin to the muses plugin host.
2. **Toolset** — make sure the `muses-canvas` toolset is on for the platforms that should draw
   (`platform_toolsets.<platform>`). No other canvas plugin belongs in this profile.
3. **Desktop half** — materialised into `<root>/desktop-plugins/muses-canvas/` by the Webapp's own
   reconcile pass, from the profile's install. Being a unified package, its desktop half is
   **opt-in**: enable it once in Settings → Capabilities → Plugins (or `localStorage` key
   `hermes.desktop.pluginDecisions.v2`, `"muses-canvas": true`), then reload.
4. **Nothing in `<root>/plugins`, nothing in the launch profile's config.** The first `?profile=muses`
   request starts the muses plugin host if it is not running; no gateway restart is involved.
5. The muses board itself is whatever `profiles/muses/canvas/canvas.html` holds; this plugin never
   builds or migrates a board (the muses skill does, from the board's own `build/`).

To see which process is answering: `GET /api/plugins/muses-canvas/status?profile=muses` reports
`"served_by": "plugin-host"` and the muses home.

## Tests

```bash
# agent half: the location gate (scratch homes; loads the real package the way the loader does)
<hermes root>/hermes-agent/venv/bin/python tests/test_agent_gate.py          # 16/16

# backend: isolated scratch board (+ --live: read-only probe of the real board, asserts no writes)
<hermes root>/hermes-agent/venv/bin/python tests/test_plugin_api.py --live   # 42/42 (44 with a sibling hermes-canvas)

# desktop half: bundle with React 18 + a stubbed plugin SDK, serve, open in a browser (self-checking, 40/40)
tests/frontend/build.sh /tmp/muses-canvas-harness                            # deps: <root>/profiles/muses/canvas/build/node_modules
(cd /tmp/muses-canvas-harness && python3 -m http.server 8765 --bind 127.0.0.1)
# → http://127.0.0.1:8765/harness.html?plugin=muses-canvas   (title reads PASS n/n)
# headless: chromium --headless=new --no-sandbox --virtual-time-budget=40000 --dump-dom <that url> | grep -o '<title>[^<]*</title>'
```

Run the python layers from an environment without a stray `PYTHONPATH` (a foreign
`pydantic_core` on it breaks the venv's FastAPI). `CANVAS_NODE_MODULES` points `build.sh` at any
other node_modules holding React 18 + esbuild.

## The entry follows the profile

The sidebar row and the palette command are registered **only while `host.state.profile` is
`muses`** — the focused chat's profile, or the window's selected profile when no chat is focused
(the signal is never empty on a current host; a host without it gets the entry unconditionally).
Switching to another profile's chat removes the entry and switching back restores it; the page
route itself is permanent, so an already-open canvas keeps working. This is the fish-audio
technique, and it is deliberate: the canvas can only be *opened* from a muses session, so the
board-owner binding (`/link`, see below) is right by construction. `tests/frontend/harness.html`
pins it (switch to default → both entries gone, route stays; back → exactly one of each).

## Notes for whoever edits this

- Editing `desktop/plugin.js` is a live deploy: the Webapp reconciles the desktop half within
  ~5 s and hot-reloads the plugin in every open Webapp. Say so before editing while someone is
  drawing.
- `dashboard/plugin_api.py` is re-imported by the muses plugin host when its source digest changes
  (the next request stages the new revision; one that fails to import leaves the previous app in
  place, with a warning in the host's log) — live, no restart. `__init__.py`, `paths.py` and
  `agent.py` are loaded by the muses plugin manager: a change there needs a gateway restart, and
  that gateway is shared with the launch profile — ask before restarting it.
- Never make `register()` unconditional, and never read `os.environ["HERMES_HOME"]` for the gate.
- The `.asset-secret` in the board directory is read, never rewritten; it is created only when
  the board has never had one.
- Canvas content is server-local state. Never commit a `canvas.html`, `state.json` or asset.

MIT — `dashboard/plugin_api.py` and `desktop/plugin.js` forked from hermes-canvas 1.6.1;
`agent.py` vendored from hermes-canvas 1.7.0.
