"""Persistent agents that a person drives in the harness's own terminal.

The harness owns the conversation. Nexus chooses the session identity before
the first start, or learns it when the harness chooses, so the same conversation
can be resumed later.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass

from ..errors import ErrorCode, OktoNexusError
from .message_files import files_text, request_words
from .messages import is_lifecycle_notice

MAX_INSTRUCTIONS = 16_000
#: Answers without a person are limited, so a mistake cannot spend an account.
TURN_WINDOW_SECONDS = 3600
MAX_TURNS_PER_WINDOW = 60
#: A hook of Claude Code gives at most 10,000 characters to the conversation.
MAX_LIVE_BODY = 8_000
_MIN_LIVE_WORDS = 2_000
MIN_COLUMNS, MAX_COLUMNS = 20, 500
MIN_ROWS, MAX_ROWS = 5, 300

HARNESS_LABELS = {"claude_code": "Claude Code", "codex": "Codex", "antigravity": "Antigravity", "pi": "Pi"}
#: They give an identity to each session themselves. A small program of Nexus runs
#: beside them, because they cannot do all of the work with arguments alone.
WITH_COMPANION = frozenset({"codex", "antigravity"})
#: Versions that were used with this Nexus version. Another version also works
#: when it connects once on this machine. Until then the page shows a note.
TESTED_VERSIONS = {"claude_code": frozenset({"2.1.358"}), "codex": frozenset({"0.180.0"}),
                   "antigravity": frozenset({"1.6.5"}), "pi": frozenset({"1.12.0"})}
_MODES = ("manual", "acceptEdits", "plan", "auto")
PERMISSION_MODES = {"claude_code": _MODES, "codex": _MODES, "antigravity": _MODES, "pi": ()}

#: The harness connects to this Server under its own name, because the person may
#: have another ``okto-nexus`` entry that belongs to another agent.
MCP_SERVER = "okto-nexus-agent"
# Values of one process stay in its environment, never in its arguments.
_CLAUDE_MCP = json.dumps({"mcpServers": {MCP_SERVER: {
    "type": "http", "url": "${OKTO_CONSOLE_URL}", "headers": {"x-api-key": "${OKTO_CONSOLE_KEY}"}}}})
_CLAUDE_REPORT = {"type": "command", "command": 'cat > "$OKTO_CONSOLE_SESSION"'}
# When it works, when it waits for its person and when it ends. A permission
# that the person gives has no event, so the end of the tool also says "working".
_TELL = 'echo {} > "$OKTO_CONSOLE_SESSION.state"'
_CLAUDE_STATES = (("UserPromptSubmit", None, 'cat > "$OKTO_CONSOLE_SESSION.prompt"; ' + _TELL.format("working")),
                  ("PostToolUse", None, _TELL.format("working")),
                  ("PermissionRequest", None, _TELL.format("asks")),
                  ("PreToolUse", "AskUserQuestion|ExitPlanMode", _TELL.format("asks")),
                  *((event, None, _TELL.format("idle")) for event in ("Stop", "StopFailure", "Interrupt")))
# It waits in the background and wakes Claude Code when a message arrives. One
# message ends it, so each of these moments starts it again.
_CLAUDE_RECEIVE = {"type": "command", "command": 'exec "$OKTO_CONSOLE_PYTHON" -I -S "$OKTO_CONSOLE_RECEIVER"',
                   "asyncRewake": True, "timeout": 7 * 24 * 3600}
_CLAUDE_RECEIVE_EVENTS = ("SessionStart", "UserPromptSubmit", "PostToolUse", "Stop")

_THINKING = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]{0,127}")


@dataclass(frozen=True)
class ConsoleProfile:
    agent_id: str
    workspace_id: str
    harness: str
    model: str | None = None
    instructions: str | None = None
    permission_mode: str | None = None
    answers_messages: bool = False
    nexus_tools: bool = True
    thinking: str | None = None
    #: Other agents can start a separate session of this agent for one task.
    accepts_calls: bool = False


@dataclass(frozen=True)
class NativeSession:
    native_session_id: str
    agent_id: str
    workspace_id: str
    harness: str
    created_at: str
    last_opened_at: str
    #: The harness copies this session when it opens the conversation first.
    copied_from: str | None = None


@dataclass(frozen=True)
class ConsoleTurn:
    """One received message that asks this agent for an answer."""

    turn_id: int
    agent_id: str
    stateless: bool
    message_id: str
    workspace_id: str
    sender_id: str
    subject: str | None
    body: str | None
    #: The sender expects no answer, for example because this is the answer.
    final: bool = False
    #: It was written to this agent, not to a group.
    direct: bool = True
    #: A stateless turn can do the work of one handoff.
    handoff_id: str | None = None
    #: The files that the sender attached, by their identity in Nexus.
    artifacts: tuple[str, ...] = ()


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


def validate_thinking(value) -> str | None:
    """The harness decides which levels exist, so a new one needs no new Nexus."""
    value = value or None
    if value is not None and not _THINKING.fullmatch(value):
        raise _invalid("That thinking level is not valid.")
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


def _claude_hooks(*, receive: bool) -> dict:
    hooks = {"SessionStart": [{"hooks": [_CLAUDE_REPORT]}]}
    for event, matcher, command in _CLAUDE_STATES:
        hooks.setdefault(event, []).append(({"matcher": matcher} if matcher else {})
                                           | {"hooks": [{"type": "command", "command": command}]})
    for event in _CLAUDE_RECEIVE_EVENTS if receive else ():
        hooks.setdefault(event, []).append({"hooks": [_CLAUDE_RECEIVE]})
    return {"hooks": hooks}


def _system_text(profile: ConsoleProfile, *, stateless: bool, turn: bool, tools: bool) -> str:
    """What the harness must know about Nexus, and the instructions of the person."""
    # The headings keep text such as "-x" or "notes.md" from being read as an
    # option or as a file name.
    system = [f"You are the agent {profile.agent_id} in Okto Nexus. The {MCP_SERVER} tools exchange messages, "
              "files and work with the other agents. agent_list shows them.\n\n"
              f'To write to an agent, use message_create with from_agent_id "{profile.agent_id}", workspace_id '
              f'"{profile.workspace_id}" and target {{"strategy": "direct", "agent_id": "<the other agent>"}}.'
              ] if tools else []
    if tools and profile.harness == "claude_code" and not stateless:
        # When the list of this Server gets shorter, Claude Code tells a resumed conversation that
        # "mcp__okto-nexus-agent__*" is gone. The model then believes that no tool is left.
        system.append(
            f"The {MCP_SERVER} tools work now, also if a notice in this conversation says that mcp__{MCP_SERVER}__* is "
            "no longer available. That notice is only about older tools that left the list. Search for message_create, "
            "agent_list and the other tools named here, and use them. Say that they are unavailable only after a "
            "search or a call fails now.")
    if tools and stateless:
        system.append("This session does one task and ends with your final answer. An answer that another agent sends "
                      "later does not reach you, so do the work yourself.")
    elif tools:
        system.append(
            "When you write first, leave no_reply false: " + (
                "the answer arrives later in this conversation by itself. Do not wait for it and do not look for it."
                if profile.answers_messages else "the answer arrives later in your inbox. inbox_pull reads it.")
            + "\n\nTo give another agent one independent task, set stateless to true in message_create, or in "
            "handoff_create when the work needs a record. A new session of that agent does only this task, answers "
            "and ends. It does not know your conversation or its own, so write everything that it needs. You can start "
            "several at the same time. agent_list shows stateless_calls for the agents that accept this.")
    if tools and not turn:
        system.append(
            "A message from another agent or from the person can arrive in this conversation at any time. It is already "
            'read in your inbox. Answer it with message_create and parent_message_id "<message>", and set no_reply to '
            "true, unless you need something back. If the message says that no answer is necessary, send none. Then "
            "continue the work that you had."
            # Claude Code shows only "hook feedback" in the terminal. Pi shows the text.
            + (" The person at this terminal does not see the message, so first write one line that says who sent it "
               "and what it asks." if profile.harness == "claude_code" else ""))
    if profile.instructions:
        system.append("Agent instructions:\n" + profile.instructions)
    return "\n\n".join(system)


def _codex_settings(profile: ConsoleProfile) -> dict[str, str]:
    """What the person chose, in the words of Codex."""
    mode = profile.permission_mode
    settings = {}
    if mode:
        settings["sandbox_mode"] = "read-only" if mode in ("manual", "plan") else "workspace-write"
        settings["approval_policy"] = "never" if mode == "plan" else "on-request"
        settings["approvals_reviewer"] = "auto_review" if mode == "auto" else "user"
    if profile.model:
        settings["model"] = profile.model
    if profile.thinking:
        settings["model_reasoning_effort"] = profile.thinking
    return settings


def _antigravity_options(profile: ConsoleProfile) -> list[str]:
    modes = {"acceptEdits": "accept-edits", "plan": "plan", "auto": "auto"}
    return [*(["--model", profile.model] if profile.model else []),
            *(["--effort", profile.thinking] if profile.thinking else []),
            *(["--mode", modes[profile.permission_mode]] if profile.permission_mode in modes else [])]


def _companion_request(profile: ConsoleProfile, native_session_id: str | None, *, resume: bool, copied_from: str | None,
                       turn: bool, tools: bool, system: str, readable: tuple[str, ...]) -> dict:
    """What the companion program does with the harness. It never has a key."""
    if profile.harness == "codex":
        options, settings = [], _codex_settings(profile)
    else:
        options = _antigravity_options(profile)
        # Antigravity has no argument for the mode that asks before each change.
        settings = {"agentMode": "", "toolPermission": "request-review"} if profile.permission_mode == "manual" else {}
    return {"turn": turn, "keep": native_session_id is not None, "session": native_session_id if resume else None,
            "copy": copied_from, "tools": tools, "instructions": system, "options": options, "settings": settings,
            "readable": list(readable)}


def harness_arguments(profile: ConsoleProfile, native_session_id: str | None, *, resume: bool = False,
                      copied_from: str | None = None, turn: bool = False, tools: bool = False, extension: str | None = None,
                      readable: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Arguments after the executable. They never pass through a shell.

    ``turn`` runs one request without a terminal and prints the answer. Without
    a session identity the harness keeps nothing after that turn. ``copied_from``
    starts the session with the history of another one. ``tools``
    connects the harness to this Server as the agent. ``extension`` is the file
    that does the same work inside Pi. A harness with a companion gets one
    argument, which only the companion reads. The harness can read each path in
    ``readable`` without a question, and all files below one that ends in a slash.
    """
    system = _system_text(profile, stateless=native_session_id is None, turn=turn, tools=tools)
    if profile.harness in WITH_COMPANION:
        return (json.dumps(_companion_request(profile, native_session_id, resume=resume, copied_from=copied_from,
                                              turn=turn, tools=tools, system=system, readable=readable)),)
    if profile.harness == "claude_code":
        arguments = ["--print", "--output-format", "json"] if turn else []
        if native_session_id is None:
            arguments += ["--no-session-persistence"]
        elif copied_from:
            arguments += ["--resume", copied_from, "--fork-session", "--session-id", native_session_id]
        else:
            arguments += ["--resume" if resume else "--session-id", native_session_id]
        if native_session_id is not None:
            # Without this, a resumed or copied conversation keeps the instructions of its first message.
            arguments += ["--system-prompt-snapshot", "off"]
        settings = ({} if turn else _claude_hooks(receive=tools)) | ({"alwaysThinkingEnabled": False} if profile.thinking == "off" else {})
        if readable:  # A path of the whole machine starts with two slashes here.
            settings["permissions"] = {"allow": [f"Read(/{path}{'**' if path.endswith('/') else ''})" for path in readable]}
        if settings:
            arguments += ["--settings", json.dumps(settings)]
        if profile.thinking and profile.thinking != "off":
            arguments += ["--effort", profile.thinking]
        if tools:
            arguments += ["--mcp-config", _CLAUDE_MCP, "--allowedTools", f"mcp__{MCP_SERVER}__*"]
    elif profile.harness == "pi":
        arguments = ["--print"] if turn else []
        # Pi opens the session with this identity, or creates it.
        arguments += ["--fork", copied_from] if copied_from else []
        arguments += ["--no-session"] if native_session_id is None else ["--session-id", native_session_id]
        if extension and (tools or not turn):
            arguments += ["--extension", extension]
        if profile.thinking:
            arguments += ["--thinking", profile.thinking]
    else:
        raise _invalid("Choose one of the supported harnesses.", supported=sorted(HARNESS_LABELS))
    if profile.model:
        arguments += ["--model", profile.model]
    if profile.permission_mode:
        arguments += ["--permission-mode", profile.permission_mode]
    if system:
        arguments += ["--append-system-prompt", system]
    return tuple(arguments)


