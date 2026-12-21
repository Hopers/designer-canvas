"""muses-canvas backend: the muses profile's board, served to the Hermes Webapp.

One package, one install
------------------------
The package lives in the muses profile alone (``profiles/muses/plugins/muses-canvas``). The Webapp
is hosted by the launch profile's gateway, which imports dashboard plugin code for that one
profile; a request scoped to another served profile — ``?profile=muses`` — gets that profile's own
plugins, run in that profile's own plugin host (``hermes_cli/web_server_plugin_profiles.py``).
So the desktop half names its scope on every request, the gateway forwards each one to the muses
plugin host, and this module runs there with ``HERMES_HOME=profiles/muses``. Nothing of this plugin
is installed in the launch home and no launch-home config names it.

What the forwarding means for this module
-----------------------------------------
* The gateway strips its own query credentials before forwarding, and ``token`` is one of their
  names — the canvas token therefore travels as ``ct`` (:data:`TOKEN_KEY`). A ``token`` that does
  reach this module (an in-process mount, a board opened straight in a tab) is still honoured.
* The gateway buffers the answer and serves it from its own origin: ``Set-Cookie`` would be dropped
  (none is set); every other header — the canvas document's CSP included — survives.
* The board is resolved from the serving process's ``$HERMES_HOME``: under the muses plugin host
  that is ``profiles/muses/canvas`` itself; mounted in-process in the launch home it is the same
  directory reached as ``<root>/profiles/muses/canvas``. It is a constant (:data:`BOARD_PROFILE`),
  never a request parameter: no route takes a profile or a path, so nothing a browser sends can
  point this plugin at another directory.

Two halves, one directory. The muses agent proposes into ``proposals/``; this plugin hands the
proposals to the canvas and saves the board back to ``state.json``; the muses hooks read the
heartbeat (``last-poll.json``) and the board owner (``links.json``) this plugin writes. Assets, the
signing key, proposals and the session status all live in that same directory, so the default board
and the muses board never share a file and a token minted for one is worthless on the other.

Forked from hermes-canvas 1.6.1 ``dashboard/plugin_api.py``. The two are meant to diverge.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response

#: The one profile whose board this plugin serves. A constant on purpose: the board
#: directory is derived from it, never read from a request.
BOARD_PROFILE = "muses"

#: The query key that carries the canvas token. Not ``token``: the gateway treats that name as one
#: of its own credentials and strips it before forwarding a request to a plugin host
#: (``_GATEWAY_QUERY_KEYS`` in ``hermes_cli/web_server_plugin_profiles.py``).
TOKEN_KEY = "ct"

router = APIRouter()


def _canvas_token(
    ct: str | None = Query(None),
    token: str | None = Query(None),
) -> str | None:
    """The canvas token off the query: ``ct``, else a legacy ``token`` that reached this module."""
    return ct or token

#: The canvas is served as its OWN document, not a srcdoc frame. A srcdoc frame inherits the
#: host page's CSP — and the Webapp's page policy has no ``'unsafe-inline'`` (only the trusted
#: build's script hashes), so every inline script in a 3.7 MB self-contained canvas is blocked
#: and the board sits on its boot line forever. A served document gets its own policy instead.
CANVAS_VIEW_CSP = (
    "default-src 'none'; "
    "script-src 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval' blob:; "
    "style-src 'unsafe-inline' data:; "
    "img-src data: blob: https: http:; "
    "font-src data:; "
    "media-src data: blob:; "
    "connect-src * data: blob:; "
    "worker-src blob:; "
    "frame-src 'self' https: http: data: blob:; "
    "frame-ancestors 'self'"
)

#: An opaque-origin frame (the sandbox) reads a response only when the policy names it. These
#: routes never carry credentials, so ``null`` is the whole allowlist they need.
CORS_OPAQUE = {"Access-Control-Allow-Origin": "null", "Vary": "Origin"}

#: A canvas token outlives a working day; the frame re-mints on every load.
TOKEN_TTL = 12 * 3600
#: 40 MiB: a designer's export, not a video.
MAX_ASSET_BYTES = 40 * 1024 * 1024
#: No traversal, no leading dot, no separators — the name is used as a filename verbatim.
_ASSET_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")

_MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}


def _home() -> Path:
    """``$HERMES_HOME`` of the process serving this plugin: the muses plugin host's, or the
    launch profile's when the module is mounted in-process."""
    return Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))


