"""Persistent agents that a person drives in the harness's own terminal.

The harness owns the conversation. Nexus chooses the session identity before
the first start, so the same conversation can be resumed later.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from ..errors import ErrorCode, OktoNexusError

MAX_INSTRUCTIONS = 16_000
MIN_COLUMNS, MAX_COLUMNS = 20, 500
MIN_ROWS, MAX_ROWS = 5, 300

#: Harnesses that accept a session identity chosen by the caller.
HARNESS_LABELS = {"claude_code": "Claude Code", "pi": "Pi"}
PERMISSION_MODES = {
    "claude_code": ("manual", "acceptEdits", "plan", "auto"),
    "pi": (),
}

_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]{0,127}")


@dataclass(frozen=True)
class ConsoleProfile:
    agent_id: str
    workspace_id: str
    harness: str
    model: str | None = None
    instructions: str | None = None
    permission_mode: str | None = None


@dataclass(frozen=True)
class NativeSession:
    native_session_id: str
    agent_id: str
    workspace_id: str
    harness: str
    created_at: str
    last_opened_at: str


def _invalid(message: str, **details) -> OktoNexusError:
    return OktoNexusError(ErrorCode.VALIDATION_ERROR, message, details)


def validate_harness(value) -> str:
    if value not in HARNESS_LABELS:
        raise _invalid("Choose one of the supported harnesses.", supported=sorted(HARNESS_LABELS))
    return value


def validate_model(value) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    if not _MODEL.fullmatch(value):
        raise _invalid("The model name has characters that are not allowed.")
    return value


def validate_instructions(value) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    if len(value) > MAX_INSTRUCTIONS:
        raise _invalid(f"Instructions are limited to {MAX_INSTRUCTIONS} characters.")
    if "\x00" in value:
        raise _invalid("Instructions have a character that is not allowed.")
    return value


def validate_permission_mode(harness: str, value) -> str | None:
    value = value or None
    if value is not None and value not in PERMISSION_MODES[harness]:
        raise _invalid("This harness does not support that permission mode.",
                       supported=list(PERMISSION_MODES[harness]))
    return value


def validate_size(columns, rows) -> tuple[int, int]:
    if type(columns) is not int or type(rows) is not int:
        raise _invalid("The terminal size must use whole numbers.")
    return (min(max(columns, MIN_COLUMNS), MAX_COLUMNS), min(max(rows, MIN_ROWS), MAX_ROWS))


def agent_id_from_name(name) -> str:
    """Readable identity derived from the name the person typed."""
    plain = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:64].strip("-")
    if not slug:
        raise _invalid("Give the agent a name with at least one letter or number.")
    return slug


def harness_arguments(profile: ConsoleProfile, native_session_id: str, *, resume: bool) -> tuple[str, ...]:
    """Arguments after the executable. They never pass through a shell."""
    if profile.harness == "claude_code":
        arguments = ["--resume" if resume else "--session-id", native_session_id]
    elif profile.harness == "pi":
        # Pi opens the session with this identity, or creates it.
        arguments = ["--session-id", native_session_id]
    else:
        raise _invalid("Choose one of the supported harnesses.", supported=sorted(HARNESS_LABELS))
    if profile.model:
        arguments += ["--model", profile.model]
    if profile.permission_mode:
        arguments += ["--permission-mode", profile.permission_mode]
    if profile.instructions:
        # The heading keeps text such as "-x" or "notes.md" from being read as
        # an option or as a file name.
        arguments += ["--append-system-prompt", "Agent instructions:\n" + profile.instructions]
    return tuple(arguments)
