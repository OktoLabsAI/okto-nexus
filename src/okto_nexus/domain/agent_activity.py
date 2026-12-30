"""What a persistent agent works on, from the words that started it."""

from __future__ import annotations

import json


def notice_handoff(body) -> str | None:
    """The handoff that a message of Nexus is about."""
    if not isinstance(body, str) or not body.startswith("{"):
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return None
    known = isinstance(data, dict) and str(data.get("kind", "")).startswith("handoff.")
    return data.get("handoff_id") if known and isinstance(data.get("handoff_id"), str) else None
