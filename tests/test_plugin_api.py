"""muses-canvas backend tests — run against a scratch HERMES_HOME, never the live boards.

    <hermes root>/hermes-agent/venv/bin/python tests/test_plugin_api.py            # isolated board
    <hermes root>/hermes-agent/venv/bin/python tests/test_plugin_api.py --live     # + read-only probe of the real board

Isolated mode points HERMES_HOME at a fresh scratch directory, so the board under test is
``<scratch>/profiles/muses/canvas`` and a decoy ``<scratch>/canvas`` stands in for the default
board: every write is checked to land in the muses directory and nowhere else. ``--live`` only
issues read-only requests against the real board and asserts that neither canvas directory
changed (file list, sizes and mtimes snapshotted before and after).
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN_DIR = HERE.parent
API_FILE = PLUGIN_DIR / "dashboard" / "plugin_api.py"
SIBLING_DEFAULT_API = PLUGIN_DIR.parent / "hermes-canvas" / "dashboard" / "plugin_api.py"

RESULTS: list[tuple[bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((bool(cond), name if not detail else f"{name} — {detail}"))
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail else ""))


def as_home(home: Path, fn):
    """Run *fn* with HERMES_HOME=*home*: the plugin resolves its board from the process env at
    call time (as hermes-canvas does), so two module instances in one test process are told
    apart per request, not per import."""
    prev = os.environ.get("HERMES_HOME")
    os.environ["HERMES_HOME"] = str(home)
    try:
        return fn()
    finally:
        if prev is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = prev


def load_api(home: Path, module_name: str):
    """Import plugin_api.py fresh under *module_name* with HERMES_HOME=*home*."""
    os.environ["HERMES_HOME"] = str(home)
    spec = importlib.util.spec_from_file_location(module_name, API_FILE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


def make_board(root: Path, marker: str) -> Path:
    board = root / "profiles" / "muses" / "canvas"
    board.mkdir(parents=True, exist_ok=True)
    (board / "canvas.html").write_text(
        f"<!doctype html><html><head><title>{marker}</title></head><body>{marker}</body></html>",
        encoding="utf-8",
    )
    return board


def snapshot(root: Path) -> dict[str, tuple[int, int]]:
    out = {}
    for p in sorted(root.rglob("*")):
        st = p.lstat()
        out[str(p.relative_to(root))] = (st.st_mtime_ns, st.st_size if p.is_file() else -1)
    return out


def run_isolated() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    tmp = Path(tempfile.mkdtemp(prefix="muses-canvas-test-"))
    try:
        home = tmp / "home"
        (home / "canvas").mkdir(parents=True)
        (home / "canvas" / "canvas.html").write_text(
            "<html><head></head><body>DEFAULT-BOARD</body></html>", encoding="utf-8")
        board = make_board(home, "MUSES-BOARD")
        secret = b"\x01" * 32
        (board / ".asset-secret").write_bytes(secret)
        os.chmod(board / ".asset-secret", 0o600)
        secret_before = (board / ".asset-secret").stat().st_mtime_ns

        mod = load_api(home, "hermes_dashboard_plugin_muses-canvas")
        app = FastAPI()
        app.include_router(mod.router, prefix="/api/plugins/muses-canvas")
        c = TestClient(app)

        # 1. Route table: exactly the canvas API, nothing that takes a profile or a path.
        routes = sorted(f"{sorted(r.methods)[0]} {r.path}" for r in mod.router.routes)
        expected = sorted([
            "GET /canvas", "GET /token", "GET /view", "POST /asset", "GET /asset/{name}",
            "GET /state", "POST /state", "DELETE /state", "GET /proposals", "POST /link",
            "POST /proposals/{pid}/ack", "GET /status",
        ])
        check("route table is the canvas API (12 routes), no {board}/{profile}/{path} parameter",
              routes == expected, str(routes) if routes != expected else "")

        # 2. /view serves the muses board, never the decoy default board.
        r = c.get("/api/plugins/muses-canvas/view")
        check("/view → 200 with muses board content", r.status_code == 200 and "MUSES-BOARD" in r.text and "DEFAULT-BOARD" not in r.text)
        check("/view injects window.__CANVAS_TOKEN__", "window.__CANVAS_TOKEN__=" in r.text)
        check("/view carries its own CSP + no-store",
              "Content-Security-Policy" in r.headers and r.headers["Cache-Control"] == "no-store")

        # 3. Token round-trip.
        r = c.get("/api/plugins/muses-canvas/token")
        tok = r.json().get("token", "")
        check("/token → 200 with token + board=muses", r.status_code == 200 and tok and r.json().get("board") == "muses")
        r = c.get("/api/plugins/muses-canvas/state", params={"ct": tok})
        check("GET /state with token → 200 state=null (fresh board)", r.status_code == 200 and r.json()["state"] is None)
        r = c.get("/api/plugins/muses-canvas/state")
        check("GET /state with the query the gateway forwards ('token' stripped, no ct) → 401", r.status_code == 401)
        r = c.get("/api/plugins/muses-canvas/state", params={"token": tok})
        check("legacy ?token= is still honoured when it reaches the module (in-process mount)", r.status_code == 200)
        check("the canvas token key is not one of the gateway's stripped query names",
              mod.TOKEN_KEY == "ct" and mod.TOKEN_KEY not in {"token", "ticket", "internal", "display_ticket", "attach", "profile"})

        # 4. State round-trip lands in the muses directory only.
        payload = {"shapes": [{"id": "shape:a", "type": "geo", "x": 1, "y": 2, "props": {}}], "assets": []}
        r = c.post("/api/plugins/muses-canvas/state", params={"ct": tok}, json=payload)
        check("POST /state → 200", r.status_code == 200 and r.json()["ok"] is True)
        check("state.json written under profiles/muses/canvas", (board / "state.json").is_file())
        check("decoy default board has no state.json", not (home / "canvas" / "state.json").exists())
        r = c.get("/api/plugins/muses-canvas/state", params={"ct": tok})
        check("GET /state returns the saved shapes", r.json()["state"]["shapes"][0]["id"] == "shape:a")
        r = c.post("/api/plugins/muses-canvas/state", params={"ct": tok}, json={"nope": 1})
        check("POST /state without shapes[] → 400", r.status_code == 400)
        r = c.request("DELETE", "/api/plugins/muses-canvas/state", params={"ct": tok})
        check("DELETE /state removes it", r.status_code == 200 and not (board / "state.json").exists())

        # 5. Asset upload/read lands in the muses assets dir only.
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
        r = c.post("/api/plugins/muses-canvas/asset", params={"ct": tok, "name": "paste-test.png"},
                   files={"file": ("paste-test.png", io.BytesIO(png), "image/png")})
        check("POST /asset → 200 with name", r.status_code == 200 and r.json()["name"] == "paste-test.png")
        check("the asset URL handed back carries the token as ct, never as token",
              "?ct=" in r.json()["url"] and "?token=" not in r.json()["url"], r.json().get("url", ""))
        check("asset stored under profiles/muses/canvas/assets", (board / "assets" / "paste-test.png").read_bytes() == png)
        check("decoy default board has no assets dir", not (home / "canvas" / "assets").exists())
        r = c.get("/api/plugins/muses-canvas/asset/paste-test.png", params={"ct": tok})
        check("GET /asset/{name} returns the original bytes", r.status_code == 200 and r.content == png)
        r = c.get("/api/plugins/muses-canvas/asset/..%2F.asset-secret", params={"ct": tok})
        check("GET /asset with traversal-ish name → 404 (no secret leak)", r.status_code == 404)

        # 6. Signing isolation: a token minted by another board (same code, other root+secret)
        #    is rejected here, and ours is rejected there.
        other_home = tmp / "other"
        make_board(other_home, "OTHER-BOARD")
        other = load_api(other_home, "hermes_dashboard_plugin_muses-canvas_other")
        other_app = FastAPI()
        other_app.include_router(other.router, prefix="/api/plugins/muses-canvas")
        oc = TestClient(other_app)
        other_tok = as_home(other_home, lambda: oc.get("/api/plugins/muses-canvas/token").json()["token"])
        r = as_home(home, lambda: c.get("/api/plugins/muses-canvas/state", params={"ct": other_tok}))
        check("token from another board → 401 here", r.status_code == 401)
        r = as_home(other_home, lambda: oc.get("/api/plugins/muses-canvas/state", params={"ct": tok}))
        check("our token → 401 on the other board", r.status_code == 401)
        if SIBLING_DEFAULT_API.is_file():
            spec = importlib.util.spec_from_file_location("hermes_dashboard_plugin_hermes-canvas", SIBLING_DEFAULT_API)
            sib = importlib.util.module_from_spec(spec)
            sys.modules["hermes_dashboard_plugin_hermes-canvas"] = sib
            spec.loader.exec_module(sib)
            sib_app = FastAPI()
            sib_app.include_router(sib.router, prefix="/api/plugins/hermes-canvas")
            sc = TestClient(sib_app)
            sib_tok = as_home(home, lambda: sc.get("/api/plugins/hermes-canvas/token").json()["token"])
            r = as_home(home, lambda: c.get("/api/plugins/muses-canvas/state", params={"ct": sib_tok}))
            check("hermes-canvas (default board) token → 401 on muses board", r.status_code == 401)
            r = as_home(home, lambda: sc.get("/api/plugins/hermes-canvas/state", params={"token": tok}))
            check("muses board token → 401 on hermes-canvas default board", r.status_code == 401)
        os.environ["HERMES_HOME"] = str(home)

        # 7. Proposals + heartbeat + status light.
        (board / "proposals").mkdir()
        prop = {"id": "p1", "ops": [{"op": "add", "shape": {"id": "shape:n", "type": "text"}}], "createdAt": "2026-12-21T00:00:00Z"}
        (board / "proposals" / "p1.json").write_text(json.dumps(prop), encoding="utf-8")
        (board / "proposals" / ".torn.json.tmp").write_text("{", encoding="utf-8")
        (board / "session-status.json").write_text(json.dumps({"state": "done", "detail": "ok"}), encoding="utf-8")
        r = c.get("/api/plugins/muses-canvas/proposals", params={"ct": tok})
        body = r.json()
        check("GET /proposals lists the pending proposal", r.status_code == 200 and [p["id"] for p in body["proposals"]] == ["p1"])
        check("GET /proposals carries the session status light", body["status"] and body["status"]["state"] == "done")
        check("GET /proposals writes last-poll.json (heartbeat) under muses board",
              (board / "last-poll.json").is_file() and not (home / "canvas" / "last-poll.json").exists())
        r = c.post("/api/plugins/muses-canvas/proposals/p1/ack", params={"ct": tok})
        check("POST /proposals/{id}/ack deletes the file", r.status_code == 200 and not (board / "proposals" / "p1.json").exists())
        r = c.post("/api/plugins/muses-canvas/proposals/bad%20id/ack", params={"ct": tok})
        check("POST /proposals/{bad id}/ack → 400", r.status_code == 400)

        # 8. Board owner registration.
        r = c.post("/api/plugins/muses-canvas/link", params={"ct": tok}, json={"session_id": "local-abc123"})
        check("POST /link → 200 and links.json under muses board",
              r.status_code == 200 and json.loads((board / "links.json").read_text())["session_id"] == "local-abc123"
              and not (home / "canvas" / "links.json").exists())
        r = c.post("/api/plugins/muses-canvas/link", params={"ct": tok}, json={"session_id": "../x"})
        check("POST /link with bad session_id → 400", r.status_code == 400)

        # 9. Status names the board.
        s = c.get("/api/plugins/muses-canvas/status").json()
        check("/status reports board=muses and the profiles/muses/canvas path",
              s["board"] == "muses" and s["board_dir"] == str(board) and s["canvas_exists"] is True)
        check("/status names the serving home and how it was served", s["home"] == str(home) and s["served_by"] == "in-process",
              s.get("home", "") + " " + s.get("served_by", ""))

        # 10. No route reaches any other profile's directory.
        for p in ("/api/plugins/muses-canvas/themis/view", "/api/plugins/muses-canvas/profiles/themis/canvas/view",
                  "/api/plugins/muses-canvas/../hermes-canvas/view"):
            r = c.get(p)
            check(f"no route for {p.split('/muses-canvas')[1]} → 404", r.status_code == 404)

        # 11. Read routes never write: secret untouched, no dirs created by reads.
        for f in ("state.json", "links.json", "last-poll.json", "session-status.json"):
            (board / f).unlink(missing_ok=True)
        import shutil
        shutil.rmtree(board / "assets")
        shutil.rmtree(board / "proposals")
        before = snapshot(board)
        c.get("/api/plugins/muses-canvas/view")
        c.get("/api/plugins/muses-canvas/token")
        c.get("/api/plugins/muses-canvas/state", params={"ct": tok})
        c.get("/api/plugins/muses-canvas/status")
        check("read routes (/view /token /state GET /status) change nothing on disk", snapshot(board) == before)
        check("existing .asset-secret is read, never rewritten",
              (board / ".asset-secret").read_bytes() == secret and (board / ".asset-secret").stat().st_mtime_ns == secret_before)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def _live_snapshot(board: Path) -> dict[str, tuple[int, int]]:
    """Board files minus the ones the user's own open page keeps writing (heartbeat, owner, status
    light) — those churn every few seconds from the live Webapp and say nothing about our reads."""
    volatile = {"last-poll.json", "links.json", "session-status.json"}
    return {k: v for k, v in snapshot(board).items() if k not in volatile}


def run_live(root: Path | None = None) -> None:
    """Read-only against the real board. No /proposals (heartbeat), no /link, no POST.

    *root* is the hermes root captured before run_isolated() (which leaves HERMES_HOME pointing
    at its scratch dir)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    root = root or Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes"))
    boards = {"muses": root / "profiles" / "muses" / "canvas", "default": root / "canvas"}
    before = {k: _live_snapshot(v) for k, v in boards.items()}
    mod = load_api(root, "hermes_dashboard_plugin_muses-canvas_live")
    app = FastAPI()
    app.include_router(mod.router, prefix="/api/plugins/muses-canvas")
    c = TestClient(app)
    r = c.get("/api/plugins/muses-canvas/view")
    size = len(r.content)
    check("LIVE /view → 200 serving the real muses canvas.html (≥3 MB)", r.status_code == 200 and size > 3_000_000, f"{size} bytes")
    tok = c.get("/api/plugins/muses-canvas/token").json()["token"]
    r = c.get("/api/plugins/muses-canvas/state", params={"ct": tok})
    check("LIVE GET /state → 200", r.status_code == 200, f"state={'present' if r.json().get('state') else 'null'}")
    s = c.get("/api/plugins/muses-canvas/status").json()
    check("LIVE /status → board=muses", s["board"] == "muses", s["board_dir"])
    time.sleep(0.05)
    check("LIVE: muses canvas dir unchanged (no file created/modified)", _live_snapshot(boards["muses"]) == before["muses"])
    check("LIVE: default canvas dir unchanged", _live_snapshot(boards["default"]) == before["default"])


if __name__ == "__main__":
    live_root = Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes"))
    run_isolated()
    if "--live" in sys.argv:
        run_live(live_root)
    failed = [n for ok, n in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    sys.exit(1 if failed else 0)
