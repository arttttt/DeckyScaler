"""Reconcile known game directories with their drives and markers. Never scan an entire drive."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from deckyscaler.domain import library, marker, patch_record, patch_tracking, version_placement
from deckyscaler.domain.patch_tracking import Indexed, Observation
from deckyscaler.infrastructure import drives, game_directory, game_locator
from deckyscaler.infrastructure.library_store import LibraryStore
from deckyscaler.infrastructure.patch_index import ConflictingMarkers, PatchIndex, read_marker


@lru_cache(maxsize=8)
def _recent(index: Path) -> deque[Path]:
    """Keep recent manual selections in this process across separate RPC calls, without persisting an index."""
    return deque(maxlen=256)


def _observe(directory: str, entry: Indexed) -> Observation:
    path = Path(directory)
    try:
        removable, mounted, drive = drives.volume(path)
        issue = entry.volume_issue(removable, mounted, drive)
        if issue:
            return Observation(directory, entry, issue)
        try:
            real = path.resolve(strict=True)
            inode = real.stat().st_ino
        except FileNotFoundError:
            return Observation(directory, entry, "missing")
        if entry.inode is not None and (path != real or inode != entry.inode):
            return Observation(directory, entry, "changed")
        details = read_marker(real)
    except ConflictingMarkers:
        return Observation(directory, entry, "changed")
    except (OSError, RuntimeError):
        return Observation(directory, entry, "unreadable")
    if details is None:
        return Observation(directory, entry, "missing_marker")
    if patch_record.parse(details) is None:
        return Observation(directory, entry, "damaged", details)
    seen = replace(entry, drive=drive, inode=inode).recorded(details)
    if not entry.accepts(seen):
        return Observation(directory, entry, "changed")
    return Observation(str(real), seen, details=details)


def _row(item: Observation, can_finish: bool) -> dict:
    entry = item.entry
    return {
        "directory": item.directory, "name": entry.name, "reason": item.reason, "drive": entry.drive,
        "forgettable": item.forgettable, "launcher": entry.launcher, "versions": list(item.versions),
        "version": entry.versions[-1] if entry.versions else "", "dll": entry.dll,
        "patched_at": entry.patched_at, "inode": entry.inode, "can_finish": can_finish,
    }


class PatchRegistry:
    def __init__(self, path: Path):
        self.index = PatchIndex(path)
        self.versions = LibraryStore(path.parent / "library").items_dir

    def _observations(self) -> list[Observation]:
        seen = {}
        entries = self.index.entries()
        for directory, entry in entries.items():
            item = _observe(directory, entry)
            seen[item.directory] = item
            if item.entry != entry or directory != item.directory:
                # Upgrade legacy entries only if a concurrent patch has not already replaced them.
                with self.index.edit() as current:
                    if current.get(directory) == entry:
                        del current[directory]
                        current.setdefault(item.directory, item.entry)
        return list(seen.values())

    def rows(self) -> list[dict]:
        return [_row(item, self._can_finish(item)) for item in self._observations()]

    def unavailable(self) -> list[dict]:
        rows = [_row(item, self._can_finish(item)) for item in self._observations() if item.details is None]
        return sorted(rows, key=lambda row: row["name"].lower())

    def indexed(self) -> tuple[list[tuple[Path, str, dict]], list[tuple[Path, str]]]:
        found, away = [], []
        for item in self._observations():
            if item.details is None:
                away.append((Path(item.directory), item.entry.name))
            else:
                found.append((Path(item.directory), item.entry.name, item.details))
        return found, away

    def seen_directories(self, directories: Iterable[Path]) -> None:
        _recent(self.index.path).extend(directories)

    def _visible_patches(self, known: list[Observation]) -> list[Observation]:
        """Check reachable client targets for evidence of a dependency without adopting their markers."""
        found = game_locator.discovery(self.index.path.parent.parent)
        folders = {Path(game.exe).parent for game in found.candidates}
        folders.update(_recent(self.index.path).copy())
        indexed = {item.directory: item for item in known}
        visible = []
        for folder in folders:
            key = str(folder)
            saved = indexed.get(key)
            if saved is not None and saved.reason != "different_drive":
                continue
            if not folder.is_dir() or folder.resolve() != folder:
                continue
            item = _observe(key, Indexed(key))
            links = self._links(folder) if item.accessible(inspecting=True) else {}
            if dependency := item.untracked(links, self.versions):
                visible.append(dependency)
        return visible

    def games_using(self, version_id: str) -> library.Users:
        try:
            known = self._observations()
            return patch_tracking.users(known + self._visible_patches(known), version_id)
        except OSError:
            return library.Users(unresolved=("An inaccessible patch location",))

    def check(self, directory: Path, *, inspecting: bool = False) -> None:
        """Check the indexed location before treating any marker there as ours, including during repair."""
        entries = self.index.entries()
        key = str(directory) if str(directory) in entries else str(directory.resolve())
        item = _observe(key, entries.get(key, Indexed(key)))
        if not item.accessible(inspecting):
            raise OSError(f"Cannot verify the game directory at {key}. Check the drive and select the game again.")

    def begin(self, directory: Path, previous_details: dict, version_id: str, pending: str = "") -> None:
        self.check(directory)
        key, drive, _, inode = drives.fingerprint(directory)
        with self.index.edit() as entries:
            entry = entries.get(key, Indexed(marker.shown_name(previous_details, directory)))
            entry = replace(entry, drive=drive, inode=inode).recorded(previous_details)
            entries[key] = entry.starting(version_id, pending)

    def remember(self, directory: Path, details: dict, *, finished: bool = True) -> None:
        key, drive, _, inode = drives.fingerprint(directory)
        with self.index.edit() as entries:
            entry = entries.get(key, Indexed(key))
            if (entry.drive and drive != entry.drive) or (entry.inode and inode != entry.inode):
                raise OSError(f"The game directory changed at {directory}.")
            named = replace(entry, name=marker.shown_name(details, Path(key)), drive=drive, inode=inode)
            entries[key] = named.recorded(details, finished=finished)

    def begin_unpatch(self, directory: Path) -> None:
        key = str(directory.resolve(strict=True))
        with self.index.edit() as entries:
            item = _observe(key, entries.get(key, Indexed(key)))
            if item.reason is not None:
                raise OSError(f"Cannot verify the patch in {key}.")
            entries[key] = replace(item.entry, removing=True)

    def remove(self, directory: Path) -> None:
        """Only for a successful unpatch. Unreachable records require explicit forgetting instead."""
        key = str(directory.resolve(strict=True))
        with self.index.edit() as entries:
            if key in entries:
                if _observe(key, entries[key]).reason != "missing_marker":
                    raise OSError(f"Cannot confirm the patch was removed from {key}.")
                del entries[key]

    def forget(self, directory: str) -> dict:
        try:
            with self.index.edit() as entries:
                entry = entries.get(directory)
                if not entry or not _observe(directory, entry).forgettable:
                    name = entry.name if entry else directory
                    raise OSError(f"{name} may still have an active patch. Check its files before forgetting it.")
                del entries[directory]
        except OSError as exc:
            return {"status": "error", "message": str(exc)}
        return {"status": "success", "message": f"{entry.name} is forgotten."}

    def orphan_links(self, directory: Path) -> dict[str, str]:
        """Inspect only a selected directory and known OptiScaler folders without following linked folders."""
        self.check(directory, inspecting=True)
        return self._links(directory) if read_marker(directory) is None else {}

    def _links(self, directory: Path) -> dict[str, str]:
        folders = game_directory.directories_under(directory, version_placement.family_dirs())
        contents = game_directory.contents(directory, ("", *sorted(folders)))
        names = patch_record.made_by_the_plugin(contents, str(self.index.path.parent.absolute()))
        return {name: str(contents[name]) for name in names}

    @staticmethod
    def _can_relink(entries: dict[str, Indexed], item: Observation, previous: Path) -> bool:
        old = entries.get(str(previous))
        return item.reason is None and old is not None and _observe(str(previous), old).can_move_to(item.entry)

    def can_relink(self, directory: Path, previous: Path) -> bool:
        entries = self.index.entries()
        key = str(directory.resolve(strict=True))
        return self._can_relink(entries, _observe(key, entries.get(key, Indexed(key))), previous)

    def _can_finish(self, item: Observation) -> bool:
        try:
            directory = Path(item.directory)
            return item.interrupted and not self._links(directory) and read_marker(directory) is None
        except OSError:
            return False

    def recover(self, directory: Path, previous: Path | None = None, *, finish: bool = False) -> dict:
        """Re-index a confirmed patch. A copy never releases the original's dependency."""
        try:
            key = str(directory.resolve(strict=True))
            with self.index.edit() as entries:
                item = _observe(key, entries.get(key, Indexed(key)))
                if finish:
                    if previous is not None or not self._can_finish(item):
                        raise OSError("The patch has changed. Check its files again.")
                    del entries[key]
                    return {"status": "success", "message": "Cleared the interrupted operation. No game files changed."}
                if item.reason == "missing_marker" and previous is None and (links := self.orphan_links(directory)):
                    _, drive, _, inode = drives.fingerprint(directory)
                    entries[key] = replace(item.entry, drive=drive, inode=inode).with_links(links, self.versions)
                    return {"status": "success", "message": "Found patch links. Review them before repair.", "links": links}
                if item.reason or not item.details:
                    raise OSError(f"Cannot verify the patch in {key}.")
                if previous is not None:
                    if not self._can_relink(entries, item, previous):
                        raise OSError("The previous patch is still present or does not match this folder.")
                    del entries[str(previous)]
                entries[key] = replace(item.entry, name=marker.shown_name(item.details, Path(key)))
        except (OSError, RuntimeError) as exc:
            return {"status": "error", "message": str(exc)}
        return {"status": "success", "message": f"Found the patch in {key}."}
