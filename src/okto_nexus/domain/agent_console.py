"""Persistent agents that a person drives in the harness's own terminal.

The harness owns the conversation. Nexus chooses the session identity before
the first start, or learns it when the harness chooses, so the same conversation
can be resumed later.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from nexus_connector_core.console.harness import MCP_SERVER

from ..errors import ErrorCode, OktoNexusError
from .approvals import OPERATOR_AGENT_ID
from .harness_history import record_notice
from .message_files import files_text, request_words
from .messages import is_lifecycle_notice

MAX_INSTRUCTIONS = 16_000
#: Answers without a person are limited, so a mistake cannot spend an account.
TURN_WINDOW_SECONDS = 3600
MAX_TURNS_PER_WINDOW = 60
#: A hook of Claude Code gives at most 10,000 characters to the conversation.
MAX_LIVE_BODY = 8_000
_MIN_LIVE_WORDS = 2_000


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
    #: The computer that runs the harness. ``None`` is the one of Nexus.
    machine_id: str | None = None
    #: The project folder on that other computer.
    folder: str | None = None
    #: The person lets it create other agents, which get its own access.
    creates_agents: bool = False
    #: And also in the folders of the other agents, not only in its own one.
    creates_elsewhere: bool = False
    #: The agent that created this one.
    created_by: str | None = None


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
    #: How much of the chat the harness gets, after the agent had another one. It stays until an answer came with it.
    history: str | None = None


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
    started_at: str | None = None


def _invalid(message: str, **details) -> OktoNexusError:
    return OktoNexusError(ErrorCode.VALIDATION_ERROR, message, details)


def validate_instructions(value) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    if len(value) > MAX_INSTRUCTIONS:
        raise _invalid(f"Instructions are limited to {MAX_INSTRUCTIONS} characters.")
    if "\x00" in value:
        raise _invalid("Instructions have a character that is not allowed.")
    return value


def agent_id_from_name(name) -> str:
    """Readable identity derived from the name the person typed."""
    plain = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:64].strip("-")
    if not slug:
        raise _invalid("Give the agent a name with at least one letter or number.")
    return slug


def system_text(profile: ConsoleProfile, *, stateless: bool, turn: bool, tools: bool, record: str | None = None) -> str:
    """What the harness must know about Nexus, and the instructions of the person. ``record`` is the file with the
    earlier conversation."""
    # The headings keep text such as "-x" or "notes.md" from being read as an
    # option or as a file name.
    system = [f"You are the agent {profile.agent_id} in Okto Nexus. The {MCP_SERVER} tools exchange messages, "
              "files and work with the other agents. agent_list shows them.\n\n"
              f'To write to an agent, use message_create with from_agent_id "{profile.agent_id}", workspace_id '
              f'"{profile.workspace_id}" and target {{"strategy": "direct", "agent_id": "<the other agent>"}}.'
              ] if tools else []
    if tools and profile.machine_id is not None:
        system.append("Nexus runs on another computer. Its tools cannot read a path of this one, so put the text of a file in "
                      "the call when you share it. The files that came with a message are copied here.")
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
                if profile.answers_messages else "the answer arrives later in your inbox. inbox_pull gives it to you, and inbox_ack "
                "with its message_id confirms it.")
            + "\n\nTo give another agent one independent task, set stateless to true in message_create, or in "
            "handoff_create when the work needs a record. A new session of that agent does only this task, answers "
            "and ends. It does not know your conversation or its own, so write everything that it needs. You can start "
            "several at the same time. agent_list shows stateless in you_can for the agents that accept this.")
    if tools and profile.creates_agents:
        system.append(
            "The person lets you create other agents with agent_create, and change those with agent_update. Call agent_options "
            "first: it shows the harnesses, models, thinking levels and folders that you can choose now. A new agent keeps its "
            "own conversation and stays until the person deletes it, so create one only for a lasting role, or when the person "
            "asks for it. For one task, use a separate session of an agent that exists. Write in its instructions what it is "
            "for and how it works.\n\n"
            "The person sees the agents in groups, so the agents of one team belong in one group with a short, clear name: a new "
            "agent starts in your group, and agent_group_set makes, renames or dissolves one. Do not change the groups that the "
            "person made without a reason.")
    if tools and not turn:
        system.append(
            "A message from another agent or from the person can arrive in this conversation at any time. It is already "
            'read in your inbox. Answer it with message_create and parent_message_id "<message>", and set no_reply to '
            "true, unless you need something back. If the message says that no answer is necessary, send none. Then "
            "continue the work that you had."
            # Claude Code shows only "hook feedback" in the terminal. Pi shows the text.
            + (" The person at this terminal does not see the message, so first write one line that says who sent it "
               "and what it asks." if profile.harness == "claude_code" else ""))
    if record:
        system.append(record_notice(record))
    if profile.instructions:
        system.append("Agent instructions:\n" + profile.instructions)
    return "\n\n".join(system)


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
             + (", no answer is necessary)" if turn.final else ")"),
             # The instructions of the session say it too, but a long conversation can forget them.
             None if turn.final else f"The sender does not see this terminal. Send your answer with {_answer_call(turn)}, "
             "unless you need something back."]
    return "\n\n".join(part for part in parts if part)


#: What a terminal window sends by itself: that it has the focus or lost it, and the answers to questions of the harness.
_REPORTS = re.compile(r"\x1b(?:\[[IO]|\[[?>=]?[\d;]*[Rcn]|\[\?[\d;]*\$y|[\]P][^\x07\x1b]*(?:\x07|\x1b\\))")


def is_typed(data: str) -> bool:
    """Whether the person used the terminal, and did not only look at it."""
    return bool(_REPORTS.sub("", data))


def _answer_call(turn: ConsoleTurn) -> str:
    """A message of another project takes its answer only there."""
    return (f'message_create, workspace_id "{turn.workspace_id}", parent_message_id "{turn.message_id}" and no_reply true')


def needs_answer(turn: ConsoleTurn) -> bool:
    """Whether the person waits for a message. The result of a handoff goes through the handoff."""
    return turn.sender_id == OPERATOR_AGENT_ID and not turn.final and not is_lifecycle_notice(turn.body)


def answer_reminder(turn: ConsoleTurn, *, sender: str) -> str:
    """For a harness that ended its work and sent nothing. Each message brings it once at most."""
    return (f"Reminder for a message from {sender}, received through Okto Nexus.\n\n"
            f"(sender: {turn.sender_id}, message: {turn.message_id})\n\n"
            "The sender got no answer to this message yet and does not see this terminal. If you wrote the answer here, send "
            f"all of it now with {_answer_call(turn)}. Do not do the work again. If a part of the work still runs, send the "
            "answer when it ends. If another message of yours already answers it, if no answer is necessary, or if your "
            "answer waits for an approval, do nothing.")


def fit_answer(text: str, limit: int) -> str:
    """Keep an answer inside the message limit. The harness keeps the whole text."""
    data = text.encode("utf-8")
    if len(data) <= limit:
        return text
    note = "\n\n[The answer is longer. The complete text is in the agent's conversation.]"
    return data[:max(0, limit - len(note))].decode("utf-8", "ignore").rstrip() + note
