"""muses-canvas — the muses profile's infinite canvas in one package.

Webapp half (served to the Webapp by the muses plugin host: the page scopes every request with
``?profile=muses`` and the gateway forwards it here — nothing is installed in the launch home):
``dashboard/plugin_api.py`` → ``/api/plugins/muses-canvas/*`` and ``desktop/plugin.js`` → the
``/muses-canvas`` sidebar page.

Agent half (registered only when the muses profile's own manager loads this package):
``agent.py`` → ``canvas_read`` / ``canvas_propose`` / ``canvas_write`` and the four board<->session
hooks.

Both halves serve one directory, ``<root>/profiles/muses/canvas``, from the one install in
``<root>/profiles/muses/plugins/muses-canvas`` — see ``paths.agent_half_active``.
"""

from typing import Any

from .paths import agent_half_active, board_dir, BOARD_PROFILE  # noqa: F401  (board_dir/BOARD_PROFILE: the package's vocabulary)

__all__ = ["register"]


def register(ctx: Any) -> None:
    """Agent-side registration protocol (``plugins_loader`` requires the hook).

    Location decides the half. Under the muses profile this registers the tools and hooks; under
    the launch profile and under any other profile it returns before
    touching ``ctx`` — no tools, no hooks, nothing that could read another profile's ``canvas/``
    or claim the muses board for a session that is not muses.
    """
    if not agent_half_active():
        return
    from . import agent

    agent.register(ctx)
