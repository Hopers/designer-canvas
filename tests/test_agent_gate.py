#!/usr/bin/env python3
"""Location gate for the agent half of muses-canvas.

    <hermes root>/hermes-agent/venv/bin/python tests/test_agent_gate.py

The package is installed once, in the muses profile; nothing stops another home's manager from
loading a copy, so
``register()`` must register the tools and hooks ONLY when the profile loading it is the board's
own profile. This imports the real package the way ``plugins_loader`` does (package semantics,
a fresh module name, ``HERMES_HOME`` = a scratch home) and records what ``register()`` hands to
the plugin context.

Writes nothing outside a scratch directory that is removed on exit; never touches a real board.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PLUGIN_DIR = HERE.parent
API_FILE = PLUGIN_DIR / "dashboard" / "plugin_api.py"

RESULTS: list[tuple[bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((bool(cond), name if not detail else f"{name} — {detail}"))
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail else ""))


class Ctx:
    """What the loader hands a plugin: just enough to record the registrations."""

    def __init__(self) -> None:
        self.tools: list[dict[str, Any]] = []
        self.hooks: list[str] = []

    def register_tool(self, **kw: Any) -> None:
        self.tools.append(kw)

    def register_hook(self, name: str, callback: Any, **kw: Any) -> None:
        self.hooks.append(name)


def as_home(home: Path, fn: Any) -> Any:
    prev = os.environ.get("HERMES_HOME")
    os.environ["HERMES_HOME"] = str(home)
    try:
        return fn()
    finally:
        if prev is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = prev


def load_package(home: Path, tag: str):
    """Import the real ``__init__.py`` as a package under HERMES_HOME=*home*, the loader's way."""
    name = f"muses_canvas_gate_{tag}"
    for key in [k for k in sys.modules if k == name or k.startswith(name + ".")]:
        del sys.modules[key]
    spec = importlib.util.spec_from_file_location(
        name, PLUGIN_DIR / "__init__.py", submodule_search_locations=[str(PLUGIN_DIR)]
    )
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = name
    mod.__path__ = [str(PLUGIN_DIR)]  # type: ignore[attr-defined]
    sys.modules[name] = mod
    as_home(home, lambda: spec.loader.exec_module(mod))
    return mod


def registered(home: Path, tag: str) -> tuple[Ctx, Any, Any]:
    """Run ``register()`` under *home*; returns the context, the ``paths`` and ``agent`` submodules."""
    ctx = Ctx()
    mod = load_package(home, tag)
    as_home(home, lambda: mod.register(ctx))
    paths = importlib.import_module(f"{mod.__package__}.paths")
    agent = sys.modules.get(f"{mod.__package__}.agent")
    return ctx, paths, agent