def _profile_root() -> Path:
    """The Hermes root: ``<root>/profiles/<name>`` unwraps to ``<root>``; a custom ``HERMES_HOME``
    outside ``profiles/`` is its own root. Mirrors ``hermes_constants.get_default_hermes_root``
    without importing Hermes core, so the module also loads in an isolated test server."""
    home = _home()
    return home.parent.parent if home.parent.name == "profiles" else home


def _canvas_dir() -> Path:
    """The one board this plugin serves: ``<root>/profiles/<BOARD_PROFILE>/canvas``.

    Not created here: a read route must be able to answer "not built yet" for a profile whose
    board was never generated without leaving an empty folder behind. The write routes create
    what they need.
    """
    return _profile_root() / "profiles" / BOARD_PROFILE / "canvas"


def _canvas_path() -> Path:
    return _canvas_dir() / "canvas.html"


def _assets_dir(create: bool = False) -> Path:
    target = _canvas_dir() / "assets"
    if create:
        target.mkdir(parents=True, exist_ok=True)
    return target


def _state_path() -> Path:
    return _canvas_dir() / "state.json"


def _secret() -> bytes:
    """This board's own signing key, created once and kept beside the canvas.

    The muses profile's canvas directory already carries one (its agent half's twin route
    made it); it is read, never rewritten. A key that does not exist yet is created — that is
    the only write a read route may cause.
    """
    path = _canvas_dir() / ".asset-secret"
    try:
        return path.read_bytes()
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True)
        key = secrets.token_bytes(32)
        path.write_bytes(key)
        os.chmod(path, 0o600)
        return key


