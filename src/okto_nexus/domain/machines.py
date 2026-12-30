"""Other computers that lend their harnesses to this Nexus."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from pathlib import PurePosixPath

_FIRST = ("amber", "brave", "bright", "calm", "clever", "cosmic", "gentle", "golden", "happy", "jolly", "kind", "lively",
          "lucky", "merry", "mellow", "noble", "quiet", "rapid", "silver", "sunny", "swift", "tidy", "vivid", "warm")
_SECOND = ("badger", "beaver", "comet", "falcon", "fox", "gecko", "heron", "ibis", "koala", "lemur", "lynx", "maple",
           "marlin", "meadow", "otter", "panda", "puffin", "raven", "river", "robin", "seal", "tiger", "whale", "willow")


@dataclass(frozen=True)
class Machine:
    machine_id: str
    name: str
    host_name: str | None = None
    platform: str | None = None
    connector_version: str | None = None
    created_at: str | None = None
    last_seen_at: str | None = None
    #: The person removed it. It can come back only with a new approval.
    removed_at: str | None = None


def project_name(folder: str, machine: str) -> str:
    return f"{PurePosixPath(folder).name or folder} on {machine}"


def random_name(taken) -> str:
    """``taken`` are names in lower case."""
    for _ in range(50):
        name = f"{secrets.choice(_FIRST)}-{secrets.choice(_SECOND)}"
        if name not in taken:
            return name
    return f"{secrets.choice(_FIRST)}-{secrets.choice(_SECOND)}-{secrets.token_hex(3)}"
