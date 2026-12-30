"""What a harness wrote about its own sessions, in the words of a person.

Each harness keeps one file of JSON lines for each session. A file can be very
large, so only its first and its last lines arrive here.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from ..errors import OktoNexusError
from .agent_activity import first_line, typed_request
from .agent_console import (
    PERMISSION_MODES,
    antigravity_model,
    validate_model,
    validate_thinking,
)

SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{7,127}")
#: Claude Code writes the name that this mode had before.
_MODES = {"default": "manual"}
#: Antigravity adds the time and the changed settings after the words of the person.
_ANTIGRAVITY_REQUEST = re.compile(r"<USER_REQUEST>\n(.*?)\n</USER_REQUEST>", re.DOTALL)


@dataclass(frozen=True)
class HarnessSession:
    session_id: str
    harness: str
    folder: str
    #: The title that the person or the harness gave to it.
    name: str | None
    #: What the person asked last.
    request: str | None
    model: str | None = None
    thinking: str | None = None
    permission_mode: str | None = None


def _text(content) -> str | None:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return next((part.get("text") for part in content
                     if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str)), None)
    return None


def _accepted(validate, value) -> str | None:
    """A setting that Nexus cannot pass on stays with the harness."""
    try:
        return validate(value) if isinstance(value, str) else None
    except OktoNexusError:
        return None


def _message(row: dict) -> dict:
    return row["message"] if isinstance(row.get("message"), dict) else {}


def _claude(rows: Iterable[dict], session_id: str, kept_in: str) -> HarnessSession | None:
    folders, title, generated, request, model, thinking, mode, started = [], None, None, None, None, None, None, None
    for row in rows:
        kind = row.get("type")
        if row.get("isSidechain"):
            continue
        if isinstance(row.get("cwd"), str):
            folders.append(row["cwd"])
        if kind == "custom-title":
            title = first_line(row.get("customTitle"))
        elif kind == "ai-title":
            generated = first_line(row.get("aiTitle"))
        elif kind == "permission-mode":
            mode = _MODES.get(row.get("permissionMode"), row.get("permissionMode"))
        elif kind == "last-prompt":
            request = typed_request(row.get("lastPrompt")) or request
        elif kind == "user":
            started = started or str(row.get("entrypoint") or "cli")
            if not row.get("isMeta"):
                request = typed_request(_text(_message(row).get("content"))) or request
        elif kind == "assistant":
            model = (_accepted(validate_model, row.get("requestedModel"))
                     or _accepted(validate_model, _message(row).get("model")) or model)
            thinking = _accepted(validate_thinking, row.get("effort")) or thinking
    # A program that calls Claude Code also leaves sessions. No person had them open.
    if not folders or started is None or started.startswith("sdk"):
        return None
    # The person can change the folder inside a session. It continues from the first one.
    folder = next((item for item in folders if re.sub(r"[^A-Za-z0-9]", "-", item) == kept_in), folders[0])
    return HarnessSession(session_id, "claude_code", folder, title or generated, request, model, thinking,
                          mode if mode in PERMISSION_MODES["claude_code"] else None)


def _codex(rows: Iterable[dict], session_id: str) -> HarnessSession | None:
    folder, person, name, request, model, thinking, mode = None, False, None, None, None, None, None
    for row in rows:
        kind, data = row.get("type"), row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if kind == "session_meta" and folder is None:  # A copy also has this row of its original, further down.
            folder = data.get("cwd")
            # A program or another conversation of Codex started the others. No person had them open.
            person = (isinstance(data.get("source"), str) and data["source"] not in ("exec", "mcp")
                      and data.get("thread_source") in (None, "user"))
        elif kind == "turn_context":
            model = _accepted(validate_model, data.get("model")) or model
            thinking = _accepted(validate_thinking, data.get("effort")) or thinking
            mode = _codex_mode(data)
        elif kind == "event_msg" and data.get("type") == "user_message":
            request = typed_request(data.get("message")) or request
        elif kind == "event_msg" and data.get("type") == "item_completed" and isinstance(data.get("item"), dict):
            if data["item"].get("type") == "UserMessage":
                request = typed_request(_text(data["item"].get("content"))) or request
        elif kind == "thread_name":
            name = first_line(row.get("name"))
    if not person or request is None or not isinstance(folder, str):
        return None
    return HarnessSession(session_id, "codex", folder, name, request, model, thinking, mode)


def _codex_mode(context: dict) -> str | None:
    """The mode of Nexus with the same sandbox and the same questions, when there is one."""
    sandbox = context.get("sandbox_policy")
    chosen = (sandbox.get("type") if isinstance(sandbox, dict) else None, context.get("approval_policy"))
    if chosen == ("workspace-write", "on-request"):
        return "auto" if context.get("approvals_reviewer") == "auto_review" else "acceptEdits"
    return {("read-only", "on-request"): "manual", ("read-only", "never"): "plan"}.get(chosen)


def _antigravity(rows: Iterable[dict], session_id: str) -> HarnessSession | None:
    folder, name, request, model, thinking = None, None, None, None, None
    for row in rows:
        if row.get("type") == "USER_INPUT" and row.get("source") == "USER_EXPLICIT":
            found = _ANTIGRAVITY_REQUEST.search(str(row.get("content") or ""))
            request = typed_request(found[1] if found else None) or request
        elif row.get("type") == "PLANNER_RESPONSE" and _accepted(validate_model, row.get("model")):
            model, thinking = antigravity_model(row["model"])
        elif row.get("type") == "summary":  # One conversation can use several folders. The project is the first one.
            folder, name = row.get("folder"), first_line(row.get("title"))
            request = request or typed_request(row.get("preview"))
    if request is None or not isinstance(folder, str):
        return None
    return HarnessSession(session_id, "antigravity", folder, name, request, model, thinking, None)


def _pi(rows: Iterable[dict], session_id: str) -> HarnessSession | None:
    folder, name, request, model, thinking, asked = None, None, None, None, None, False
    for row in rows:
        kind, message = row.get("type"), _message(row)
        if kind == "session" and folder is None:
            folder = row.get("cwd")
        elif kind == "session_info":
            name = first_line(row.get("name"))
        elif kind == "model_change":
            model = _accepted(validate_model, f"{row.get('provider')}/{row.get('modelId')}") or model
        elif kind == "thinking_level_change":
            thinking = _accepted(validate_thinking, row.get("thinkingLevel")) or thinking
        elif message.get("role") == "user":
            asked, request = True, typed_request(_text(message.get("content"))) or request
        elif message.get("role") == "assistant" and message.get("provider") and message.get("model"):
            model = _accepted(validate_model, f"{message['provider']}/{message['model']}") or model
            thinking = _accepted(validate_thinking, message.get("thinkingLevel")) or thinking
    return HarnessSession(session_id, "pi", folder, name, request, model, thinking) if asked and isinstance(folder, str) else None


def harness_session(harness: str, rows: Iterable[dict], *, session_id: str, kept_in: str) -> HarnessSession | None:
    """The session, or ``None`` when no person used it. ``kept_in`` is the name of its folder on the disk."""
    if harness == "claude_code":
        return _claude(rows, session_id, kept_in)
    return {"codex": _codex, "antigravity": _antigravity}.get(harness, _pi)(rows, session_id)
