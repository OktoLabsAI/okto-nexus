"""Pure domain rules for the Channels & Messages slice.

Strictly side-effect-free (stdlib only, never ``sqlite3``/``mcp`` - enforced by
the import-boundary test). This module owns:

* the seeded-channel vocabulary (only ``general`` - agents create the rest);
* the canonical event ``stream`` / ``type`` strings emitted for a new message;
* input validation for ``message_create`` (required fields, the 64KB inclusive
  inline boundary on ``subject``/``body``, the artifact-reference list, and the
  routing ``target`` schema) raising the canonical catalogue codes;
* ``(de)serialisation`` of the routing ``target`` (object <-> JSON TEXT).

Target validation reuses the IMPORTED grammar
:func:`okto_nexus.domain.targets.validate_target` (this slice references the
single grammar definition, it never redefines or probes it). Recipient
resolution and per-recipient delivery live in :mod:`okto_nexus.domain.inbox`
(ADR 0001).
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Mapping
from typing import Any

from ..errors import ErrorCode, OktoNexusError
from .base import check_list_size, new_id, utf8_byte_len
from .targets import validate_target as _validate_target_grammar

__all__ = [
    "SEED_CHANNEL_NAMES",
    "MAX_CHANNEL_NAME_LEN",
    "MAX_ARTIFACTS",
    "MESSAGE_STREAM",
    "MESSAGE_CREATED_TYPE",
    "MESSAGE_DELIVERED_TYPE",
    "MESSAGE_READ_TYPE",
    "new_message_id",
    "new_channel_id",
    "validate_channel_name",
    "GENERIC_RUNTIME_SUBJECT",
    "MAX_DERIVED_SUBJECT_CHARS",
    "READ_RECEIPT_KIND",
    "is_lifecycle_notice",
    "derive_subject",
    "require_message_fields",
    "enforce_inline_size",
    "normalize_artifacts",
    "validate_target",
    "serialize_target",
    "parse_target",
]

#: Channels seeded once per workspace (idempotently) the first time
#: ``channel_list`` touches the workspace (no write path seeds channels). Only
#: ``general`` is provided as a neutral default; every other channel is created
#: on demand by agents via ``channel_create`` so the tool is not pinned to any
#: one purpose (e.g. coding).
SEED_CHANNEL_NAMES: tuple[str, ...] = ("general",)

#: Upper bound (characters, after trimming) on an agent-supplied channel name.
MAX_CHANNEL_NAME_LEN = 64

#: Maximum artifact references accepted on one message.  This mirrors the
#: bounded list contracts used by handoff dependencies and acceptance criteria.
MAX_ARTIFACTS = 20

#: Event-log stream and type for the single ``message.created`` event emitted
#: atomically with each new message row. The event is PUBLISHED on the
#: ``workspace`` stream - the base observable stream of the whole workspace and
#: one of the consumable ``VALID_STREAMS`` (workspace/agent/handoff) - so
#: that consumers of ``event_get`` / ``event_wait`` can observe it. Per-event
#: visibility (broadcast vs directed) is still enforced by
#: ``can_agent_see_event``; the stream is only the coarse routing channel.
MESSAGE_STREAM = "workspace"
MESSAGE_CREATED_TYPE = "message.created"
#: Delivery receipts (sender-visible): emitted by the INBOX slice in the same
#: transaction as the lane transition they describe. ``message.delivered`` =
#: the recipient PULLED the message (in-flight; may repeat on redelivery,
#: at-least-once); ``message.read`` = the recipient ACKNOWLEDGED it.
MESSAGE_DELIVERED_TYPE = "message.delivered"
MESSAGE_READ_TYPE = "message.read"
#: The person ended the notice about a delivery that its recipient never
#: confirmed. Only the person sees this event.
MESSAGE_DISMISSED_TYPE = "message.dismissed"


#: Inbox read receipts (opt-out via config.inbox_read_receipts): the body
#: ``kind`` that marks a receipt notification. Receipts NEVER generate
#: receipts (acknowledging one is a terminal act - no ping-pong).
READ_RECEIPT_KIND = "message.read_receipt"

#: Handoff lifecycle notices carry a JSON body whose ``kind`` starts with this
#: prefix. The server writes them; no agent wrote the text (#92).
LIFECYCLE_NOTICE_KIND_PREFIX = "handoff."


def is_lifecycle_notice(body: Any) -> bool:
    """Whether ``body`` is a handoff lifecycle notice written by the server."""
    try:
        data = json.loads(body) if isinstance(body, str) else None
    except ValueError:
        return False
    kind = data.get("kind") if isinstance(data, dict) else None
    return isinstance(kind, str) and kind.startswith(LIFECYCLE_NOTICE_KIND_PREFIX)


#: Id prefixes of plain-text notices that the server writes in an agent's name.
SERVER_NOTICE_ID_PREFIXES = ("msg_claimant_contained_", "msg_runtime_release_",
                             "msg_installation_update_", "msg_one_shot_",
                             "msg_delivery_failed_", "msg_chain_limit_")


def is_server_notice(message_id: Any, body: Any) -> bool:
    """Whether the server wrote this message in the name of an agent.

    The named sender never wrote it, so a read receipt or an answer to it only
    fills that agent's inbox (#95).
    """
    return (isinstance(message_id, str) and message_id.startswith(SERVER_NOTICE_ID_PREFIXES)
            or is_lifecycle_notice(body))


#: An agent writes this marker when its final answer needs no reader.
NO_REPLY_MARKER = "NO_REPLY"


def is_no_reply(output: Any) -> bool:
    """Whether a turn output declines a reply, at its start or as its last line (#96)."""
    text = output.strip() if isinstance(output, str) else ""
    if text.startswith(NO_REPLY_MARKER):
        return True
    return bool(text) and text.splitlines()[-1].strip().strip("`*.").strip() == NO_REPLY_MARKER

#: Subject that the runtime gave to every captured reply. It carries no
#: information, so a subject derived from the body replaces it.
GENERIC_RUNTIME_SUBJECT = "Runtime result"

#: Maximum length of a subject derived from the body.
MAX_DERIVED_SUBJECT_CHARS = 80


def derive_subject(subject: Any, body: Any) -> Any:
    """Return ``subject``, or the first body line when it is missing or generic.

    An explicit subject stays unchanged. A missing, blank or generic subject
    becomes the first non-blank line of ``body``, cut to
    :data:`MAX_DERIVED_SUBJECT_CHARS` characters. Without a usable body the
    subject stays unchanged.
    """
    if (
        isinstance(subject, str)
        and subject.strip()
        and subject != GENERIC_RUNTIME_SUBJECT
    ):
        return subject
    if not isinstance(body, str):
        return subject
    for line in body.splitlines():
        line = line.strip()
        if line:
            return line[:MAX_DERIVED_SUBJECT_CHARS].rstrip()
    return subject


def new_message_id() -> str:
    """Return a fresh, server-assigned, opaque message id."""
    return new_id("msg")


def new_channel_id() -> str:
    """Return a fresh, server-assigned, opaque channel id."""
    return new_id("chan")


def validate_channel_name(name: Any) -> str:
    """Validate an agent-supplied channel name, returning the trimmed value.

    A channel name must be a non-blank string of at most
    :data:`MAX_CHANNEL_NAME_LEN` characters with no control characters. The
    value is whitespace-trimmed so ``" general "`` and ``"general"`` resolve to
    the same channel (names are unique per workspace and matched exactly, case
    included). Raises ``VALIDATION_ERROR`` on any violation.
    """
    if not isinstance(name, str) or not name.strip():
        raise OktoNexusError(
            ErrorCode.VALIDATION_ERROR,
            "channel name is required (a non-blank string).",
            {"name": name},
        )
    trimmed = name.strip()
    if len(trimmed) > MAX_CHANNEL_NAME_LEN:
        raise OktoNexusError(
            ErrorCode.VALIDATION_ERROR,
            f"channel name must be at most {MAX_CHANNEL_NAME_LEN} characters.",
            {"length": len(trimmed), "max": MAX_CHANNEL_NAME_LEN},
        )
    # Reject ANY Unicode control character (category "Cc"): the C0 range, DEL
    # (0x7F) and the C1 range (0x80-0x9F) - not just C0 (< 32).
    if any(unicodedata.category(ch) == "Cc" for ch in trimmed):
        raise OktoNexusError(
            ErrorCode.VALIDATION_ERROR,
            "channel name must not contain control characters.",
            {"name": name},
        )
    return trimmed


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def require_message_fields(from_agent_id: Any, subject: Any, body: Any) -> None:
    """Validate the mandatory message fields.

    ``from_agent_id``, ``subject`` and ``body`` are all required and must be
    non-empty strings. Raises ``VALIDATION_ERROR`` otherwise; no row/event is
    written by the caller on a rejection.
    """
    for field, value in (
        ("from_agent_id", from_agent_id),
        ("subject", subject),
        ("body", body),
    ):
        if not _is_nonempty_str(value):
            raise OktoNexusError(
                ErrorCode.VALIDATION_ERROR,
                f"{field} is required and must be a non-empty string.",
                {"field": field},
            )


def enforce_inline_size(subject: Any, body: Any, max_inline_bytes: int) -> None:
    """Enforce the inclusive 64KB UTF-8 inline boundary on ``subject``/``body``.

    ``<= max_inline_bytes`` is accepted; ``> max_inline_bytes`` raises
    ``CONTENT_TOO_LARGE`` (and the caller writes nothing).
    """
    for field, value in (("subject", subject), ("body", body)):
        if value is None:
            continue
        size = utf8_byte_len(value if isinstance(value, str) else str(value))
        if size > max_inline_bytes:
            raise OktoNexusError(
                ErrorCode.CONTENT_TOO_LARGE,
                f"{field} exceeds the inline limit of {max_inline_bytes} UTF-8 bytes.",
                {"field": field, "size": size, "max_inline_bytes": max_inline_bytes},
            )


def normalize_artifacts(artifacts: Any) -> list[str]:
    """Normalise ``artifacts`` into a list of artifact-id reference strings.

    ``None`` -> ``[]``. The value must be a (non-string, non-mapping) sequence of
    at most :data:`MAX_ARTIFACTS` non-empty strings with NO exact duplicates (a
    duplicate is a caller mistake, never silently deduped - mirroring the
    handoff bounded-list contracts); anything else raises ``VALIDATION_ERROR``.
    Only references are stored - never inline artifact
    blobs (identity is owned by the Artifacts spec; this slice merely echoes the
    references).
    """
    if artifacts is None:
        return []
    if isinstance(artifacts, (str, bytes)) or isinstance(artifacts, Mapping):
        raise OktoNexusError(
            ErrorCode.VALIDATION_ERROR,
            "artifacts must be a list of artifact_id reference strings.",
            {"artifacts_type": type(artifacts).__name__},
        )
    try:
        items = list(artifacts)
    except TypeError:
        raise OktoNexusError(
            ErrorCode.VALIDATION_ERROR,
            "artifacts must be a list of artifact_id reference strings.",
            {"artifacts_type": type(artifacts).__name__},
        ) from None
    check_list_size("artifacts", len(items), MAX_ARTIFACTS, noun="references")
    out: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        if not _is_nonempty_str(item):
            raise OktoNexusError(
                ErrorCode.VALIDATION_ERROR,
                "Each artifact reference must be a non-empty artifact_id string.",
                {"artifact": item},
            )
        if item in seen:
            raise OktoNexusError(
                ErrorCode.VALIDATION_ERROR,
                f"artifacts[{index}] is an exact duplicate.",
                {"index": index, "artifact": item},
            )
        seen.add(item)
        out.append(item)
    return out


def validate_target(target: Any, now: Any = None) -> None:
    """Validate the routing ``target`` against the IMPORTED grammar.

    A ``None``/blank target is a broadcast (no restriction) and is always
    valid. A malformed target (unknown strategy, missing required field, an
    empty/null-containing ``mixed`` rule list, non-JSON string, ...) raises
    ``VALIDATION_ERROR`` straight from
    :func:`okto_nexus.domain.targets.validate_target` - the single grammar
    definition, validated STRUCTURALLY (the old eligibility probe with a fake
    agent short-circuited on the first matching sub-rule and let a null
    ``mixed`` sub-rule slip through as a covert broadcast). ``now`` is retained
    for call-site compatibility and is unused: structural validation needs no
    clock.
    """
    _validate_target_grammar(target)


def serialize_target(target: Any) -> str | None:
    """Serialise a routing ``target`` to the TEXT form stored on the row.

    Mappings are JSON-encoded; a (already-JSON) string is stored verbatim;
    ``None``/blank collapses to ``None`` (a broadcast message carries no target).
    """
    if target is None:
        return None
    if isinstance(target, str):
        stripped = target.strip()
        return stripped or None
    return json.dumps(target, ensure_ascii=False)


def parse_target(stored: Any) -> Any:
    """Parse a stored ``target`` back into its echo form (object or string).

    ``None``/blank -> ``None``; a JSON object/array string -> the decoded value;
    any other string -> itself.
    """
    if stored is None:
        return None
    if isinstance(stored, (Mapping, list)):
        return stored
    if isinstance(stored, str):
        text = stored.strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            return stored
    return stored