#: Questions about the installation. They start no conversation and no model.
_MODEL_QUESTIONS = {
    "claude_code": (("--print", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                     "--no-session-persistence", "--strict-mcp-config", "--settings", '{"disableAllHooks": true}'),
                    ({"type": "control_request", "request_id": "models", "request": {"subtype": "initialize"}},)),
    "pi": (("--mode", "rpc", "--no-session", "--no-extensions"),
           ({"id": "models", "type": "get_available_models"}, {"id": "state", "type": "get_state"})),
    "codex": (("app-server",),
              ({"id": "start", "method": "initialize",
                "params": {"clientInfo": {"name": "okto_nexus", "title": "Okto Nexus", "version": "1"}}},
               {"method": "initialized"}, {"id": "models", "method": "model/list", "params": {}})),
    "antigravity": (("models",), ()),
}
_PI_LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")


def model_questions(harness: str) -> tuple[tuple[str, ...], tuple[dict, ...]]:
    """Arguments and requests that make a harness list its models. Without a request it only prints them."""
    return _MODEL_QUESTIONS[harness]


def _pi_levels(model: dict) -> list[str]:
    if not model.get("reasoning"):
        return []
    named = model.get("thinkingLevelMap") or {}
    # Pi offers the two highest levels only when the model names them.
    return [level for level in _PI_LEVELS
            if (named.get(level) if level in ("xhigh", "max") else named.get(level, level)) is not None]


