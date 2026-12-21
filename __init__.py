"""muses-canvas — dashboard + desktop halves only.

The backend lives in ``dashboard/plugin_api.py`` (mounted by the Webapp under
``/api/plugins/muses-canvas/``), the sidebar page in ``desktop/plugin.js``. This
module registers no tools and no hooks on purpose: the muses profile's own clone of
hermes-canvas is the agent half of this board (``canvas_read`` / ``canvas_propose`` /
the four board<->session hooks). It is present so the agent-side plugin loader has a
module to load; keep it empty.
"""

from typing import Any


def register(ctx: Any) -> None:
    """Agent-side registration protocol (``plugins_loader`` requires the hook): nothing to
    register — no tools, no hooks. The Webapp mounts the backend from
    ``dashboard/plugin_api.py`` and the sidebar page is ``desktop/plugin.js``."""
    return None
