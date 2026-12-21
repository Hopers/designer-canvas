# muses-canvas

**Muses-Canvas** — the muses profile's infinite canvas, served to the Hermes Webapp as its own
sidebar page (`/muses-canvas`) with its own REST namespace (`/api/plugins/muses-canvas/*`).

GitHub repo: **`Hopers/designer-canvas`** (this folder). Plugin id and REST namespace stay
`muses-canvas` — the id is what the Webapp has mounted and what the user enabled; the repo name is
the product name. Since 2026-12-21 the **muses** profile maintains this repo and its own board
(its skill `infinite-canvas-muses` is the usage + maintenance manual); the default profile's
Hermes-Canvas (repo `hermes-canvas-plugin`) is a separate branch.

It is the Webapp-side half of a board that the **muses** profile's agent already owns: the plugin
reads and writes exactly one directory, `<hermes root>/profiles/muses/canvas`, which is where that
profile's clone of [hermes-canvas](https://github.com/Hopers/hermes-canvas-plugin) runs
`canvas_read` / `canvas_propose` and its four board↔session hooks. Two halves, one directory.

```
Webapp (served by the default gateway)                 muses profile
┌──────────────────────────────┐                      ┌──────────────────────────────┐
│ sidebar: Hermes-Canvas  ◆    │  /api/plugins/       │ hermes-canvas (muses clone)  │
│ sidebar: Muses-Canvas    🎨  │  hermes-canvas/* ──► │   default board: <root>/canvas│
│          │                   │                      │                              │
│          └─ desktop/plugin.js│  /api/plugins/       │ hermes-canvas (muses clone)  │
│              (this repo)     │  muses-canvas/*  ──► │   canvas_read / propose /    │
│                             │                      │   hooks read & write here    │
└──────────────────────────────┘                      └──────────────────────────────┘
                                   <root>/profiles/muses/canvas/
                                   canvas.html · state.json · assets/ · proposals/
                                   .asset-secret · last-poll.json · links.json · session-status.json
```

## Why a separate plugin, and why it lives in the root home

The Webapp's plugin REST door is pinned to the **launch (default) profile's** gateway: it mounts
`/api/plugins/<name>/*` only for plugins installed in `<root>/plugins`, a secondary profile's
user plugin is refused by the in-process router, and a canvas half resolves its board from
`$HERMES_HOME` — the gateway's own home. So no change to hermes-canvas could ever make the Webapp
serve the muses board, and a `?profile=muses` request never reaches the route. This plugin is the
bridge: installed where the Webapp can mount it, bound to the muses board by a constant.

Installing it in the root home does **not** make it part of the default profile's agent: it
registers no tools and no hooks. It is a viewer with a save button, nothing else. The two canvas
plugins are separate branches and evolve independently.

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
(covered by `tests/test_plugin_api.py`, which also cross-checks against hermes-canvas).

## Board owner (the `/link` rule)

The desktop half registers the window's focused chat as the board owner **only when that chat
belongs to the muses profile** (read from `host.state.profile`). A default-profile chat registered
here would never match in the muses hooks and would hide the real owner, so it is not sent; the
toolbar says `仅 muses 会话可绑定` instead.

A second window parked on the canvas has no focused chat (that value lives in the window, not
across tabs) — the toolbar shows `未绑定会话` and keeps re-checking on every 4 s canvas poll. To
bind a session: in the window where a **muses** chat is focused, click the `Muses-Canvas` rail
entry once, then go back to the chat. The next poll registers it.

## Install / enable on this host

1. The package is in `<root>/plugins/muses-canvas` and listed in `plugins.enabled`
   (`hermes config set plugins.enabled '[...]'`). The Webapp mounts the REST routes on the
   **first request** to the namespace (hot-mount) — no gateway restart.
2. The desktop half is materialised into `<root>/desktop-plugins/muses-canvas/` by the Webapp's
   own reconcile pass (it runs on every poll). Being a unified package, its desktop half is
   **opt-in**: enable it once in Settings → Capabilities → Plugins (or
   `localStorage` key `hermes.desktop.pluginDecisions.v2`, `"muses-canvas": true`), then reload.
3. The muses board itself is whatever `profiles/muses/canvas/canvas.html` holds; this plugin
   never builds or migrates a board.

## Tests

```bash
# backend: isolated scratch board (+ --live: read-only probe of the real board, asserts no writes)
<hermes root>/hermes-agent/venv/bin/python tests/test_plugin_api.py --live

# desktop half: bundle with React 18 + a stubbed plugin SDK, serve, open in a browser
tests/frontend/build.sh /tmp/muses-canvas-harness muses-canvas hermes-canvas
(cd /tmp/muses-canvas-harness && python3 -m http.server 8765 --bind 127.0.0.1)
# → http://127.0.0.1:8765/harness.html?plugin=muses-canvas   (self-checking; title reads PASS n/n)
```

`CANVAS_NODE_MODULES` points `build.sh` at any node_modules holding React 18 + esbuild (the
hermes-canvas build tree does).

## Notes for whoever edits this

- Editing `desktop/plugin.js` is a live deploy: the Webapp reconciles the desktop half within
  ~5 s and hot-reloads the plugin in every open Webapp. Say so before editing while someone is
  drawing.
- Editing `dashboard/plugin_api.py` is **not** hot-reloaded for an already-mounted plugin: the
  routes are imported once. Restart the gateway (`/restart`) to serve the new code.
- The `.asset-secret` in the board directory is read, never rewritten; it is created only when
  the board has never had one.

MIT — forked from hermes-canvas 1.6.1 (`desktop/plugin.js`, `dashboard/plugin_api.py`).
