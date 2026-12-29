"""What is known about a patch even when its files cannot be reached."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import PurePosixPath

from . import library, patch_record


@dataclass(frozen=True)
class Indexed:
    name: str
    drive: str | None = None
    inode: int | None = None
    versions: tuple[str, ...] = ()
    """Every version still needed. An empty tuple means the version is unknown."""
    dll: str = ""
    patched_at: str = ""
    appid: str = ""
    launcher: dict | None = None
    pending: str = ""
    removing: bool = False

    def starting(self, version: str, pending: str = "") -> Indexed:
        """A failure before the new marker lands can leave either version's files in use."""
        return replace(self, versions=tuple(dict.fromkeys((*self.versions, version))), pending=pending, removing=False)

    def recorded(self, details: dict, *, finished: bool = False) -> Indexed:
        """Only publication of a completed patch can release a previous version.
        Reading a complete marker may just be seeing the old one after an interruption.
        """
        version = details.get("optiscaler_version")
        if not isinstance(version, str) or not version or patch_record.parse(details) is None:
            return self
        versions = (version,) if finished and details.get("complete") is True else self.starting(version).versions
        patched_at = str(details.get("patched_at") or "")
        return replace(
            self, versions=versions, dll=str(details.get("dll_name") or ""),
            patched_at=patched_at, appid=str(details.get("appid") or ""),
            launcher=details.get("launcher") if isinstance(details.get("launcher"), dict) else None,
            pending="" if finished or patched_at == self.pending else self.pending,
            removing=self.removing and not finished,
        )

    def with_links(self, links: dict[str, str], versions: PurePosixPath) -> Indexed:
        """Only infer dependencies from links into the library's version directories."""
        found = set(self.versions)
        for target in map(PurePosixPath, links.values()):
            if target.is_relative_to(versions) and ".." not in target.parts:
                parts = target.relative_to(versions).parts
                if len(parts) >= 3 and parts[1] == library.FILES_DIRNAME:
                    found.add(parts[0])
        return replace(self, versions=tuple(sorted(found)))

    def volume_issue(self, removable: bool, mounted: bool, drive: str | None) -> str | None:
        if not mounted:
            return "offline"
        if removable and drive is None:
            return "unknown_drive"
        if self.drive != drive and (self.drive is not None or self.inode is not None):
            return "different_drive"
        return None

    def matches(self, other: Indexed) -> bool:
        """An explicit move needs more evidence than the name of a game or the version of a DLL."""
        return bool(self.patched_at and self.versions) and (
            self.patched_at == other.patched_at and self.appid == other.appid and self.launcher == other.launcher
            and self.dll == other.dll and self.versions == other.versions
        )

    def accepts(self, other: Indexed) -> bool:
        return not self.patched_at or self.matches(other) or bool(
            self.pending and self.pending == other.patched_at and self.versions == other.versions
        )


@dataclass(frozen=True)
class Observation:
    directory: str
    entry: Indexed
    reason: str | None = None
    details: dict | None = None

    @property
    def forgettable(self) -> bool:
        return self.reason in ("offline", "different_drive", "missing")

    @property
    def interrupted(self) -> bool:
        """Only two write boundaries legitimately leave no marker in a reachable directory."""
        return self.reason == "missing_marker" and (
            self.entry.removing or (bool(self.entry.pending) and not self.entry.patched_at)
        )

    def accessible(self, inspecting: bool) -> bool:
        # A manual repair must not take over a launcher patch whose marker was lost.
        return self.reason is None or (
            self.reason in ("missing_marker", "damaged") and (inspecting or self.entry.launcher is None)
        )

    @property
    def versions(self) -> tuple[str, ...]:
        """Conflicting evidence can mean a second live dependency, even for a known original patch."""
        return () if self.reason == "changed" else self.entry.versions

    def can_move_to(self, other: Indexed) -> bool:
        return self.entry.matches(other) and (
            self.reason == "missing" or
            (self.reason in ("offline", "different_drive") and self.entry.drive is not None
             and self.entry.drive == other.drive and self.entry.inode == other.inode)
        )

    def untracked(self, links: dict[str, str], versions: PurePosixPath) -> Observation | None:
        """A launch target alone proves nothing. A readable marker or surviving links protect their versions."""
        if self.reason == "missing_marker" and not links:
            return None
        if not self.accessible(inspecting=True):
            return self
        return Observation(self.directory, self.entry.with_links(links, versions), "untracked")


def users(observations: list[Observation], version: str) -> library.Users:
    patched, away, unresolved = [], [], []
    for item in observations:
        if item.versions and version not in item.versions:
            continue
        if item.reason in ("offline", "different_drive"):
            away.append(item.entry.name)
        elif item.reason or not item.versions:
            unresolved.append(item.entry.name)
        else:
            patched.append(item.entry.name)
    return library.Users(tuple(sorted(patched)), tuple(sorted(away)), tuple(sorted(unresolved)))
