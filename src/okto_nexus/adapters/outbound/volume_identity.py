"""Stable identity of the volume that holds a local directory.

``st_dev`` is a mount-order number on macOS and on some Linux filesystems, so
it can change across reboots while the volume stays the same (#104). The volume
UUID does not change. Every lookup is best effort: ``None`` means that the
platform gives no stable identity and the caller must use ``st_dev``.
"""
from __future__ import annotations

import ctypes
import os
import struct
import sys
import uuid

_ATTR_BIT_MAP_COUNT = 5
_ATTR_VOL_INFO = 0x80000000
_ATTR_VOL_UUID = 0x00040000
_LINUX_BY_UUID = "/dev/disk/by-uuid"


class _AttrList(ctypes.Structure):
    _fields_ = [
        ("bitmapcount", ctypes.c_ushort), ("reserved", ctypes.c_uint16),
        ("commonattr", ctypes.c_uint32), ("volattr", ctypes.c_uint32),
        ("dirattr", ctypes.c_uint32), ("fileattr", ctypes.c_uint32),
        ("forkattr", ctypes.c_uint32),
    ]


def _darwin(path: str) -> str | None:
    libc = ctypes.CDLL(None, use_errno=True)
    wanted = _AttrList(_ATTR_BIT_MAP_COUNT, 0, 0, _ATTR_VOL_INFO | _ATTR_VOL_UUID, 0, 0, 0)
    buffer = ctypes.create_string_buffer(64)
    if libc.getattrlist(os.fsencode(path), ctypes.byref(wanted), buffer,
                        ctypes.c_size_t(len(buffer)), ctypes.c_ulong(0)) != 0:
        return None
    size = struct.unpack_from("=I", buffer.raw)[0]
    value = uuid.UUID(bytes=buffer.raw[4:20])
    return f"uuid:{value}" if size == 20 and value.int else None


def _linux(device: int) -> str | None:
    # A block device that backs one filesystem has the same number as st_dev.
    # Btrfs subvolumes, overlays and network mounts have no match here.
    for name in sorted(os.listdir(_LINUX_BY_UUID)):
        try:
            if os.stat(os.path.join(_LINUX_BY_UUID, name)).st_rdev == device:
                return f"uuid:{name.lower()}"
        except OSError:
            continue
    return None


def stable_volume_id(path: str, device: int) -> str | None:
    """Return the UUID of the volume of ``path``, or None when it is unknown."""
    try:
        if sys.platform == "darwin":
            return _darwin(path)
        if sys.platform.startswith("linux"):
            return _linux(device)
    except (OSError, ValueError, AttributeError, struct.error):
        return None
    return None  # Windows: st_dev is already the volume serial number.
