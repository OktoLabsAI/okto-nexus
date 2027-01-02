"""Local-directory adapter for the ArtifactStore port.

Every artifact is materialised under::

    <nexus-home>/artifacts/<workspace>/<agent>/<artifact-id>/

The directory contains the payload plus a small ``manifest.json``.  The
application receives only a relative storage path, keeping the adapter root an
infrastructure concern and allowing a future object-store adapter to implement
the same port.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
from pathlib import Path
from typing import Any
from uuid import uuid4

from ....domain.artifacts import StoredArtifactPayload
from ....errors import ErrorCode, OktoNexusError

_MANIFEST = "manifest.json"
_SAFE_SEGMENT = re.compile(r"[^A-Za-z0-9._-]+")
#: With its dot. A longer one is a part of a sentence.
_MAX_EXTENSION = 16
_EXTENSIONS = {
    "json": ".json",
    "markdown": ".md",
    "text": ".txt",
    "html": ".html",
}
_MEDIA_TYPES = {
    "json": "application/json",
    "markdown": "text/markdown",
    "text": "text/plain",
    "html": "text/html",
}
#: The list of the system differs: Windows with Python 3.11 knows no Markdown, and Excel renames CSV there.
_MEDIA_TYPES_BY_EXTENSION = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".csv": "text/csv",
    ".webp": "image/webp",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


def _segment(value: str, *, fallback: str) -> str:
    raw = value.strip()
    cleaned = _SAFE_SEGMENT.sub("_", raw).strip("._")
    if not cleaned:
        cleaned = fallback
    if cleaned != raw:
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
        cleaned = f"{cleaned[:80]}-{digest}"
    return cleaned[:96]


def _payload_filename(
    *, artifact_type: str, name: str | None, source_path: str | None
) -> str:
    raw = Path(source_path).name if source_path else Path(name or "artifact").name
    cleaned = _SAFE_SEGMENT.sub("_", raw).rstrip("._")
    # The ending says what the file is. It stays when nothing else of the name does, or when the name is too long.
    extension = Path(cleaned).suffix if len(Path(cleaned).suffix) <= _MAX_EXTENSION else ""
    stem = cleaned.removesuffix(extension).lstrip("._") or "artifact"
    if (stem + extension).lower() == _MANIFEST:
        stem, extension = "artifact-payload", ""
    extension = extension or _EXTENSIONS.get(artifact_type, "")
    return stem[:160 - len(extension)] + extension


class LocalArtifactStore:
    """Store artifact payloads below one adapter-owned local root."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()

    def folder(self, *, workspace_id: str, agent_id: str) -> str:
        """Where the files of one author in one project are. It ends in a slash."""
        return str(self.root / _segment(workspace_id, fallback="workspace")
                   / _segment(agent_id, fallback="anonymous")) + os.sep

    @staticmethod
    def _sync_directory(path):
        if os.name == "posix":
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def _create_parent(self, parent):
        missing = []
        current = parent
        while not current.exists():
            missing.append(current)
            current = current.parent
        for path in reversed(missing):
            path.mkdir(mode=0o700, exist_ok=True)
            self._sync_directory(path.parent)
        for path in (parent, *parent.parents):
            if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
                raise OSError("Artifact directories cannot redirect through links or reparse points")
            if path == self.root:
                break

    def _remove_temporary(self, path):
        resolved = path.resolve()
        if not resolved.is_relative_to(self.root) or resolved == self.root or path.is_symlink():
            raise OSError("Refusing artifact cleanup outside its owned temporary directory")
        shutil.rmtree(resolved)

    def put(
        self,
        *,
        workspace_id: str,
        agent_id: str | None,
        artifact_id: str,
        artifact_type: str,
        storage_kind: str,
        name: str | None,
        content: str | bytes | None,
        source_path: str | None,
        metadata: dict[str, Any],
        created_at: str,
    ) -> StoredArtifactPayload:
        workspace_segment = _segment(workspace_id, fallback="workspace")
        agent_segment = _segment(agent_id or "anonymous", fallback="anonymous")
        artifact_segment = _segment(artifact_id, fallback="artifact")
        parent = self.root / workspace_segment / agent_segment
        final_dir = parent / artifact_segment
        filename = _payload_filename(
            artifact_type=artifact_type, name=name, source_path=source_path
        )
        relative_payload = Path(
            workspace_segment, agent_segment, artifact_segment, filename
        ).as_posix()

        if final_dir.exists():
            existing = self.describe(relative_payload)
            return existing

        self._create_parent(parent)
        temp_dir = parent / f".{artifact_segment}.tmp-{uuid4().hex}"
        try:
            temp_dir.mkdir(mode=0o700)
            temp_payload = temp_dir / filename
            fd = os.open(temp_payload, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
            with os.fdopen(fd, "wb") as stream:
                if content is not None:
                    stream.write(content if isinstance(content, bytes) else content.encode("utf-8"))
                else:
                    source = Path(source_path or "")
                    if not source.is_file():
                        raise OktoNexusError(ErrorCode.VALIDATION_ERROR,
                            "artifact path must reference an existing file.", {"path": source_path})
                    with source.open("rb") as source_stream:
                        shutil.copyfileobj(source_stream, stream)
                stream.flush()
                os.fsync(stream.fileno())

            size_bytes = temp_payload.stat().st_size
            media_type = (
                _MEDIA_TYPES.get(artifact_type)
                or _MEDIA_TYPES_BY_EXTENSION.get(Path(filename).suffix.lower())
                or mimetypes.guess_type(filename)[0]
                or "application/octet-stream"
            )
            manifest = {
                "schema_version": 1,
                "workspace_id": workspace_id,
                "agent_id": agent_id,
                "artifact_id": artifact_id,
                "artifact_type": artifact_type,
                "storage_kind": storage_kind,
                "name": name,
                "filename": filename,
                "media_type": media_type,
                "size_bytes": size_bytes,
                "source_path": source_path,
                "metadata": metadata,
                "created_at": created_at,
                "storage_path": relative_payload,
            }
            fd = os.open(temp_dir / _MANIFEST, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())
            self._sync_directory(temp_dir)
            os.replace(temp_dir, final_dir)
            self._sync_directory(parent)
        except OktoNexusError:
            if temp_dir.exists():
                self._remove_temporary(temp_dir)
            raise
        except (OSError, TypeError, ValueError) as exc:
            if temp_dir.exists():
                self._remove_temporary(temp_dir)
            raise OktoNexusError(
                ErrorCode.INTERNAL_ERROR,
                "Failed to persist artifact payload.",
                {"artifact_id": artifact_id, "reason": str(exc)},
            ) from exc

        return self.describe(relative_payload)

    def describe(self, storage_path: str) -> StoredArtifactPayload:
        payload = self._resolve(storage_path)
        manifest_path = payload.parent / _MANIFEST
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("manifest is not an object")
            metadata = raw.get("metadata")
            if not isinstance(metadata, dict):
                metadata = {}
            return StoredArtifactPayload(
                storage_path=str(raw.get("storage_path") or storage_path),
                storage_kind=str(raw["storage_kind"]),
                filename=str(raw["filename"]),
                media_type=str(raw.get("media_type") or "application/octet-stream"),
                size_bytes=int(raw["size_bytes"]),
                metadata=metadata,
                source_path=(
                    str(raw["source_path"])
                    if isinstance(raw.get("source_path"), str)
                    else None
                ),
                local_path=str(payload),
            )
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise OktoNexusError(
                ErrorCode.INTERNAL_ERROR,
                "Artifact manifest is missing or invalid.",
                {"storage_path": storage_path, "reason": str(exc)},
            ) from exc

    def read_text(self, storage_path: str) -> str:
        try:
            return self._resolve(storage_path).read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise OktoNexusError(
                ErrorCode.INTERNAL_ERROR,
                "Failed to read artifact text payload.",
                {"storage_path": storage_path, "reason": str(exc)},
            ) from exc

    def read_bytes(self, storage_path: str) -> bytes:
        try:
            return self._resolve(storage_path).read_bytes()
        except OSError as exc:
            raise OktoNexusError(
                ErrorCode.INTERNAL_ERROR,
                "Failed to read artifact payload.",
                {"storage_path": storage_path, "reason": str(exc)},
            ) from exc

    def delete(self, storage_path: str) -> None:
        payload = self._resolve(storage_path)
        artifact_dir = payload.parent
        if not artifact_dir.is_relative_to(self.root) or artifact_dir == self.root:
            raise OktoNexusError(ErrorCode.PATH_OUTSIDE_WORKSPACE,
                "Refusing to remove the artifact storage root or its parents.", {})
        if not (artifact_dir / _MANIFEST).is_file():
            raise OktoNexusError(
                ErrorCode.INTERNAL_ERROR,
                "Refusing to remove an artifact directory without a manifest.",
                {"storage_path": storage_path},
            )
        try:
            shutil.rmtree(artifact_dir)
        except OSError as exc:
            raise OktoNexusError(
                ErrorCode.INTERNAL_ERROR,
                "Failed to remove artifact payload after rollback.",
                {"storage_path": storage_path, "reason": str(exc)},
            ) from exc

    def discard_unpublished(self, *, workspace_id, agent_id, artifact_id):
        return self._discard_runtime(workspace_id=workspace_id, agent_id=agent_id, artifact_id=artifact_id, include_final=True)

    def discard_staging(self, *, workspace_id, agent_id, artifact_id):
        return self._discard_runtime(workspace_id=workspace_id, agent_id=agent_id, artifact_id=artifact_id, include_final=False)

    def _discard_runtime(self, *, workspace_id, agent_id, artifact_id, include_final):
        parent = self.root / _segment(workspace_id, fallback="workspace") / _segment(agent_id, fallback="anonymous")
        if not parent.exists():
            return {"removed_directories": 0, "absent": True}
        self._create_parent(parent)
        segment = _segment(artifact_id, fallback="artifact")
        temporary = re.compile(r"\." + re.escape(segment) + r"\.tmp-[0-9a-f]{32}\Z")
        selected = [path for path in parent.iterdir() if include_final and path.name == segment or temporary.fullmatch(path.name)]
        for path in selected:
            if not path.is_dir() or path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
                raise OSError("Unpublished artifact cleanup encountered a redirected path")
            # _remove_temporary checks the resolved absolute containment again.
            self._remove_temporary(path)
        self._sync_directory(parent)
        return {"removed_directories": len(selected), "absent": True}

    def _resolve(self, storage_path: str) -> Path:
        candidate = (self.root / storage_path).resolve()
        try:
            contained = candidate.is_relative_to(self.root)
        except AttributeError:  # pragma: no cover - Python 3.11+ is required
            contained = os.path.commonpath([self.root, candidate]) == str(self.root)
        if not contained:
            raise OktoNexusError(
                ErrorCode.PATH_OUTSIDE_WORKSPACE,
                "Artifact storage path escapes the configured root.",
                {"storage_path": storage_path},
            )
        return candidate