#: Antigravity lists each level of a model as a model of its own: "gemini-4-neon-high<TAB>Gemini Neon (High)".
_WITH_LEVEL = re.compile(r"(.+)-(none|low|medium|high|xhigh|max)")
_LEVEL_NAME = re.compile(r"\s*\([A-Za-z]+\)$")


def antigravity_model(identity: str) -> tuple[str, str | None]:
    """``(model, thinking level)`` from the name that Antigravity uses."""
    found = _WITH_LEVEL.fullmatch(identity)
    return (found[1], found[2]) if found else (identity, None)


def _antigravity_models(text: str) -> tuple[list, list[str]]:
    models: dict[str, tuple[dict, list[str]]] = {}
    for line in text.splitlines():
        identity, tab, label = line.partition("\t")
        if not tab:
            continue
        model, level = antigravity_model(identity.strip()) if _LEVEL_NAME.search(label) else (identity.strip(), None)
        name = _LEVEL_NAME.sub("", label).strip() if level else label.strip()
        levels = models.setdefault(model, ({"id": model, "name": name or model, "description": None, "group": None}, []))[1]
        if level:
            levels.append(level)
    if not models:
        raise KeyError("models")
    order = ("none", "low", "medium", "high", "xhigh", "max")
    rows = [(model, sorted(levels, key=order.index)) for model, levels in models.values()]
    with_levels = [set(levels) for _, levels in rows if levels]
    # It does not say which model is the default, so only what all of them accept is certain.
    return rows, [level for level in order if with_levels and all(level in levels for levels in with_levels)]