def load_api(home: Path, module_name: str):
    """The dashboard half as the Webapp loads it: a standalone module, HERMES_HOME=*home*."""
    spec = importlib.util.spec_from_file_location(module_name, API_FILE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    as_home(home, lambda: spec.loader.exec_module(mod))
    return mod


def main() -> int:
    scratch = Path(tempfile.mkdtemp(prefix="muses-canvas-gate-"))
    try:
        muses_home = scratch / "profiles" / "muses"
        muses_home.mkdir(parents=True)
        board = muses_home / "canvas"  # deliberately never created: register() must not create it
        themis_home = scratch / "profiles" / "themis"
        themis_home.mkdir()
        other_root = scratch / "elsewhere"  # a custom HERMES_HOME that is not under profiles/
        other_root.mkdir()

        # ── 1. the muses home: the agent half is live ────────────────────────────────────────
        ctx, paths, agent = registered(muses_home, "muses")
        names = sorted(t["name"] for t in ctx.tools)
        check("muses home registers exactly the three canvas tools",
              names == ["canvas_propose", "canvas_read", "canvas_write"], ", ".join(names))
        check("…all under the muses-canvas toolset",
              bool(ctx.tools) and {t.get("toolset") for t in ctx.tools} == {"muses-canvas"},
              ", ".join(sorted({str(t.get("toolset")) for t in ctx.tools})))
        check("…and the four board<->session hooks",
              sorted(ctx.hooks) == ["on_session_end", "post_compaction", "post_llm_call", "pre_llm_call"],
              ", ".join(ctx.hooks))
        check("…each tool with a JSON schema and a callable handler",
              all(isinstance(t.get("schema"), dict) and callable(t.get("handler")) for t in ctx.tools))
        check("paths.board_dir() is the muses board",
              as_home(muses_home, paths.board_dir) == board, str(as_home(muses_home, paths.board_dir)))
        check("agent resolves the same board at call time",
              agent is not None and as_home(muses_home, agent._canvas_dir) == board)
        check("register() created nothing on disk",
              not board.exists() and not (muses_home / "canvas").exists())

        # ── 2. every other home: nothing at all ──────────────────────────────────────────────
        for label, home, tag in (
            ("launch home (nothing of ours is installed there)", scratch, "launch"),
            ("another profile's home", themis_home, "themis"),
            ("an unrelated custom home", other_root, "other"),
        ):
            ctx, _, _ = registered(home, tag)
            check(f"{label}: registers no tool and no hook",
                  not ctx.tools and not ctx.hooks, f"{len(ctx.tools)} tools, {len(ctx.hooks)} hooks")

        # ── 3. both halves name the same board, whichever home asks ─────────────────────────
        try:
            api = load_api(scratch, "muses_canvas_gate_dashboard")
            _, paths_launch, _ = registered(scratch, "launch_again")
            same = as_home(scratch, lambda: (paths_launch.board_dir(), api._canvas_dir()))
            check("launch home: agent vocabulary and dashboard agree on the board",
                  same == (board, board), " vs ".join(map(str, same)))
        except ImportError as exc:  # no FastAPI here (not the hermes venv): say so, don't hide it
            check("dashboard parity (needs the hermes venv: FastAPI)", False, str(exc)[:80])

        # ── 4. with Hermes core importable the gate reads the context-local home ──────────────
        try:
            from hermes_constants import get_hermes_home  # noqa: WPS433
        except Exception as exc:  # pragma: no cover
            check("hermes_constants importable (run with the hermes venv python)", False, str(exc)[:80])
        else:
            _, paths2, _ = registered(muses_home, "muses_core")
            check("gate agrees with hermes_constants.get_hermes_home()",
                  as_home(muses_home, lambda: (get_hermes_home(), paths2.agent_half_active())) == (muses_home, True))
            check("paths.board_dir() == <root>/profiles/muses/canvas under the launch home",
                  as_home(scratch, lambda: paths2.board_dir()) == board)
        # ── 5. the status hook: board owner only, first line as PLAIN text ──────────────────────
        agent_mod = registered(muses_home, "hooktext")[2]
        sid = "local-gate-test"

        def run_hook() -> dict:
            board.mkdir(parents=True, exist_ok=True)  # the test plays the page: it owns the board dir
            (board / "links.json").write_text(json.dumps({"session_id": sid}), encoding="utf-8")
            agent_mod._hook_post_llm_call(
                session_id=sid,
                assistant_response="\n\n**一个仓库**、`一个插件`、[一块板](https://example.test) *斜* __粗__ designer_canvas\n第二行",
            )
            return json.loads((board / "session-status.json").read_text(encoding="utf-8"))

        status = as_home(muses_home, run_hook)
        check("post_llm_call writes the board owner's status",
              status.get("state") == "done" and status.get("session_id") == sid, str(status)[:80])
        check("…with the first line as plain text (no markdown marks, underscores in words kept)",
              status.get("detail") == "一个仓库、一个插件、一块板 斜 粗 designer_canvas", str(status.get("detail")))

        def run_unbound() -> bool:
            (board / "links.json").write_text(json.dumps({"session_id": "local-someone-else"}), encoding="utf-8")
            os.remove(board / "session-status.json")
            agent_mod._hook_post_llm_call(session_id=sid, assistant_response="x")
            return (board / "session-status.json").exists()

        check("…and nothing for a session that is not the board owner", as_home(muses_home, run_unbound) is False)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)  # mkdtemp result: this test's own directory only

    failed = [name for ok, name in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} PASS" + (f", {len(failed)} FAIL" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
