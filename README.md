# designer-canvas (plugin id `muses-canvas`)

**Muses-Canvas** — the muses profile's infinite canvas in **one package**: the agent half the muses
agent calls (`canvas_read` / `canvas_propose` / `canvas_write` + four board↔session hooks) and the
Webapp half the person uses (sidebar page `/muses-canvas` + REST `/api/plugins/muses-canvas/*`).
Both serve one directory, `<hermes root>/profiles/muses/canvas`.

GitHub repo: **`Hopers/designer-canvas`**. Plugin id, toolset and REST namespace are all
`muses-canvas` — one name for the whole stack. Maintained by the **muses** profile since 2026-12-21
(its skill `infinite-canvas-muses` is the usage + maintenance manual). The default profile's
Hermes-Canvas (repo `hermes-canvas-plugin`) is a separate product for a separate board.

## One package, two installs, one board

The Webapp mounts `/api/plugins/<name>/*` only for plugins installed in the **launch profile's
home** (`<root>/plugins`); a secondary profile's user plugin is refused by the in-process router.
The agent half, in turn, only exists for the profile whose plugin manager loads the package. So the
same commit is installed twice, and the location decides which half is live:

```
<root>/plugins/muses-canvas                      ← Webapp half (launch home; the gateway mounts it)
  dashboard/plugin_api.py   /api/plugins/muses-canvas/*      ──┐
  desktop/plugin.js        sidebar page  /muses-canvas         │
  __init__.register()      → registers NOTHING here            │    <root>/profiles/muses/canvas/
                                                            │      canvas.html · state.json · assets/
<root>/profiles/muses/plugins/muses-canvas          ← agent half (muses' own home)              │      proposals/ · links.json ·
  __init__.register()      → paths.agent_half_active() is True here            │      last-poll.json · .asset-secret
  agent.py                 canvas_read / canvas_propose / canvas_write        ──┘      · build/ (the board's engine)
                           + pre_llm_call / post_llm_call / on_session_end / post_compaction
```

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

> `hermes plugins doctor muses-canvas` reports `0 tool(s), 0 hook(s)` in **both** installs: the
> validator probes registration under a throwaway `HERMES_HOME`, where the gate is — correctly —
> closed. That is why the manifest declares no `provides_tools` / `provides_hooks`: a declaration
> would warn on every doctor run. The gate test is the check that matters.

## Routes (all under `/api/plugins/muses-canvas/`)

| Route | Purpose |
|---|---|
| `GET /view` | The board as its own document (own CSP, `no-store`); mints and injects `window.__CANVAS_TOKEN__` when the query has none |
| `GET /token` | Short-lived HMAC token for the frame (12 h) |
| `GET/POST/DELETE /state` | `state.json` — the board's shapes; atomic writes |
| `POST /asset`, `GET /asset/{name}` | Pasted originals under `assets/`, untouched |
| `GET /proposals` | Pending proposals from the muses agent + the session status light; also writes the heartbeat `last-poll.json` |
| `POST /proposals/{id}/ack` | The canvas applied a proposal: the inbox file is deleted |
| `POST /link` | Register the board owner (`links.json`) — the muses hooks feed that session |
| `GET /status` | Board path, sizes, existence — names the board (`muses`) |
| `GET /canvas` | HTML as JSON (the Electron `srcdoc` path) |

No route takes a profile or a path. The board directory is derived from `BOARD_PROFILE = "muses"`
at call time; nothing a browser sends can point the plugin elsewhere.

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

1. **Webapp half** — clone into `<root>/plugins/muses-canvas` and list `muses-canvas` in the launch
   profile's `plugins.enabled` (`hermes config set plugins.enabled '[...]'`). The gateway mounts the
   REST routes on the first request to the namespace (hot-mount) — no restart. `register()` there is
   a no-op.
2. **Desktop half** — materialised into `<root>/desktop-plugins/muses-canvas/` by the Webapp's own
   reconcile pass (it runs on every poll). Being a unified package, its desktop half is **opt-in**:
   enable it once in Settings → Capabilities → Plugins (or `localStorage` key
   `hermes.desktop.pluginDecisions.v2`, `"muses-canvas": true`), then reload.
3. **Agent half** — clone the same commit into `<root>/profiles/muses/plugins/muses-canvas`, list it
   in the muses profile's `plugins.enabled`, and make sure the `muses-canvas` toolset is on for the
   platforms that should draw (`platform_toolsets.<platform>`). It loads at the next gateway
   start. No other canvas plugin belongs in that profile.
4. The muses board itself is whatever `profiles/muses/canvas/canvas.html` holds; this plugin never
   builds or migrates a board (the muses skill does, from the board's own `build/`).

## Tests

```bash
# agent half: the location gate (scratch homes; loads the real package the way the loader does)
<hermes root>/hermes-agent/venv/bin/python tests/test_agent_gate.py          # 16/16

# backend: isolated scratch board (+ --live: read-only probe of the real board, asserts no writes)
<hermes root>/hermes-agent/venv/bin/python tests/test_plugin_api.py --live   # 38/38 (40 with a sibling hermes-canvas)

# desktop half: bundle with React 18 + a stubbed plugin SDK, serve, open in a browser (self-checking, 38/38)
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
- `dashboard/plugin_api.py`, `__init__.py`, `paths.py` and `agent.py` are imported once per profile
  manager: a change needs a gateway restart. That gateway is shared with the launch profile — ask
  before restarting it.
- Never make `register()` unconditional, and never read `os.environ["HERMES_HOME"]` for the gate.
- The `.asset-secret` in the board directory is read, never rewritten; it is created only when
  the board has never had one.
- Canvas content is server-local state. Never commit a `canvas.html`, `state.json` or asset.

MIT — `dashboard/plugin_api.py` and `desktop/plugin.js` forked from hermes-canvas 1.6.1;
`agent.py` vendored from hermes-canvas 1.7.0.
