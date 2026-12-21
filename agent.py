"""Agent half of muses-canvas: canvas_read / canvas_propose / canvas_write + four board<->session hooks.

Vendored from hermes-canvas 1.7.0 (https://github.com/Hopers/hermes-canvas-plugin, commit ec6839f,
MIT) on 2026-12-21 and maintained here since: the muses board is served by ONE plugin, muses-canvas,
and no longer borrows a clone of the default profile's hermes-canvas. Upstream fixes are
cherry-picked by hand, not pulled.

Registered only when the profile whose plugin manager loads this package is the board's own profile
(``muses``) — see ``paths.agent_half_active`` and ``__init__.register``. Every function below
resolves the board at call time as ``$HERMES_HOME/canvas`` (the context-local home of the calling
profile), so under the muses profile that is ``<hermes root>/profiles/muses/canvas``. Never call
these from another profile: they would read that profile's own ``canvas/`` directory.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

try:  # profile-safe home resolution (never hardcode ~/.hermes)
    from hermes_constants import get_hermes_home
except ImportError:  # standalone use outside a Hermes runtime
    import os

    def get_hermes_home() -> Path:
        return Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))


def _canvas_dir() -> Path:
    return get_hermes_home() / "canvas"


def canvas_write(html: str, check: bool = True) -> str:
    """Write a complete, self-contained canvas.html to the canvas dir.

    Accepts either a full HTML document or a JSON string of
    ``{"assets": [...], "shapes": [...]}`` — the JSON is wrapped in a
    minimal esm.sh-powered shell (needs network at view time). The
    preferred route is editing demo/canvas.html's ``__INITIAL__`` segment
    directly (zero-network, zero build) and passing the full HTML here.
    """
    out_dir = _canvas_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "canvas.html"

    body = html.strip()
    if body.startswith("{"):
        payload = json.loads(body)
        html_doc = _minimal_shell(payload)
    elif body.lower().startswith("<!doctype") or body.lower().startswith("<html"):
        html_doc = body
    else:
        return json.dumps({
            "success": False,
            "error": "canvas_write expects a full HTML document or a JSON {assets,shapes} payload",
        })

    if check and "<script>" not in html_doc:
        return json.dumps({"success": False, "error": "refusing to write: no <script> found (not a canvas document?)"})

    out_path.write_text(html_doc, encoding="utf-8")
    # The board's saved state wins over __INITIAL__ on load, so a fresh write must drop it —
    # otherwise the agent's new board is invisible behind the user's last session.
    (out_dir / "state.json").unlink(missing_ok=True)
    return json.dumps({
        "success": True,
        "path": str(out_path),
        "bytes": out_path.stat().st_size,
        "hint": "tell the user to hit Refresh in the Desktop canvas page",
    }, ensure_ascii=False)


# Minimal quick-write shell. Plain string + .replace() — f-strings and JS
# braces do not mix. This variant loads the engine from esm.sh, so it is
# only a fallback (the zero-network route is editing demo/canvas.html's
# __INITIAL__ segment — see README "Making boards").
_MINIMAL_SHELL = """<!DOCTYPE html>
<html lang="zh" data-theme="dark">
<head><meta charset="utf-8">
<style>
  html, body { height: 100%; margin: 0; background: #0a0a0a; }
  #canvas { position: absolute; inset: 0; }
</style>
</head>
<body>
<div id="canvas"></div>
<script>window.__INITIAL__ = __INIT_JSON__;</script>
<script type="module">
  // Pinned deps so tldraw shares the exact React instance we render with
  // (a second React copy = hooks break silently, canvas renders empty).
  const R = 'https://esm.sh/react@18.3.1';
  const RD = 'https://esm.sh/react-dom@18.3.1';
  const TL = 'https://esm.sh/@tldraw/tldraw@3.13.0?deps=react@18.3.1,react-dom@18.3.1';
  const mount = document.getElementById('canvas');
  mount.textContent = 'loading engine from esm.sh...';
  try {
    const React = await import(R);
    const { createRoot } = await import(RD + '/client');
    const { Tldraw } = await import(TL);
    createRoot(mount).render(React.createElement(Tldraw, {
      onMount: (editor) => {
        window.__CANVAS_EDITOR__ = editor;
        const init = window.__INITIAL__;
        if (init && Array.isArray(init.assets) && init.assets.length) editor.createAssets(init.assets);
        if (init && Array.isArray(init.shapes) && init.shapes.length) editor.createShapes(init.shapes);
      }
    }));
  } catch (e) {
    mount.textContent = 'canvas boot failed: ' + e.message;
  }
</script>
</body>
</html>"""


def _minimal_shell(payload: dict[str, Any]) -> str:
    init = json.dumps(payload, ensure_ascii=False)
    return _MINIMAL_SHELL.replace("__INIT_JSON__", init)


# ---- 读板面（canvas_read）----
# 此前 agent 只能盲写：canvas_write 整板覆盖，写完看不见用户后来画了什么。
# 这三个函数把「现在板上有什么」压成摘要还给 agent，add/update/delete 才有依据。
def _load_state() -> dict | None:
    try:
        return json.loads((_canvas_dir() / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _load_initial() -> dict | None:
    """state.json 被 canvas_write 删掉时，回落到 agent 上次写的 __INITIAL__。"""
    try:
        html = (_canvas_dir() / "canvas.html").read_text(encoding="utf-8")
    except OSError:
        return None
    marker = "window.__INITIAL__ = "
    i = html.find(marker)
    if i < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(html[i + len(marker):])
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _shape_text(shape: dict) -> str:
    if shape.get("label"):
        return str(shape["label"])[:80]
    rt = (shape.get("props") or {}).get("richText")
    if isinstance(rt, dict):
        out: list[str] = []

        def walk(node: Any) -> None:
            if not isinstance(node, dict):
                return
            if node.get("type") == "text" and isinstance(node.get("text"), str):
                out.append(node["text"])
            for child in node.get("content") or []:
                walk(child)

        walk(rt)
        return "".join(out)[:80]
    return ""


def _measured(s: dict, props: dict) -> tuple:
    """(x, y, w, h, exact) —— 优先用画布存的实测边界 meta.mb。

    shape 顶层没有 w/h；text 的 props.w 是折行宽度（autoSize 默认 8）、props.h 不存在，
    直接读 props 会得到「宽 8 高 0」的假值，还会让整板 bounds 被低估。
    """
    mb = (s.get("meta") or {}).get("mb")
    if isinstance(mb, (list, tuple)) and len(mb) == 4 and all(isinstance(v, (int, float)) for v in mb):
        return float(mb[0]), float(mb[1]), float(mb[2]), float(mb[3]), True
    return (float(s.get("x") or 0), float(s.get("y") or 0),
            float(props.get("w") or 0), float(props.get("h") or 0), False)


def _terminal(term: Any, ox: float, oy: float) -> tuple[str, Any] | None:
    """箭头端点 → ("xy", [x, y]) 页面绝对坐标，或 ("shape", boundShapeId)；读不出给 None。

    tldraw 的端点是相对 shape 原点（s.x/s.y，不是 bbox）的；绑定型端点没有 x/y，只给目标 id。"""
    if not isinstance(term, dict):
        return None
    if term.get("boundShapeId") or term.get("type") == "binding":
        return ("shape", str(term.get("boundShapeId")))
    if isinstance(term.get("x"), (int, float)) and isinstance(term.get("y"), (int, float)):
        return ("xy", [round(ox + term["x"]), round(oy + term["y"])])
    return None


def _thin_points(segments: Any, step: int = 3, cap: int = 40) -> tuple[list[list[float]], int]:
    """手绘/直线的点列抽稀：跨所有 segment 每 step 个取 1 个、上限 cap。返回 (相对 shape 的点, 总点数)。

    点在 tldraw 里是相对 shape 原点的 {x,y}（旧版是 [x,y]），这里先不加上原点，由调用方加。"""
    pts: list[list[float]] = []
    ends: list[bool] = []  # True = 段端点（起点/终点），名额满了也不可被挤掉——终点就是指向
    n = 0
    if not isinstance(segments, list):
        return pts, 0

    def _push(p: list[float], is_end: bool) -> None:
        if len(pts) < cap:
            pts.append([float(p[0]), float(p[1])])
            ends.append(is_end)
            return
        if not is_end:
            return
        for j in range(len(pts) - 1, -1, -1):  # 满了但这是端点：顶掉最近一个中间点
            if not ends[j]:
                pts[j] = [float(p[0]), float(p[1])]
                ends[j] = True
                return

    for seg in segments:
        raw = (seg.get("points") if isinstance(seg, dict) else None) or []
        clean: list[list[float]] = []
        for p in raw:
            if isinstance(p, dict):
                px, py = p.get("x"), p.get("y")
            elif isinstance(p, (list, tuple)) and len(p) >= 2:
                px, py = p[0], p[1]
            else:
                continue
            if isinstance(px, (int, float)) and isinstance(py, (int, float)):
                clean.append([px, py])
        if not clean:
            continue
        # 每段：起点必留、每 step 个取一个、终点必留（短笔画的终点就是指向，不能被抽掉）
        _push(clean[0], True)
        n += 1
        for i, p in enumerate(clean[1:-1], start=1):
            if i % step == 0:
                _push(p, False)
            n += 1
        if len(clean) > 1:
            _push(clean[-1], True)
            n += 1
    return pts, n


def _asset_file(asset: Any) -> str | None:
    """asset 的落盘文件名：meta.serverUrl 的最后一段（去 query），没有就 None。"""
    if not isinstance(asset, dict):
        return None
    url = (asset.get("meta") or {}).get("serverUrl") or (asset.get("props") or {}).get("src") or ""
    if not isinstance(url, str) or "/" not in url:
        return None
    tail = url.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]
    return tail or None


def _summarize(shapes: list, assets: Any = None) -> dict:
    by_type: dict[str, int] = {}
    marks: list[dict] = []
    images: list[dict] = []
    asset_map: dict[str, dict] = {}
    if isinstance(assets, list):
        for a in assets:
            if isinstance(a, dict) and a.get("id"):
                asset_map[str(a["id"])] = a
    xs: list[float] = []
    ys: list[float] = []
    xe: list[float] = []
    ye: list[float] = []
    for s in shapes:
        if not isinstance(s, dict):
            continue
        t = str(s.get("type") or "?")
        by_type[t] = by_type.get(t, 0) + 1
        props = s.get("props") or {}
        x, y, w, h, exact = _measured(s, props)
        # 箭头端点 / 手绘轨迹相对的是 shape 原点，不是 bbox
        ox, oy = float(s.get("x") or 0), float(s.get("y") or 0)
        # 没测过的文字不报假尺寸：w/h 给 None，且不参与 bounds 计算
        unknown_text = (not exact) and t == "text"
        xs.append(x); ys.append(y)
        xe.append(x if unknown_text else x + w)
        ye.append(y if unknown_text else y + h)
        row = {
            "id": s.get("id"), "x": round(x), "y": round(y),
            "w": None if unknown_text else round(w),
            "h": None if unknown_text else round(h),
        }
        if t == "image":
            img = {**row, "asset": props.get("assetId")}
            a = asset_map.get(str(props.get("assetId")))
            if a:
                img["file"] = _asset_file(a)
                ap = a.get("props") or {}
                if isinstance(ap.get("w"), (int, float)) and isinstance(ap.get("h"), (int, float)):
                    img["natural"] = [ap["w"], ap["h"]]
            images.append(img)
            continue
        m = {**row, "t": t, "text": _shape_text(s)}
        if s.get("label"):
            m["label"] = str(s["label"])[:80]
        for k in ("color", "size", "font", "fill", "dash"):
            if props.get(k) not in (None, ""):
                m[k] = props[k]
        if t == "geo":
            m["geo"] = props.get("geo")
        elif t == "arrow":
            st = _terminal(props.get("start"), ox, oy)
            en = _terminal(props.get("end"), ox, oy)
            if st:
                m["from"] = st[1] if st[0] == "shape" else st[1]
            if en:
                m["to"] = en[1]
            if st and en and st[0] == "xy" and en[0] == "xy":
                m["d"] = [st[1][0], st[1][1], en[1][0], en[1][1]]
            if props.get("arrowheadEnd") and props["arrowheadEnd"] != "none":
                m["head"] = props["arrowheadEnd"]
        elif t in ("draw", "line"):
            pts, n = _thin_points(props.get("segments"))
            if pts:
                m["pts"] = [[round(ox + px), round(oy + py)] for px, py in pts]
            m["n"] = n
        marks.append(m)
    marks.sort(key=lambda m: (m["y"], m["x"]))
    return {
        "total": len(shapes),
        "by_type": by_type,
        "bounds": {
            "x": round(min(xs)) if xs else 0,
            "y": round(min(ys)) if ys else 0,
            "w": round(max(xe) - min(xs)) if xe else 0,
            "h": round(max(ye) - min(ys)) if ye else 0,
        },
        "images": images[:20],
        "images_truncated": max(0, len(images) - 20),
        "marks": marks[:60],
        "marks_truncated": max(0, len(marks) - 60),
    }


def canvas_read() -> str:
    """Board summary for the agent: counts, bounds, every mark's geometry (geo boxes with style,
    arrows with absolute endpoints / bound targets, freehand strokes with thinned point trails),
    image refs with their server file names, and pending proposals. This is the ONLY read path
    for hand-drawn annotations — the canvas has no 「回传画布」 button any more."""
    state = _load_state()
    shapes = state.get("shapes") if isinstance(state, dict) else None
    source = "state.json"
    if not isinstance(shapes, list) or not shapes:
        shapes = (_load_initial() or {}).get("shapes") or []
        source = "__INITIAL__"
    pending = sorted(p.name[:-5] for p in (_canvas_dir() / "proposals").glob("*.json"))
    return json.dumps({
        "ok": True,
        "source": source,
        "saved_at": (state or {}).get("savedAt") if isinstance(state, dict) else None,
        **_summarize(shapes, (state.get("assets") if isinstance(state, dict) else None)),
        "pending_proposals": pending,
    }, ensure_ascii=False)


# ---- 提议层（canvas_propose）----
# 从 hermes-whiteboard 吸收「页面是唯一真相」，但去掉了人审（用户 2026-12-21 拍板：画布内容不是关键配置，
# 不必每件都接受）：改动写成 proposal 文件 → 画布 4s 轮询拉到后**直接应用进编辑器**并 ack → 签名轮询自动存板。
# 服务端绝不直写 state.json：页面内存里没有的 shape 会在下次存板时被页面覆盖掉。
MAX_OPS = 60
MAX_PENDING_PROPOSALS = 20
_OP_KINDS = ("add", "update", "delete")


def _bad_richtext(shape_or_patch: Any) -> bool:
    """text 的 richText 必须是 Tiptap doc 对象；传字符串时 tldraw 校验抛错、整块画布进错误边界——
    这道在服务端拦，别让坏 shape 到板上（实测 2026-12-21）。"""
    props = shape_or_patch.get("props") if isinstance(shape_or_patch, dict) else None
    return isinstance(props, dict) and "richText" in props and not isinstance(props["richText"], dict)


def _proposals_dir() -> Path:
    return _canvas_dir() / "proposals"


def canvas_propose(ops: Any = None, summary: str = "") -> str:
    """Apply a batch of board changes. The canvas polls proposals/ every 4s and applies them
    directly — no approval step. The file is only the transport; the canvas page stays the
    single source of truth and saves the result itself."""
    if not isinstance(ops, list) or not ops:
        return json.dumps({"success": False, "error": "ops must be a non-empty array"}, ensure_ascii=False)
    if len(ops) > MAX_OPS:
        return json.dumps({"success": False, "error": f"at most {MAX_OPS} ops per proposal"}, ensure_ascii=False)
    text = (summary or "").strip()[:200]
    if not text:
        return json.dumps({"success": False, "error": "summary is required (one line, what these changes do)"}, ensure_ascii=False)

    d = _proposals_dir()
    d.mkdir(parents=True, exist_ok=True)
    pending = [p for p in d.glob("*.json") if not p.name.startswith(".")]
    if len(pending) >= MAX_PENDING_PROPOSALS:
        return json.dumps({
            "success": False,
            "error": f"{len(pending)} proposals are still waiting to be applied; the canvas takes them within ~4s — retry after that",
            "pending": sorted(p.name[:-5] for p in pending),
        }, ensure_ascii=False)

    state = _load_state()
    known = {s.get("id") for s in (state or {}).get("shapes", []) if isinstance(s, dict)} if isinstance(state, dict) else set()
    if not known:
        known = {s.get("id") for s in ((_load_initial() or {}).get("shapes") or []) if isinstance(s, dict)}

    problems: list[str] = []
    clean: list[dict] = []
    for i, op in enumerate(ops):
        if not isinstance(op, dict):
            problems.append(f"ops[{i}] is not an object")
            continue
        kind = str(op.get("op") or "")
        if kind not in _OP_KINDS:
            problems.append(f"ops[{i}]: op must be add/update/delete")
            continue
        if kind == "add":
            shape = op.get("shape")
            if not isinstance(shape, dict) or not shape.get("type"):
                problems.append(f"ops[{i}]: add needs shape{{type,...}}")
                continue
            # add 撞 id 会静默覆盖：tldraw 的 createShapes 不报错，直接把板上那个形状换掉——
            # 无感落板后没有人审兜底，这道必须在服务端拦死。
            new_id = str(shape.get("id") or "")
            if new_id and new_id in known:
                problems.append(f"ops[{i}]: add id {new_id!r} is already on the board — use update, or drop the id and let the canvas mint one")
                continue
            if _bad_richtext(shape):
                problems.append(f"ops[{i}]: text richText must be a Tiptap doc object, not a string")
                continue
            clean.append({"op": "add", "shape": shape, "reason": str(op.get("reason") or "")[:120] or None})
            continue
        sid = str(op.get("id") or "")
        if not sid:
            problems.append(f"ops[{i}]: {kind} needs id")
            continue
        if known and sid not in known:
            problems.append(f"ops[{i}]: no shape {sid!r} on the board")
            continue
        if kind == "update":
            raw_patch = op.get("patch")
            patch = raw_patch if isinstance(raw_patch, dict) else {}
            if "props" not in patch and not any(k in patch for k in ("x", "y", "parentId", "opacity", "meta")):
                problems.append(f"ops[{i}]: update needs a patch with x/y/props/…")
                continue
            if _bad_richtext(patch):
                problems.append(f"ops[{i}]: text richText must be a Tiptap doc object, not a string")
                continue
            clean.append({"op": "update", "id": sid, "patch": patch, "reason": str(op.get("reason") or "")[:120] or None})
        else:
            clean.append({"op": "delete", "id": sid, "reason": str(op.get("reason") or "")[:120] or None})

    if problems:
        return json.dumps({
            "success": False,
            "error": "; ".join(problems[:6]),
            "hint": "call canvas_read first — it lists the ids currently on the board",
            "available_ids": sorted(i for i in known if i)[:40],
        }, ensure_ascii=False)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    pid = f"p-{stamp}-{secrets.token_hex(3)}"
    doc = {
        "id": pid,
        "summary": text,
        "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "ops": clean,
    }
    target = d / f"{pid}.json"
    tmp = target.with_name(f".{target.name}.part")
    tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)
    return json.dumps({
        "success": True,
        "id": pid,
        "ops": len(clean),
        "summary": text,
        "pending": len(pending) + 1,
        "hint": "the canvas polls every 4s and applies these directly; canvas_read afterwards confirms the result",
    }, ensure_ascii=False)


# ---- hooks：板↔会话联动 ----
# 设计取舍（用户 2026-11-25 拍板；2026-12-21 去掉「回传画布」按钮后收口为单一读路）：
#   · 不做 WS/长连接，维持现有轮询；状态灯搭 /proposals 的便车，零新增请求
#   · 画布没有回传按钮：板主会话每轮自动附带摘要；箭头端点 / 手绘轨迹 / 图片文件名走 canvas_read 直读 state.json
#   · 板主登记两条路：plugin.js 的 /link（宿主窗口拿到焦点会话时发）+ A 模式：本 profile 的本地聊天
#     会话在 pre_llm_call 里「谁开口谁认主」——画布常开在第二个窗口，那窗口没有焦点会话、/link 发
#     不出来，所以按「最后开口的 local 会话」自动登记；非 local 来源（a2a / telegram / cron /
#     subagent …）不改板主，免得后台会话抢走摘要与状态灯
#   · 不做隐藏会话：推理和回答都留在用户会话里
def _links_path() -> Path:
    return _canvas_dir() / "links.json"


def _status_path() -> Path:
    return _canvas_dir() / "session-status.json"


def _poll_path() -> Path:
    return _canvas_dir() / "last-poll.json"


def _canvas_alive(max_age: float = 15.0) -> bool:
    """画布是否真的开着：它每 4s 轮询一次 /proposals，服务端记时间戳。

    判据用「还在轮询」而不是「登记过」——关掉画布 ≈15s 内自动停止附带板面摘要，
    重开自动恢复，用户不用记得去解绑；换会话不打开画布也天然不带。"""
    doc = _read_json(_poll_path(), {})
    try:
        return (time.time() - float(doc.get("t") or 0)) <= max_age
    except Exception:
        return False


def _read_json(path: Path, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    os.replace(tmp, path)


def _link_session(session_id: str) -> None:
    """记住哪条会话在跟这块板对话；hook 只给这条会话自动带板面上下文。"""
    if not session_id:
        return
    path = _links_path()
    doc = _read_json(path, {})
    if not isinstance(doc, dict):
        doc = {}
    if doc.get("session_id") != session_id:
        doc.update({"session_id": session_id, "linkedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ")})
        doc.pop("board_hash", None)  # 换会话了，摘要要重新注入一次
        doc.pop("injected_at", None)
        _write_json(path, doc)


_MD_MARKS = re.compile(
    r"!\[[^\]]*\]\([^)]*\)"       # ![alt](url) -> gone
    r"|\[([^\]]+)\]\([^)]*\)"     # [text](url) -> text
    r"|```[\s\S]*?```"            # fenced block -> gone
    r"|`([^`]*)`"                 # `code` -> code
    r"|\*\*\*|___"                # bold+italic
    r"|\*\*|__"                   # bold
    r"|(?<!\w)\*|\*(?!\w)"        # italic * (never inside a word)
    r"|(?<!\w)_|_(?!\w)"          # italic _ (designer_canvas stays)
    r"|^\s{0,3}#{1,6}\s+"         # heading
    r"|^\s{0,3}>\s?"              # blockquote
    r"|^\s{0,3}[-*+]\s+"          # bullet
    r"|^\s{0,3}\d+\.\s+"          # numbered item
    r"|[ \t]{2,}",                # collapsed whitespace
    re.M,
)


def _plain_text(text: str) -> str:
    """Markdown -> plain text for the canvas AGENT strip, which renders text, not markdown."""
    out = _MD_MARKS.sub(lambda m: next((g for g in m.groups() if g), ""), text or "")
    return re.sub(r"[ \t]+", " ", out).strip()


def _set_status(state: str, detail: str = "", session_id: str = "") -> None:
    """状态灯的数据源：画布从 /proposals 里顺带读走。"""
    _write_json(_status_path(), {
        "state": state,
        "detail": _plain_text(detail)[:200],
        "session_id": session_id,
        "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
    })


def _snapshot_path() -> Path:
    return _canvas_dir() / "last-snapshot.json"


def _snapshot_shapes(shapes: list) -> dict:
    """id → 可比较的最小事实（类型/位置/尺寸/文字），用来算 delta。"""
    out: dict[str, dict] = {}
    for s in shapes:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id") or "")
        if not sid:
            continue
        props = s.get("props") or {}
        # 位置以 shape 的 x/y 为准（锚点），尺寸才用实测的 meta.mb——
        # 全信 mb 会让「只改坐标、没触发重测」的极端情况漏掉移动
        x = float(s.get("x") or 0)
        y = float(s.get("y") or 0)
        _mx, _my, w, h, _exact = _measured(s, props)
        out[sid] = {
            "t": str(s.get("type") or "?"),
            "x": round(x), "y": round(y),
            "w": round(w) if w else None,
            "h": round(h) if h else None,
            "text": _shape_text(s)[:80],
        }
    return out


def _board_delta(prev: dict, cur: dict, limit: int = 10) -> tuple[list[str], int]:
    """上一轮之后用户改了什么。

    比「现在长什么样」更能支撑「把刚那个挪回来」这类指令——快照只告诉我它在
    (384,235)，delta 才告诉我它原来在 (440,228)。"""
    lines: list[str] = []
    for sid, c in cur.items():
        p = prev.get(sid)
        if p is None:
            what = f"新增 {sid}（{c['t']}）@({c['x']},{c['y']})"
            if c["text"]:
                what += f"「{c['text'][:30]}」"
            lines.append(what)
            continue
        if abs(c["x"] - p["x"]) > 2 or abs(c["y"] - p["y"]) > 2:
            lines.append(f"{sid} 从 ({p['x']},{p['y']}) 挪到 ({c['x']},{c['y']})")
        if c["w"] and p["w"] and (c["w"] != p["w"] or c["h"] != p["h"]):
            lines.append(f"{sid} 尺寸 {p['w']}×{p['h']} → {c['w']}×{c['h']}")
        if c["text"] != p["text"]:
            lines.append(f"{sid} 文字改为「{c['text'][:30]}」")
    for sid, p in prev.items():
        if sid not in cur:
            what = f"删除 {sid}（{p['t']}）"
            if p["text"]:
                what += f"「{p['text'][:30]}」"
            lines.append(what)
    return lines[:limit], max(0, len(lines) - limit)


def _board_snapshot() -> tuple[str, str]:
    """(摘要文本, 指纹)。指纹没变就不重复注入——注入会写进用户消息，重复=白占上下文。"""
    state = _load_state()
    shapes = state.get("shapes") if isinstance(state, dict) else None
    if not isinstance(shapes, list) or not shapes:
        shapes = (_load_initial() or {}).get("shapes") or []
    s = _summarize(shapes, state.get("assets") if isinstance(state, dict) else None)
    pending = sorted(p.name[:-5] for p in (_canvas_dir() / "proposals").glob("*.json"))
    b = s["bounds"]
    by_type = ", ".join(f"{k} {v}" for k, v in sorted(s["by_type"].items())) or "空板"
    lines = [
        f"[canvas 自动附带] 板面 {s['total']} 个形状（{by_type}），范围 x{b['x']} y{b['y']} {b['w']}×{b['h']}",
    ]
    # delta：第一次没有基线就跳过（否则整板都会被报成「新增」）
    prev = _read_json(_snapshot_path(), {})
    cur = _snapshot_shapes(shapes)
    if isinstance(prev, dict) and prev:
        delta, extra = _board_delta(prev, cur)
        if delta:
            lines.append("用户改过板面（自上一轮）：")
            lines.extend("- " + d for d in delta)
            if extra:
                lines.append(f"- …另有 {extra} 处改动")
    _write_json(_snapshot_path(), cur)
    lines.append(f"待落板提案 {len(pending)} 条" + ("" if not pending else "：" + ", ".join(pending[:3]) + "（画布 4s 内自动应用）"))
    imgs = s["images"][:3]
    if imgs:
        lines.append("图片：" + "；".join(f"{i['id']} @({i['x']},{i['y']}) {i['w']}×{i['h']}" for i in imgs))
    texts = [m for m in s["marks"] if m.get("text")][:5]
    if texts:
        lines.append("文字：" + "；".join(f"{m['id']}「{str(m['text'])[:20]}」" for m in texts))
    # 箭头指向以前只有回传能读；现在直接进摘要。轨迹点太长只报条数，细节走 canvas_read
    arrows = [m for m in s["marks"] if m.get("t") == "arrow"]
    if arrows:
        def _tgt(m: dict) -> str:
            to = m.get("to")
            return to if isinstance(to, str) else f"({to[0]},{to[1]})" if isinstance(to, list) else "?"
        lines.append("箭头：" + "；".join(f"{m['id']} → {_tgt(m)}" for m in arrows[:6])
                     + (f"（另有 {len(arrows) - 6} 根）" if len(arrows) > 6 else ""))
    strokes = sum(s["by_type"].get(k, 0) for k in ("draw", "line"))
    if strokes:
        lines.append(f"手绘/直线 {strokes} 条（轨迹点见 canvas_read 的 pts）")
    lines.append("要改板：canvas_read 取全量 id → canvas_propose 直接落板（无需用户接受；别 canvas_write 整板覆盖，会盖掉用户的手改）。")
    digest = hashlib.sha1(json.dumps(
        [s["total"], s["by_type"], b, pending,
         [(m["id"], m["x"], m["y"], m.get("d"), m.get("to"), m.get("n")) for m in s["marks"]],
         [(i["id"], i["x"], i["y"]) for i in s["images"]]],
        sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
    return "\n".join(lines), digest


def _hook_pre_llm_call(**kw: Any) -> dict | None:
    """板主会话每轮自动附带板面摘要。

    A 模式（2026-12-21 用户拍板，泛用）：本 profile 的本地聊天（platform=local，即 WebApp 对话）
    「谁开口谁认主」——画布常开在第二个窗口，那窗口没有焦点会话、plugin.js 发不出 /link，
    所以在这里按「最后开口的本地会话」自动登记板主。非 local 来源（a2a / telegram / cron /
    subagent …）不改板主，免得后台会话抢走摘要与状态灯。plugin.js 的 /link 仍有效（显式登记）。
    """
    try:
        sid = str(kw.get("session_id") or "")
        if not sid:
            return None
        link = _read_json(_links_path(), {})
        if not isinstance(link, dict):
            link = {}
        if link.get("session_id") != sid and str(kw.get("platform") or "") == "local":
            _link_session(sid)  # A 模式：本地会话开口即认主
            link = _read_json(_links_path(), {})
            if not isinstance(link, dict):
                return None
        if link.get("session_id") != sid:
            return None
        if not _canvas_alive():
            return None  # 画布关着（或切到别的标签页）：别把板面塞进无关的对话
        _set_status("working", "", sid)
        context, digest = _board_snapshot()
        # 板没变就不重复注入；但隔太久（可能已被压缩掉）要重新给一次
        try:
            stale = (time.time() - float(link.get("injected_at") or 0)) > 600
        except Exception:
            stale = True
        if link.get("board_hash") == digest and not stale:
            return None
        link["board_hash"] = digest
        link["injected_at"] = time.time()
        _write_json(_links_path(), link)
        return {"context": context}
    except Exception:
        return None


def _hook_post_llm_call(**kw: Any) -> None:
    """一轮答完：状态灯转绿，并把回答首行带给画布。"""
    try:
        sid = str(kw.get("session_id") or "")
        link = _read_json(_links_path(), {})
        if not sid or not isinstance(link, dict) or link.get("session_id") != sid:
            return
        resp = kw.get("assistant_response")
        first = ""
        if isinstance(resp, str):
            first = next((ln.strip() for ln in resp.splitlines() if ln.strip()), "")
        _set_status("done", first[:120], sid)
    except Exception:
        pass


def _hook_on_session_end(**kw: Any) -> None:
    """失败/被打断才改状态——成功那轮已由 post_llm_call 写成 done。"""
    try:
        sid = str(kw.get("session_id") or "")
        link = _read_json(_links_path(), {})
        if not sid or not isinstance(link, dict) or link.get("session_id") != sid:
            return
        if kw.get("failed"):
            _set_status("error", str(kw.get("turn_exit_reason") or "失败"), sid)
        elif kw.get("interrupted"):
            _set_status("stopped", str(kw.get("turn_exit_reason") or "被打断"), sid)
    except Exception:
        pass


def _hook_post_compaction(**kw: Any) -> None:
    """压缩会换 session id（child_session_id ← old_session_id）。

    不跟着改的话，板主登记会在每次 /compress 之后静默失效——注入消失，用户得重新开画布。
    改完还要清指纹：摘要可能已经被压缩掉了，得重新给一次。"""
    try:
        old = str(kw.get("old_session_id") or "")
        new = str(kw.get("session_id") or "")
        if not old or not new or old == new:
            return
        link = _read_json(_links_path(), {})
        if not isinstance(link, dict) or link.get("session_id") != old:
            return
        link["session_id"] = new
        link["relabeledAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ")
        link.pop("board_hash", None)
        link.pop("injected_at", None)
        _write_json(_links_path(), link)
    except Exception:
        pass


def register(ctx: Any) -> None:
    ctx.register_tool(
        name="canvas_write",
        toolset="muses-canvas",
        schema={
            "name": "canvas_write",
            "description": (
                "Write the Muses infinite canvas (canvas.html) — whole-board rebuild; unlinks state.json. Preferred: pass the demo/canvas.html "
                "with its __INITIAL__ JSON segment swapped for your board (zero-network). Fallback: a "
                "bare JSON {assets,shapes} payload gets wrapped in a minimal esm.sh shell. The Desktop "
                "canvas page picks it up on Refresh."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "html": {
                        "type": "string",
                        "description": "Full HTML document, or JSON {assets:[],shapes:[]} string",
                    }
                },
                "required": ["html"],
            },
        },
        handler=lambda args, **kw: canvas_write(html=args.get("html", "")),
        check_fn=lambda: True,
        requires_env=[],
        description="Write the Muses infinite canvas",
        emoji="🎨",
    )
    ctx.register_tool(
        name="canvas_read",
        toolset="muses-canvas",
        schema={
            "name": "canvas_read",
            "description": (
                "Read what is currently on the Muses canvas (the muses profile's board): shape counts by type, board bounds, up to 60 "
                "marks (id, type, x/y/w/h, text, style incl. font; arrows with endpoints, strokes with point trails) and up to "
                "20 image refs (with server file names), plus any proposals not yet applied. "
                "Call this BEFORE canvas_propose — add/update/delete must target real shape ids."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
        handler=lambda args, **kw: canvas_read(),
        check_fn=lambda: True,
        requires_env=[],
        description="Read the current Muses canvas board",
        emoji="📖",
    )
    ctx.register_tool(
        name="canvas_propose",
        toolset="muses-canvas",
        schema={
            "name": "canvas_propose",
            "description": (
                "Apply canvas changes without rewriting the whole board. The canvas polls every 4s and applies "
                "them directly — no approval step; the summary is shown on the canvas as 「已落板」. Each op: "
                "{op:'add', shape:{type,x,y,props}}, {op:'update', id, patch:{x,y,props}}, "
                "{op:'delete', id}. Always canvas_read first — updates and deletes must name existing ids; "
                "a text shape's props.richText must be a Tiptap doc object, never a string. "
                "Text defaults to the plain sans font; set props.font only to pick another ('draw' is handwriting)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ops": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "add / update / delete operations, at most 60",
                    },
                    "summary": {
                        "type": "string",
                        "description": "One line shown on the canvas as 「已落板 — <summary>」: what these changes do",
                    },
                },
                "required": ["ops", "summary"],
            },
        },
        handler=lambda args, **kw: canvas_propose(ops=args.get("ops"), summary=args.get("summary", "")),
        check_fn=lambda: True,
        requires_env=[],
        description="Apply canvas changes (auto-applied by the canvas)",
        emoji="✏️",
    )
    # 板↔会话联动：板主（A 模式 = 最后开口的本地会话；plugin.js /link 亦可显式登记）每轮自动带板面摘要 + 状态灯
    ctx.register_hook("pre_llm_call", _hook_pre_llm_call)
    ctx.register_hook("post_llm_call", _hook_post_llm_call)
    ctx.register_hook("on_session_end", _hook_on_session_end)
    ctx.register_hook("post_compaction", _hook_post_compaction)