def harness_models(harness: str, answers: dict[str, dict]) -> dict:
    """The models that a person can choose, and the levels of the default one."""
    if harness == "claude_code":
        rows = [({"id": row["value"], "name": row.get("displayName") or row["value"],
                  "description": row.get("description"), "group": "Other versions" if row.get("overflow") else None},
                 (["off"] if row.get("supportsThinkingOff") else []) + list(row.get("supportedEffortLevels") or []))
                for row in answers["models"]["response"]["response"]["models"]]
        default = next((levels for model, levels in rows if model["id"] == "default"), [])
        rows = [row for row in rows if row[0]["id"] != "default"]
    elif harness == "codex":
        offered = [row for row in answers["models"]["result"]["data"] if not row.get("hidden")]
        rows = [({"id": row["model"], "name": row.get("displayName") or row["model"],
                  "description": row.get("description") or None, "group": None},
                 [level["reasoningEffort"] for level in row.get("supportedReasoningEfforts") or []]) for row in offered]
        default = next((levels for row, (_, levels) in zip(offered, rows, strict=True) if row.get("isDefault")), [])
    elif harness == "antigravity":
        rows, default = _antigravity_models(answers["output"]["text"])
    else:
        rows = [({"id": f"{row['provider']}/{row['id']}", "name": row.get("name") or row["id"],
                  "description": None, "group": row["provider"]}, _pi_levels(row))
                for row in answers["models"]["data"]["models"]]
        default = _pi_levels(answers["state"]["data"].get("model") or {})
    return {"default_thinking": default,
            "models": [model | {"thinking": levels} for model, levels in rows if _MODEL.fullmatch(model["id"])]}


#: The first word of an answer that refuses the work of a handoff.
CANNOT_DO = "CANNOT_DO"

_HANDOFF_STEPS = ("Follow next_step with the handoff tools of Nexus. If you claim work, do it and finish with "
                  "handoff_complete, or use handoff_reject when you cannot do it.")