def _mint(ttl: int = TOKEN_TTL) -> str:
    exp = str(int(time.time()) + ttl)
    sig = hmac.new(_secret(), exp.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{exp}.{sig}"


def _valid(token: str | None) -> bool:
    if not token:
        return False
    try:
        exp, sig = token.split(".", 1)
        deadline = int(exp)
    except (ValueError, AttributeError):
        return False
    if deadline < time.time():
        return False
    want = hmac.new(_secret(), exp.encode(), hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(sig, want)


def _require(token: str | None) -> None:
    if not _valid(token):
        raise HTTPException(status_code=401, detail="canvas token missing or expired")


def _read_canvas() -> str | None:
    try:
        return _canvas_path().read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


@router.get("/canvas")
async def get_canvas() -> JSONResponse:
    """Return the current canvas HTML plus a mtime stamp for cache busting (the Electron srcdoc path)."""
    path = _canvas_path()
    html = _read_canvas()
    if html is None:
        return JSONResponse(
            {"ok": False, "error": f"canvas.html not found on server — the {BOARD_PROFILE} profile's agent "
                                    "has not built a board yet (canvas_write in that profile)"},
            status_code=404,
        )
    return JSONResponse({
        "ok": True,
        "mtime": path.stat().st_mtime,
        "size": len(html.encode("utf-8")),
        "html": html,
    })


@router.get("/token")
async def issue_token() -> dict:
    """Hand the desktop half a token to put on the frame URL.

    The desktop half fetches this itself (same-origin, cookie-authenticated) with the plugin's
    scope on the query: an open canvas page must keep working whichever profile the tab switches
    to, so it does not ride ``ctx.rest`` (which follows the tab's selected profile).
    """
    return {"ok": True, "token": _mint(), "ttl": TOKEN_TTL, "board": BOARD_PROFILE}


@router.get("/view")
async def view_canvas(token: str | None = Depends(_canvas_token)) -> HTMLResponse:
    """Serve the canvas as a standalone document with its own CSP.

    The desktop half points its iframe at this route on the Webapp: an iframe ``src`` loads a
    document that carries this response's policy, while ``srcdoc`` would inherit the host page's
    and be blocked. ``no-store`` keeps a refresh honest after the agent rewrites the board.

    The token is injected into the document as well as accepted from the query, so a board opened
    straight in a browser tab (no plugin, no query string) still gets an upload credential.
    """
    html = _read_canvas()
    if html is None:
        return HTMLResponse(
            "<!doctype html><meta charset=utf-8><body style='font:14px system-ui;padding:24px'>"
            f"canvas.html not found on server — the {BOARD_PROFILE} profile's agent has not built a board yet.",
            status_code=404,
        )
    minted = token if _valid(token) else _mint()
    prelude = (
        "<script>window.__CANVAS_TOKEN__=" + json.dumps(minted) + ";"
        "window.__CANVAS_ORIGIN__=" + json.dumps("") + ";</script>"
    )
    # The first <head> is the real one; later occurrences live inside the bundled JS strings.
    html = html.replace("<head>", "<head>\n" + prelude, 1)
    return HTMLResponse(html, headers={
        "Content-Security-Policy": CANVAS_VIEW_CSP,
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
    })


@router.post("/asset")
async def upload_asset(
    file: UploadFile = File(...),
    token: str | None = Depends(_canvas_token),
    name: str | None = Query(None),
) -> JSONResponse:
    """Store an untouched pasted image and return the name the canvas should reference.

    ``multipart/form-data`` is a simple request, so an opaque-origin frame can post it with no
    preflight; ``CORS_OPAQUE`` lets that frame read the name back.
    """
    _require(token)
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="empty upload")
    if len(raw) > MAX_ASSET_BYTES:
        raise HTTPException(status_code=413, detail=f"asset too large (cap {MAX_ASSET_BYTES // (1024 * 1024)} MiB)")

    suggested = name or (file.filename or "asset")
    suggested = Path(suggested).name
    if not _ASSET_NAME.match(suggested):
        stem = re.sub(r"[^A-Za-z0-9._-]", "-", Path(suggested).stem)[:60] or "asset"
        suffix = Path(suggested).suffix.lower()
        suggested = f"{stem}-{secrets.token_hex(4)}{suffix}"

    target = _assets_dir(create=True) / suggested
    tmp = target.with_name(f".{target.name}.{secrets.token_hex(4)}.part")
    tmp.write_bytes(raw)
    os.replace(tmp, target)
    mime = file.content_type or _MIME_BY_EXT.get(target.suffix.lower(), "application/octet-stream")
    return JSONResponse({
        "ok": True,
        "name": target.name,
        "size": len(raw),
        "mime": mime,
        "url": f"asset/{target.name}?{TOKEN_KEY}={token}",
    }, headers=CORS_OPAQUE)


@router.get("/asset/{name}")
async def get_asset(name: str, token: str | None = Depends(_canvas_token)) -> Response:
    """Serve one stored original. ``<img src>`` needs no CORS, only the token in the query."""
    _require(token)
    if not _ASSET_NAME.match(name):
        raise HTTPException(status_code=404, detail="not an asset")
    target = _assets_dir() / name
    try:
        data = target.read_bytes()
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="asset not found") from None
    return Response(
        content=data,
        media_type=_MIME_BY_EXT.get(target.suffix.lower(), "application/octet-stream"),
        headers={"Cache-Control": "private, max-age=86400", **CORS_OPAQUE},
    )


@router.get("/state")
async def get_state(token: str | None = Depends(_canvas_token)) -> JSONResponse:
    """The board's last saved shapes, or ``null`` when the agent's ``__INITIAL__`` is authoritative."""
    _require(token)
    path = _state_path()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return JSONResponse({"ok": True, "state": None}, headers=CORS_OPAQUE)
    try:
        payload = json.loads(raw)
    except ValueError:
        return JSONResponse({"ok": True, "state": None}, headers=CORS_OPAQUE)
    return JSONResponse(
        {"ok": True, "state": payload, "mtime": path.stat().st_mtime},
        headers=CORS_OPAQUE,
    )


@router.post("/state")
async def put_state(request: Request, token: str | None = Depends(_canvas_token)) -> JSONResponse:
    """Persist the board's shapes. Atomic write: a torn save must never replace a good board."""
    _require(token)
    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="state must be JSON") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("shapes"), list):
        raise HTTPException(status_code=400, detail="state needs a shapes[] array")
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.part")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return JSONResponse(
        {"ok": True, "bytes": path.stat().st_size, "saved_at": time.time()},
        headers=CORS_OPAQUE,
    )


@router.delete("/state")
async def clear_state(token: str | None = Depends(_canvas_token)) -> JSONResponse:
    """Drop the saved board so the agent's freshly written ``__INITIAL__`` wins again."""
    _require(token)
    _state_path().unlink(missing_ok=True)
    return JSONResponse({"ok": True}, headers=CORS_OPAQUE)


