"""The files that came with a message, as a harness on this machine reads them.

A message carries only references. The harness gets the path of each file, so
it can read the file with its own tools, also a picture or a PDF.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

#: What the dashboard writes when the person hands over work with files.
PERSON_REQUEST = "meta_harness.request"


@dataclass(frozen=True)
class MessageFile:
    artifact_id: str
    name: str
    media_type: str
    size_bytes: int
    path: str


def file_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    return f"{size / 1024:.0f} KB" if size < 1024 * 1024 else f"{size / 1024 / 1024:.1f} MB"


def files_text(files, *, missing: int = 0) -> str | None:
    """The list for the harness. ``missing`` files are not in Nexus any more."""
    lines = [f"- {' '.join(item.name.split())[:200]} ({item.media_type}, {file_size(item.size_bytes)}): {item.path}"
             for item in files]
    if lines:
        lines.insert(0, "Files that came with this. Read them at these paths and do not change them there:")
    if missing:
        lines.append("One more file is not available." if missing == 1 else f"{missing} more files are not available.")
    return "\n".join(lines) or None


def _fields(payload) -> dict:
    if not isinstance(payload, str) or not payload.lstrip().startswith("{"):
        return {}
    try:
        fields = json.loads(payload)
    except ValueError:
        return {}
    return fields if isinstance(fields, dict) else {}


def person_request(text: str, artifact_ids: list[str]) -> str | dict:
    """The payload of work from the person."""
    return {"kind": PERSON_REQUEST, "body": text, "artifacts": artifact_ids} if artifact_ids else text


def work_files(payload) -> list[str]:
    """The files that the payload of a handoff names."""
    found = _fields(payload).get("artifacts")
    return [item for item in found if isinstance(item, str) and item] if isinstance(found, list) else []


def request_words(payload) -> str | None:
    """The words of the person. Every other payload stays as its author wrote it."""
    fields = _fields(payload)
    if fields.get("kind") != PERSON_REQUEST:
        return payload
    return "\n\n".join(item for name in ("subject", "body") if isinstance(item := fields.get(name), str) and item) or None


def notice_with_work(body) -> str | None:
    """The handoff that a notice brings to this agent, when it is new work."""
    fields = _fields(body)
    found = fields.get("handoff_id") if fields.get("kind") == "handoff.directed" else None
    return found if isinstance(found, str) else None
