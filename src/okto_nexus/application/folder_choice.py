"""The folders of this machine, for a person who chooses where an agent works."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ..errors import ErrorCode, OktoNexusError

MAX_FOLDERS = 1000


def list_folders(path: str | None = None, *, hidden: bool = False) -> dict[str, Any]:
    """The folders inside ``path``, or inside the home folder without one.

    A folder that does not exist any more gives the nearest one that does.
    Nothing inside the listed folders is read: macOS would ask the person for
    access to each of the protected ones.
    """
    home = Path.home()
    folder = Path(os.path.expanduser((path or "").strip() or str(home)))
    if not folder.is_absolute() or "\0" in str(folder):
        raise OktoNexusError(ErrorCode.VALIDATION_ERROR, "Give the full path of a folder.", {})
    folder = Path(os.path.normpath(folder))
    while not os.path.isdir(folder) and folder != folder.parent:
        folder = folder.parent
    names = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    if (hidden or not entry.name.startswith(".")) and entry.is_dir():
                        names.append(entry.name)
                except OSError:
                    continue  # A link that leads nowhere.
    except OSError as error:
        raise OktoNexusError(ErrorCode.PERMISSION_DENIED, f"Nexus cannot read the folder {folder}. Allow the program "
                             "that runs Nexus to use it, or choose another folder.", {}) from error
    names.sort(key=str.casefold)
    return {"path": str(folder), "home": str(home), "truncated": len(names) > MAX_FOLDERS,
            "parents": [{"name": item.name or str(item), "path": str(item)} for item in (*reversed(folder.parents), folder)],
            "folders": [{"name": name, "path": str(folder / name)} for name in names[:MAX_FOLDERS]]}
