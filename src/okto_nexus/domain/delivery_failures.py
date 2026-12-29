"""Plain words for a delivery that a runtime never finished (#105).

The dashboard thread, the operator notice and the agent badge share this text.
Only technical codes enter here, never provider messages.
"""
from __future__ import annotations

_RECONNECT = "Open Agents, choose {agent}, open Connections, run Test and then choose Finish."
_RESEND = "Then send the message again."

# Stage and code of a launch that raced with a settings change. Core reports
# PROFILE_DRIFT for it, and for a folder or harness that is no longer approved.
LAUNCH_CHANGED_STAGE = "local_launch_changed"
LAUNCH_CHANGED = "LAUNCH_CHANGED"

# code -> (what happened, what the operator does). ``{agent}`` is the recipient.
_KNOWN = {
    "PROFILE_DRIFT": ("{agent} cannot start: its approved folder, harness or connection settings changed.",
                      _RECONNECT + " " + _RESEND),
    "PROVIDER_AUTH_REQUIRED": ("{agent} cannot start: its harness is not signed in to the model provider.",
                               "Sign in to the harness on the computer that runs it. " + _RESEND),
    "BINDING_NOT_AUTHORIZED": ("{agent} cannot start: its connection is no longer approved.", _RECONNECT + " " + _RESEND),
    "AGENT_AUTHORITY_CHANGED": ("The permissions of {agent} changed while its session was open.",
                                "Send the message again."),
    LAUNCH_CHANGED: ("The settings of {agent} changed while its session was starting.", "Send the message again."),
    "authorization_changed": ("The permission for this delivery changed before it was sent.",
                              "Check the connection of {agent}. " + _RESEND),
    "chain_limit_reached": ("The chain of this message ran out of time before {agent} could start.",
                            "Send a new message: it starts a new chain. The limit is root_deadline_seconds in Settings."),
    "canonical_dispatch_refused": ("The runtime of {agent} refused this delivery before it was sent.",
                                   "Check the connection of {agent}. " + _RESEND),
}


# A session that stops on one of these cannot start again before a repair. Other
# codes describe one session: the next message opens a new one.
BLOCKING_CODES = frozenset({"PROFILE_DRIFT", "PROVIDER_AUTH_REQUIRED", "BINDING_NOT_AUTHORIZED"})


def describe_failure(code: str | None, agent_id: str, *, may_have_run: bool = False) -> dict[str, str]:
    """Return ``code``, ``reason`` and ``repair`` for an operator."""
    code = code or "UNKNOWN"
    if may_have_run:
        reason = "{agent} stopped before it finished this message (" + code + ")."
        repair = "It may already have done part of the work. Check that before you send the message again."
    else:
        reason, repair = _KNOWN.get(code, ("{agent} did not process this message (" + code + ").",
                                           "Check the connection of {agent}. " + _RESEND))
    return {"code": code, "reason": reason.replace("{agent}", agent_id), "repair": repair.replace("{agent}", agent_id)}
