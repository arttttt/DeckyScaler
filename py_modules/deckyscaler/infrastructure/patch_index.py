"""~/deckyscaler/patched.json: the directories the plugin has patched, what to call each, and for one on a removable
drive, which drive it is on.

It lets the library say which games use a version without searching every game's files.
The last known patch and its dependencies survive an unreadable or missing marker.
The plugin and the launch wrappers write it from their own processes, one change at a time.
"""

from __future__ import annotations

import json
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from deckyscaler.domain import bundle, patch_record
from deckyscaler.domain.patch_tracking import Indexed
from deckyscaler.infrastructure.files import locked, replace_json


def _indexed(value: object) -> Indexed:
    if isinstance(value, dict):
        drive = value.get("drive")
        versions = value.get("versions")
        return Indexed(
            str(value.get("name") or ""), drive if isinstance(drive, str) else None,
            value.get("inode") if isinstance(value.get("inode"), int) else None,
            tuple(versions) if isinstance(versions, list) and all(isinstance(v, str) and v for v in versions) else (),
            str(value.get("dll") or ""), str(value.get("patched_at") or ""), str(value.get("appid") or ""),
            value.get("launcher") if isinstance(value.get("launcher"), dict) else None,
            str(value.get("pending") or ""),
            value.get("removing") is True,
        )
    return Indexed(str(value))  # before drives were kept: the name alone


def _read(path: Path) -> dict | None:
    """Keep a missing file distinct from a bad record or a read failure."""
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise OSError(f"Expected a regular file at {path}.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}.")
    return data


class ConflictingMarkers(OSError):
    pass


def _marker(path: Path) -> dict | None:
    try:
        return _read(path)
    except ValueError:
        return {}


def has_duplicate(directory: Path, details: dict) -> bool:
    """Only an intact record under both names can be treated as a single patch."""
    if not (directory / bundle.MARKER_FILENAME).is_file():
        return False
    other = directory / bundle.UPSTREAM_MARKER_FILENAME
    early = _marker(other)
    if early is None:
        return False
    if early != details or patch_record.parse(details) is None:
        raise ConflictingMarkers(f"Check both patch records in {directory} before continuing.")
    return True


def read_marker(directory: Path) -> dict | None:
    """The plugin's marker, including early records under the original filename."""
    details = _marker(directory / bundle.MARKER_FILENAME)
    if details is not None:
        has_duplicate(directory, details)
        return details
    early = _marker(directory / bundle.UPSTREAM_MARKER_FILENAME)
    if early is not None and patch_record.state_of(bundle.UPSTREAM_MARKER_FILENAME, early) != patch_record.UPSTREAM:
        return early
    return None


class PatchIndex:
    def __init__(self, path: Path):
        self.path = path
        self.lock_path = path.with_name(path.name + ".lock")

    def entries(self) -> dict[str, Indexed]:
        """Patched directory → what the index keeps of it."""
        try:
            data = _read(self.path) or {}
        except ValueError as exc:
            raise OSError(f"Cannot read the patch index at {self.path}.") from exc
        return {directory: _indexed(value) for directory, value in data.items()}

    @contextmanager
    def edit(self) -> Iterator[dict[str, Indexed]]:
        """A rebind removes the old path and adds the new one in the same write."""
        with locked(self.lock_path):
            before = self.entries()
            index = before.copy()
            yield index
            if before != index:
                self._write(index)

    def add(self, directory: Path, name: str, drive: str | None = None) -> None:
        with self.edit() as index:
            index[str(directory)] = Indexed(name, drive)

    def remove(self, directory: Path) -> None:
        with self.edit() as index:
            index.pop(str(directory), None)

    def _write(self, index: dict[str, Indexed]) -> None:
        replace_json(self.path, {
            directory: {key: value for key, value in asdict(entry).items() if key in ("name", "drive") or value}
            for directory, entry in index.items()
        })
