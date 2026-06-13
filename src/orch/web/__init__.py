"""HTTP surface for the Synchroverse companion (memory + notebook + spark bridge).

Stdlib-only (``http.server``) to match the orchestrator's zero-web-deps style.
The companion client (AIRI ``stage-web``) reads/writes per-character memory here
over plain JSON; the bus (``:6121``) remains the boundary for live events.
"""
from __future__ import annotations