# ---- 提议层（muses 的 agent propose → 画布直接应用，无人审）----
# muses 的 agent 半边（它自己那份 hermes-canvas）把「想做的改动」写成 proposal 文件放进这个目录的
# proposals/，画布 4s 轮询拉到后直接应用进编辑器并 ack。文件只是传输层，页面仍是唯一真相；
# 本插件不碰 state.json 之外的东西。与 default 板的 proposals/ 互不可见。
_PROPOSAL_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_PENDING_PROPOSALS = 20


def _proposals_dir() -> Path:
    return _canvas_dir() / "proposals"


def _proposal_path(pid: str) -> Path:
    if not _PROPOSAL_ID.match(pid or ""):
        raise HTTPException(status_code=400, detail="bad proposal id")
    return _proposals_dir() / f"{pid}.json"


def list_pending_proposals() -> list[dict]:
    """Pending proposals, oldest first. Torn or foreign files are skipped, never fatal."""
    out: list[dict] = []
    d = _proposals_dir()
    if not d.is_dir():
        return out
    for entry in sorted(d.glob("*.json")):
        if entry.name.startswith("."):
            continue
        try:
            doc = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and isinstance(doc.get("ops"), list):
            out.append(doc)
    out.sort(key=lambda p: str(p.get("createdAt") or ""))
    return out


@router.get("/proposals")
async def get_proposals(token: str | None = Depends(_canvas_token)) -> JSONResponse:
    """Proposals the canvas has not applied yet; it picks them up on its next 4s poll.

    Also carries the session status light, so the existing 4s poll costs no extra request.
    The poll doubles as the board's heartbeat: the muses hooks inject the board summary only
    while this file is fresh, so a closed canvas stops the injection within ~15s.
    """
    _require(token)
    try:
        poll = _canvas_dir() / "last-poll.json"
        poll.parent.mkdir(parents=True, exist_ok=True)
        tmp = poll.with_name(poll.name + ".tmp")
        tmp.write_text(json.dumps({"t": time.time()}), encoding="utf-8")
        os.replace(tmp, poll)
    except Exception:
        pass
    status = None
    try:
        status = json.loads((_canvas_dir() / "session-status.json").read_text(encoding="utf-8"))
    except Exception:
        status = None
    return JSONResponse({"ok": True, "proposals": list_pending_proposals(), "status": status}, headers=CORS_OPAQUE)


@router.post("/link")
async def link_session(request: Request, token: str | None = Depends(_canvas_token)) -> JSONResponse:
    """The canvas page opened in a session: remember which one, so the muses hooks know who to feed.

    One owner per board. The desktop half only sends a session that belongs to the muses profile
    (it reads the focused chat's owner from the host); a session of another profile registered
    here would simply never match in the hooks, but it would also hide the real owner, so the
    desktop half does not send it.
    """
    _require(token)
    try:
        body = await request.json()
    except Exception:
        body = {}
    sid = str((body or {}).get("session_id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", sid):
        raise HTTPException(status_code=400, detail="bad session_id")
    path = _canvas_dir() / "links.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({
        "session_id": sid,
        "linkedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return JSONResponse({"ok": True, "session_id": sid, "board": BOARD_PROFILE}, headers=CORS_OPAQUE)


@router.post("/proposals/{pid}/ack")
async def ack_proposal(pid: str, token: str | None = Depends(_canvas_token)) -> JSONResponse:
    """The canvas applied the proposal: the inbox entry is done."""
    _require(token)
    path = _proposal_path(pid)
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    return JSONResponse({"ok": True, "id": pid}, headers=CORS_OPAQUE)


@router.get("/status")
async def status() -> dict:
    path = _canvas_path()
    assets = _assets_dir()
    count = 0
    total = 0
    if assets.is_dir():
        for entry in assets.iterdir():
            if entry.is_file() and not entry.name.startswith("."):
                count += 1
                total += entry.stat().st_size
    return {
        "ok": True,
        "board": BOARD_PROFILE,
        "board_dir": str(_canvas_dir()),
        "home": str(_home()),
        "served_by": "plugin-host" if os.environ.get("HERMES_PLUGIN_HOST_PROCESS") else "in-process",
        "canvas_exists": path.exists(),
        "canvas_path": str(path),
        "canvas_mtime": path.stat().st_mtime if path.exists() else None,
        "assets": count,
        "assets_bytes": total,
        "state_exists": _state_path().exists(),
        "served_at": time.time(),
    }
