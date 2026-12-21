"""Where this plugin's board and profile are — the vocabulary shared by the agent half.

One package, one install, one board — ``<hermes root>/profiles/muses/plugins/muses-canvas``:

* the muses profile's own manager loads it and registers the tools and hooks, because the profile
  whose manager loads it is the board's own;
* the Webapp reaches its dashboard + desktop halves through the muses plugin host: the gateway
  forwards ``?profile=muses`` requests for this plugin to that profile's own copy (the profile's
  copy wins a same-name conflict with anything in ``<root>/plugins``).

The agent half is gated on that one fact (``agent_half_active``): the same code registers nothing
when any other profile's manager loads it, so the launch profile never holds canvas tools bound to
the muses board, nor a hook that could claim the board for one of its sessions.

The dashboard half (``dashboard/plugin_api.py``) keeps its own copy of the root derivation on
purpose: it is imported as a standalone module by the plugin host and must load without this package.
``tests/test_agent_gate.py`` asserts the two agree.
"""

from __future__ import annotations

import os
from pathlib import Path

try:  # the context-local home: a multiplexed gateway binds a profile scope, os.environ stays the launch home
    from hermes_constants import get_hermes_home
except Exception:  # isolated test server / Hermes core not on sys.path
    def get_hermes_home() -> Path:
        return Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))


#: The one profile whose board this plugin serves. Same constant as ``dashboard/plugin_api.py``;
#: a constant on purpose — never read from a request, an env var or a config flag.
BOARD_PROFILE = "muses"


def hermes_root(home: Path | None = None) -> Path:
    """The Hermes root: ``<root>/profiles/<name>`` unwraps to ``<root>``; a custom home that is not
    under a ``profiles/`` directory is its own root (mirrors the dashboard's ``_profile_root``)."""
    h = get_hermes_home() if home is None else Path(home)
    return h.parent.parent if h.parent.name == "profiles" else h


def board_dir(home: Path | None = None) -> Path:
    """The one board this plugin serves, from either half: ``<root>/profiles/muses/canvas``."""
    return hermes_root(home) / "profiles" / BOARD_PROFILE / "canvas"


def agent_half_active(home: Path | None = None) -> bool:
    """True only when the profile whose manager is loading this package IS the board's own profile.

    The loader calls ``register()`` under the loading profile's home, so this single comparison is
    what keeps the tools and hooks out of every other profile's sessions — the launch profile's
    included. Never widen this: not by request, env var or config.
    """
    h = get_hermes_home() if home is None else Path(home)
    return h.resolve() == board_dir(h).parent.resolve()
