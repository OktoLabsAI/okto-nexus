"""What a persistent agent does now, from what its harness reports.

The harness says when it starts, asks its person something and ends. No model
runs for that. The terminal belongs to Nexus, so its output and its input
correct a report that never came, for example after an interruption.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

WORKING, ASKS, IDLE = STATES = ("working", "asks", "idle")
#: The harness reported nothing yet, or this version cannot report.
OPEN = "open"
#: No process of the agent runs.
OFF = "off"
#: A harness that works draws its progress all the time.
QUIET_SECONDS = 15.0
MAX_TASK_TEXT = 160


def terminal_state(reports: Iterable[tuple[str, float]], *, output_at: float, input_at: float,
                   now: float) -> tuple[str, float | None]:
    """``(state, since)`` of an open terminal. The latest report counts."""
    state, since = max(reports, key=lambda report: report[1], default=(OPEN, None))
    if state == ASKS:
        # An answer has no report of its own, but the harness then prints. A key
        # that only moves in the question does not start the work.
        answered = input_at > since and now - max(input_at, output_at) <= QUIET_SECONDS
        return (WORKING, input_at) if answered else (ASKS, since)
    if state == WORKING and now - max(since, output_at) > QUIET_SECONDS:
        return IDLE, output_at
    return state, since


def first_line(text, limit: int = MAX_TASK_TEXT) -> str | None:
    line = next((" ".join(part.split()) for part in str(text or "").splitlines() if part.strip()), None)
    return line if line is None or len(line) <= limit else line[:limit - 1].rstrip() + "…"


def typed_request(text) -> str | None:
    """What the person wrote. A harness also starts work with its own notes."""
    line = first_line(text)
    return None if line is None or line.startswith("<") or "received through Okto Nexus" in str(text) else line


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
