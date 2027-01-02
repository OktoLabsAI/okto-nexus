"""The group of an agent: one name that puts agents together in the lists of the person.

It has no effect, and no rule uses it. Only the person, the Administrator and the agents that may create agents know
it. The agent groups of guardrails are another thing.
"""

from __future__ import annotations

import re
import unicodedata

from ..errors import ErrorCode, OktoNexusError

MAX_GROUP_NAME = 40
#: Control characters, other line breaks, half of a character, and what nobody can see or what turns the text around it.
_HIDDEN = {"Cc", "Cf", "Cs", "Zl", "Zp"}
#: Persian words and many emoji need them.
_JOINERS = "\u200c\u200d"
#: The joiners and the other ones that leave no mark: fillers, an empty Braille cell, and what chooses the form of the letter before it.
_UNSEEN = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180d\u180f\u200c\u200d\u2065\u2800\u3164\ufe00-\ufe0f\uffa0\ufff0-\ufff8\U000e0000-\U000e0fff]")


def group_name(text: str | None) -> str | None:
    """The form that Nexus keeps. An empty text is no group."""
    text = (text or "").strip()
    if any(unicodedata.category(char) in _HIDDEN and char not in _JOINERS for char in text):
        raise OktoNexusError(ErrorCode.VALIDATION_ERROR, "The name of a group is one line without control characters.", {})
    name = unicodedata.normalize("NFC", " ".join(text.split()))
    if len(name) > MAX_GROUP_NAME:
        raise OktoNexusError(ErrorCode.VALIDATION_ERROR, f"The name of a group is limited to {MAX_GROUP_NAME} characters.", {})
    if name and not _UNSEEN.sub("", name).strip():
        raise OktoNexusError(ErrorCode.VALIDATION_ERROR, "The name of a group needs a letter that you can see.", {})
    return name or None


def group_key(name: str) -> str:
    """Two names with the same key are the same group: ``backend`` and ``Backend``, also with something between the letters
    that nobody can see. ``groupKey`` of the dashboard does the same.
    """
    seen = " ".join(_UNSEEN.sub("", name).split())
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", seen).casefold())
