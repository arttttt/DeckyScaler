"""The OptiScaler library on disk: ~/deckyscaler/library/{versions,.partial}."""

from __future__ import annotations

import shutil
import stat
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from deckyscaler.domain import library, version_placement
from deckyscaler.infrastructure import files, game_directory
from deckyscaler.infrastructure.entry_store import EntryStore
from deckyscaler.infrastructure.files import files_under, replace_json


@lru_cache(maxsize=1024)
def _digest(path: Path, stamp: tuple[int, ...]) -> str:
    """Share a digest across games and RPCs only while the same file retains its metadata."""
    return files.sha256(path)


def _checksum(version: Path, name: str) -> str:
    path = game_directory.checked_path(version, f"{library.FILES_DIRNAME}/{name}")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise OSError(f"Expected a regular file at {path}.")
    return _digest(path, (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))


class LibraryStore(EntryStore[library.Installed]):
    def __init__(self, root: Path):
        super().__init__(root, "versions", library.ENTRY_FILENAME)

    def parse(self, data: object) -> library.Installed | None:
        return library.parse_entry(data)

    def version_dir(self, version_id: str) -> Path:
        return self.item_dir(version_id)

    def rewrite_entry(self, installed: library.Installed) -> None:
        """Write a version's entry again, in one step, as `installed` describes it."""
        replace_json(self.item_dir(installed.id) / self.entry_filename, library.entry_json(installed))

    def files_of(self, version_id: str) -> frozenset[str]:
        """Every file a version holds now, relative to its files' directory."""
        return files_under(self.version_dir(version_id) / library.FILES_DIRNAME)

    def changed_files(self, entry: library.Installed) -> frozenset[str]:
        if entry.checksums is None:
            return frozenset()
        root = self.version_dir(entry.id)
        observed: dict[str, str | None] = {}
        for name in version_placement.game_files(entry):
            try:
                observed[name] = _checksum(root, name)
            except FileNotFoundError:
                continue
            except OSError:
                observed[name] = None
        return version_placement.changed_files(entry, observed)

    def incomplete(self, entry: library.Installed) -> bool:
        return bool(version_placement.lost_files(entry, self.files_of(entry.id)) or self.changed_files(entry))

    # ── staging an install ───────────────────────────────────────────────────

    def clear_partial(self) -> None:
        """Remove what an interrupted install left behind, and settle an interrupted replace:
        an old copy set aside comes back when no new copy took its place."""
        super().clear_partial()
        if not self.items_dir.is_dir():
            return
        for aside in self.items_dir.glob(".*.old"):
            current = self.version_dir(aside.name[1 : -len(".old")])
            if current.exists():
                shutil.rmtree(aside, ignore_errors=True)
            else:
                aside.replace(current)

    def verified_entry(self, stage: Path, installed: library.Installed) -> library.Installed:
        """Hash a freshly extracted download before even briefly moving the previous version aside."""
        checksums = {name: _checksum(stage, name) for name in version_placement.game_files(installed)}
        return replace(installed, checksums=checksums)

    def commit(self, stage: Path, installed: library.Installed) -> None:
        """Write the version's entry inside the staged version, then move it into the library in one rename."""
        self.commit_entry(stage, installed.id, library.entry_json(installed))

    def replace(self, stage: Path, installed: library.Installed) -> None:
        """Commit a fresh copy of a version that is already in the library. The old copy is moved
        aside first and comes back if the new one can't be moved in."""
        current = self.version_dir(installed.id)
        # Beside the versions, not in .partial: clearing .partial must never take the old copy.
        aside = self.items_dir / f".{installed.id}.old"
        shutil.rmtree(aside, ignore_errors=True)
        current.replace(aside)
        try:
            self.commit(stage, installed)
        except OSError:
            aside.replace(current)
            raise
        shutil.rmtree(aside, ignore_errors=True)