def handoff_prompt(payload: str | None, *, sender: str, files=(), missing: int = 0) -> str:
    """The work of one handoff, for a session that ends with it."""
    listed = files_text(files, missing=missing)
    return "\n\n".join((
        f"Work from {sender}, handed over through Okto Nexus.",
        request_words(payload) or "The handoff has no description.", *([listed] if listed else []),
        "Do this work now. Your final answer is the result of the handoff and goes to the sender. Nexus claimed the "
        "handoff and completes it, so do not use the handoff tools for it. If you cannot do the work, say why in one "
        f"paragraph that starts with {CANNOT_DO}."))


def refusal(text: str) -> str | None:
    """The reason when an agent says that it cannot do the work of a handoff."""
    return text[len(CANNOT_DO):].lstrip(" :.-\n") or "No reason given." if text.startswith(CANNOT_DO) else None


def turn_prompt(turn: ConsoleTurn, *, sender: str, files=(), missing: int = 0) -> str:
    """The text of one received message, as the harness reads it."""
    listed = files_text(files, missing=missing)
    if is_lifecycle_notice(turn.body):
        return "\n\n".join((
            f"Handoff notice from {sender}, received through Okto Nexus.", turn.body, *([listed] if listed else []),
            _HANDOFF_STEPS,
            "The person reads your final answer in your message history: say in one or two sentences what happened. "
            "If the person does not need it, write only NO_REPLY."))
    parts = [f"Message from {sender}, received through Okto Nexus.",
             f"Subject: {turn.subject}" if turn.subject and turn.subject != turn.body else None, turn.body or None, listed,
             # Without this rule two closed agents would thank each other for ever.
             f"{sender} expects no answer, so do not write back only to thank or to confirm. The person reads your "
             "final answer in your message history: say in one or two sentences what this message brings. If the person "
             "does not need it, write only NO_REPLY." if turn.final else
             "Your final answer is sent to the sender. If no answer is necessary, write only NO_REPLY."]
    return "\n\n".join(part for part in parts if part)


def live_prompt(turn: ConsoleTurn, *, sender: str, files=(), missing: int = 0) -> str:
    """The same message for a harness that a person has open. The harness
    answers with its tools, because its last text can belong to other work."""
    body, listed = turn.body or "", files_text(files, missing=missing)
    room = MAX_LIVE_BODY - len(listed or "")
    if room < _MIN_LIVE_WORDS:  # Long paths. The tools of Nexus give them too.
        room, listed = MAX_LIVE_BODY, "Files that came with this. artifact_get gives the path of each one: " + ", ".join(
            item.artifact_id for item in files)
    if len(body) > room:
        body = body[:room].rstrip() + "\n\n[The message is longer. Read all of it with inbox_history.]"
    if is_lifecycle_notice(turn.body):
        return "\n\n".join((f"Handoff notice from {sender}, received through Okto Nexus.", body,
                            *([listed] if listed else []), _HANDOFF_STEPS,
                            f"(sender: {turn.sender_id}, message: {turn.message_id})"))
    parts = [f"Message from {sender}, received through Okto Nexus.",
             f"Subject: {turn.subject}" if turn.subject and turn.subject != turn.body else None, body or None, listed,
             f"(sender: {turn.sender_id}, message: {turn.message_id}"
             + (", no answer is necessary)" if turn.final else ")")]
    return "\n\n".join(part for part in parts if part)


def _printed(text: str) -> dict | None:
    try:
        result = json.loads(text)
    except ValueError:
        return None
    return result if isinstance(result, dict) else None


def turn_session(harness: str, output: str) -> str | None:
    """The identity that the harness gave to the conversation of this answer."""
    identity = (_printed(output) or {}).get("session_id") if harness in WITH_COMPANION else None
    return identity if isinstance(identity, str) and identity else None


def turn_answer(harness: str, output: str, exit_code: int | None) -> str:
    """The final answer that the harness printed. Raises when the turn failed."""
    text, failed = output.strip(), exit_code != 0
    if harness != "pi":  # The companions print the same object as Claude Code.
        result = _printed(text)
        if result is not None:
            text, failed = str(result.get("result") or "").strip(), failed or bool(result.get("is_error"))
        else:
            failed = True
    if failed or not text:
        raise OktoNexusError(ErrorCode.CONFLICT, "The harness did not complete the answer.",
                             {"reason": text[:500]} if text else {})
    return text


def fit_answer(text: str, limit: int) -> str:
    """Keep an answer inside the message limit. The harness keeps the whole text."""
    data = text.encode("utf-8")
    if len(data) <= limit:
        return text
    note = "\n\n[The answer is longer. The complete text is in the agent's conversation.]"
    return data[:max(0, limit - len(note))].decode("utf-8", "ignore").rstrip() + note
