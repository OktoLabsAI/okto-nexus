"""The phones of the person: the rules of ``docs/phone-port.md`` of okto-nexus-mobile that need nothing else."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import quote

PROTOCOL = 1
MAX_PHONES = 20
FRESH_MILLISECONDS = 30_000
#: An older app cannot work with this Nexus.
_OLDEST_APP = (0, 1, 0)
_VERSION = re.compile(r"(\d{1,6})(?:\.(\d{1,6}))?(?:\.(\d{1,6}))?(?:[-+.].*)?", re.ASCII | re.DOTALL)


@dataclass(frozen=True)
class Phone:
    phone_id: str
    name: str
    model: str
    public_key: str
    relay_pass: str
    app_version: str
    created_at: str
    #: Without it, the person allowed the phone, but it never entered.
    last_seen_at: str | None = None
    #: The person removed it, and it does not know that yet. Unix seconds.
    removed_at: float | None = None


def time_left(began: float, seconds: float, *, now: float) -> float:
    """By the time of the clock and not of the process, because that one stands still while the computer sleeps.
    A jump back of more than a minute ends everything too."""
    passed = now - began
    return max(0.0, seconds - passed) if passed > -60 else 0.0


def clean_name(text: str, otherwise: str) -> str:
    """One short line that a person can read."""
    return " ".join("".join(letter if letter.isprintable() else " " for letter in text[:400]).split())[:60].strip() or otherwise


def app_is_new_enough(version: object) -> bool:
    found = _VERSION.fullmatch(version) if isinstance(version, str) else None
    return found is not None and tuple(int(part or 0) for part in found.groups()) >= _OLDEST_APP


def is_fresh(milliseconds: object, *, now: float) -> bool:
    """A time of Nexus that a phone sent. Without this check, somebody on the way could deliver it later."""
    return type(milliseconds) is int and abs(now * 1000 - milliseconds) <= FRESH_MILLISECONDS


def qr_text(*, fingerprint: str, secret: str, name: str, addresses: Iterable[str], computer: str | None = None,
            relays: Iterable[str] = (), relay_pass: str | None = None) -> str:
    parts = [("f", fingerprint), ("s", secret), ("n", name), *(("a", address) for address in addresses)]
    if relays := tuple(relays):
        parts += [("c", computer), *(("r", relay) for relay in relays), ("p", relay_pass)]
    return f"okto-nexus-phone:{PROTOCOL}?" + "&".join(f"{key}={quote(value, safe='')}" for key, value in parts)
