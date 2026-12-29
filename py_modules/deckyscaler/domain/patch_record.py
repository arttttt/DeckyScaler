"""What a patch did to a game directory, recorded in its marker before the first file lands.

Unpatching undoes exactly that record: it removes the files the patch placed, restores the
backups it made and removes the directories it created. It touches nothing else, so it works
for any OptiScaler layout and for versions no longer in the library. An update beside an
original is a conflict: neither file can be discarded.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath

from . import bundle, library
from .patch_plan import (
    BACKUP_SUFFIX,
    INI_FILENAME,
    Copy,
    DeleteFile,
    Link,
    Move,
    Operation,
    PlanError,
)

LINK_PREFIX = "link:"
"""What identifies a placed symlink in place of a sha256: `link:` and the path it points to. A link is
ours while it points where we pointed it, whether or not its target still exists."""

SAVED_SUFFIX = ".deckyscaler-saved"

FORMAT = 2
"""Markers without this format come from plugin versions before the record existed."""


@dataclass(frozen=True)
class Placed:
    path: str
    sha256: str | None
    """The content placed (a link's is its target, see LINK_PREFIX); None for a file a program rewrites
    (OptiScaler's ini, a library's settings)."""


@dataclass(frozen=True)
class Backup:
    original: str
    backup: str


@dataclass(frozen=True)
class PatchRecord:
    placed: tuple[Placed, ...]
    backups: tuple[Backup, ...]
    created_dirs: tuple[str, ...]
    owned_dirs: tuple[str, ...] = ()
    """Provider directories recorded by earlier versions. Unlisted files inside them stay."""
    fingerprints: dict[str, str] = field(default_factory=dict)
    """The originals before moving them, by backup name, and the initial content of editable files."""


@dataclass(frozen=True)
class RemoveDirIfEmpty:
    name: str


def record(
    operations: tuple[Operation, ...],
    entries: frozenset[str],
    bundle_hashes: dict[str, str],
    carried_over: frozenset[str] = frozenset(),
    rewritten: frozenset[str] = frozenset(),
    owned_dirs: tuple[str, ...] = (),
    links: frozenset[str] = frozenset(),
) -> PatchRecord:
    """The record of a patch plan, made before it runs.

    `entries` is the game directory before the patch, by path, every directory a placed file goes into among them
    when it was there (a directory not among them is the patch's own); `bundle_hashes` maps every bundle file the
    plan copies to its sha256. `carried_over` names files a
    previous patch placed that this one keeps as they are (the user's OptiScaler.ini settings).
    `rewritten` names placed files a program rewrites besides OptiScaler.ini, and `owned_dirs` directories
    whose every file is the patch's: only those the patch creates are recorded as its own. `links` names the links
    among `entries`: what is behind one (a folder shared with other games) isn't listed, so nothing at or below one
    is the patch's.
    """
    placed: dict[str, Placed] = {path: Placed(path, None) for path in sorted(carried_over)}
    backups: list[Backup] = []
    for operation in operations:
        match operation:
            case Move(source, destination) if destination == source + BACKUP_SUFFIX:
                backups.append(Backup(source, destination))
            case Copy(source, destination) | Link(source, destination):
                sha = None if destination == INI_FILENAME or destination in rewritten else bundle_hashes[source]
                placed[destination] = Placed(destination, sha)
    # A backup beside a file the patch places, the file itself gone, was set aside by a patch whose record was lost:
    # it is the original this patch restores.
    backups += [
        Backup(path, f"{path}{BACKUP_SUFFIX}") for path in placed if path not in entries and f"{path}{BACKUP_SUFFIX}" in entries
    ]
    created = sorted(
        {
            str(parent)
            for item in placed
            for parent in PurePosixPath(item).parents
            if str(parent) != "." and str(parent) not in entries and not any(parent.is_relative_to(link) for link in links)
        },
        key=lambda path: (-path.count("/"), path),
    )
    owned = tuple(directory for directory in owned_dirs if directory in created)
    return PatchRecord(tuple(placed.values()), tuple(backups), tuple(created), owned)


def made_by_the_plugin(contents: dict[str, str | None], plugin_home: str) -> tuple[str, ...]:
    """Only links into a version's files at the path a patch would use."""
    versions = PurePosixPath(plugin_home) / "library" / "versions"
    found = []
    for path, target in contents.items():
        if target is None or not PurePosixPath(target).is_relative_to(versions):
            continue
        parts = PurePosixPath(target).relative_to(versions).parts
        if len(parts) < 3 or parts[1] != library.FILES_DIRNAME or ".." in parts:
            continue
        name = path.removesuffix(BACKUP_SUFFIX)
        if "/".join(parts[2:]) == ("OptiScaler.dll" if name in bundle.VALID_DLL_NAMES else name):
            found.append(path)
    return tuple(sorted(found))


def left_behind(links: tuple[str, ...]) -> tuple[Operation | RemoveDirIfEmpty, ...]:
    """Only links we recognise and the directories that held them, if empty."""
    holding = {str(parent) for path in links for parent in PurePosixPath(path).parents if str(parent) != "."}
    return (
        *(DeleteFile(path) for path in links),
        *(RemoveDirIfEmpty(path) for path in sorted(holding, key=lambda path: (-path.count("/"), path))),
    )


def after_undo(entries: frozenset[str], undo: tuple[Operation | RemoveDirIfEmpty, ...]) -> dict[str, str]:
    """Map the projected paths after an undo to the paths that hold them now."""
    remaining = {name: name for name in entries}
    for operation in undo:
        match operation:
            case DeleteFile(name):
                remaining.pop(name, None)
            case Move(source, destination):
                if destination in remaining:
                    raise PlanError(f"Cannot move {source} over {destination}. Both files were kept.")
                remaining[destination] = remaining.pop(source)
            case RemoveDirIfEmpty(name):
                if not any(path.startswith(name + "/") for path in remaining):
                    remaining.pop(name, None)
    return remaining


def protected_record(
    patch: PatchRecord, originals: dict[str, str], editable: dict[str, str],
    previous: PatchRecord | None, carried: frozenset[str],
) -> PatchRecord:
    """Carry both an edited INI and its original backup across a repatch."""
    backups = patch.backups
    fingerprints = {**originals, **editable}
    if previous:
        retained = tuple(b for b in previous.backups if b.original in carried)
        backups += retained
        for path in (*carried, *(b.backup for b in retained)):
            if path in previous.fingerprints:
                fingerprints[path] = previous.fingerprints[path]
    return replace(patch, backups=backups, fingerprints=fingerprints)


def to_json(patch: PatchRecord, complete: bool) -> dict:
    return {
        "format": FORMAT,
        "complete": complete,
        "placed": [{"path": p.path, "sha256": p.sha256} for p in patch.placed],
        "backups": [{"original": b.original, "backup": b.backup} for b in patch.backups],
        "created_dirs": list(patch.created_dirs),
        "owned_dirs": list(patch.owned_dirs),
        **({"fingerprints": patch.fingerprints} if patch.fingerprints else {}),
    }


def _relative(name: str) -> bool:
    if not isinstance(name, str) or not name or "\0" in name:
        return False
    path = PurePosixPath(name)
    return bool(path.parts) and not path.is_absolute() and ".." not in path.parts and str(path) == name


def parse(marker: dict) -> PatchRecord | None:
    """The record in a marker; None for one with no record that reads: the original Decky Framegen's, or damaged."""
    if marker.get("format") != FORMAT or not isinstance(marker.get("complete", True), bool):
        return None
    try:
        if not all(isinstance(marker.get(key, []), list) for key in ("placed", "backups", "created_dirs", "owned_dirs")):
            return None
        patch = PatchRecord(
            tuple(Placed(p["path"], p["sha256"]) for p in marker["placed"]),
            tuple(Backup(b["original"], b["backup"]) for b in marker["backups"]),
            tuple(marker["created_dirs"]),
            tuple(marker.get("owned_dirs", [])),
            marker.get("fingerprints", {}),
        )
        if any(b.backup != b.original + BACKUP_SUFFIX for b in patch.backups):
            return None
        if any(p.sha256 is not None and (not isinstance(p.sha256, str) or not p.sha256) for p in patch.placed):
            return None
        if not isinstance(patch.fingerprints, dict) or not all(isinstance(v, str) and v for v in patch.fingerprints.values()):
            return None
        names = [p.path for p in patch.placed] + [b.backup for b in patch.backups]
        if len(set(names)) != len(names) or not set(patch.fingerprints) <= set(names):
            return None
        paths = (*names, *(b.original for b in patch.backups), *patch.created_dirs, *patch.owned_dirs)
        if not all(_relative(path) for path in paths) or {bundle.MARKER_FILENAME, bundle.UPSTREAM_MARKER_FILENAME} & set(paths):
            return None
        return patch
    except (KeyError, TypeError):
        return None


OK = "ok"
INCOMPLETE = "incomplete"
UPSTREAM = "upstream"
DAMAGED = "damaged"


def state(marker: dict) -> str:
    """What the plugin's marker says of its patch: OK; INCOMPLETE when the patch stopped before its last file (its
    record still undoes what landed); DAMAGED when it holds no record that reads (a write cut short, an edit by
    hand): the patch is the plugin's, but how to undo it is lost, and patching again makes a new one."""
    if parse(marker) is None:
        return DAMAGED
    return OK if marker.get("complete", True) else INCOMPLETE


def state_of(name: str, marker: dict) -> str:
    """What a game's marker says: a record that reads goes by itself, whatever the file is called (a few early builds
    wrote theirs under the original's name, FRAMEGEN_PATCH, and it undoes their patch exactly); with none, the
    original Decky Framegen's marker is UPSTREAM, undone by a reset, and the plugin's own is DAMAGED."""
    if name == bundle.UPSTREAM_MARKER_FILENAME and "format" not in marker:
        return UPSTREAM
    return state(marker)


def placed_by(patch: PatchRecord | None, path: str) -> bool:
    """Whether a recorded patch placed `path` (a file the directory had before is someone else's)."""
    return patch is not None and any(item.path == path for item in patch.placed)


def check_owner(details: dict, appid: str | None, launcher: dict | None) -> None:
    """A manual or wrapper command cannot silently discard Steam's launch options."""
    steam = str(details.get("appid") or "")
    if steam and steam != appid:
        raise PlanError(f"This patch belongs to Steam game {steam}. Manage it from the Steam game page.")
    if ("launcher" in details) != (launcher is not None) and details:
        raise PlanError("This folder already has a patch. Manage it where it was installed.")
    if launcher is not None and (appid or steam or details.get("through")):
        raise PlanError("Check which launcher owns this patch before continuing.")


def editable_ini(patch: PatchRecord | None, complete: bool, current: dict[str, str | None]) -> bool:
    """A missing backup may mean the INI is still (or already again) the user's original."""
    content = current.get(INI_FILENAME)
    if not patch or not complete or not content or content.startswith(LINK_PREFIX) or not placed_by(patch, INI_FILENAME):
        return False
    return all(
        current.get(b.backup) and current[b.backup] == patch.fingerprints.get(b.backup, current[b.backup])
        for b in patch.backups if b.original == INI_FILENAME
    )


def intact(patch: PatchRecord, current: dict[str, str | None]) -> bool:
    """Whether everything the patch placed is still there as it placed it (OptiScaler.ini, which
    OptiScaler rewrites, only has to be there)."""
    return all(
        item.path in current and (item.sha256 is None or current[item.path] == item.sha256) for item in patch.placed
    )


FILE = "file"
"""What a placed path is now when it is a file of its own, told without reading it (game_directory.placed_kinds)."""


def changed(patch: PatchRecord, now: dict[str, str | None]) -> tuple[str, ...]:
    """The files a patch placed that aren't as it placed them, told without reading any (`now` maps each placed path
    to a link's identity while its target is there, FILE for a file, None when it is gone): gone, a link leading
    nowhere, a link replaced by a file (a game update put its own there), or a link pointing elsewhere. A copy, or a
    file a program rewrites, only has to be there."""
    return tuple(
        item.path
        for item in patch.placed
        if now.get(item.path) is None
        or (item.sha256 is not None and item.sha256.startswith(LINK_PREFIX) and now[item.path] != item.sha256)
    )


def taken_back(patch: PatchRecord, now: dict[str, str | None]) -> tuple[str, ...]:
    """The links a patch placed whose place a file took since (`now` as for `changed`): a game update, or Steam's
    Verify putting the game's own back."""
    return tuple(
        item.path
        for item in patch.placed
        if item.sha256 is not None and item.sha256.startswith(LINK_PREFIX) and now.get(item.path) == FILE
    )


def _someone_elses(item: Placed | None, there: str | None) -> bool:
    """Whether what is at a path of the game now is someone else's, which Unpatch leaves where it is: not what the
    patch placed there (`item`, None when it placed nothing there, so anything there is someone else's). `there` is
    what the path is now (a link's identity, a file's sha256, or FILE; None when gone). A file a program rewrites (no
    content recorded) stays the patch's; so does a file where a copy was, told without reading it (FILE), as it can't
    be told from the copy."""
    if there is None:
        return False
    if item is None:
        return True
    if item.sha256 is None:
        return there.startswith(LINK_PREFIX)
    if there == FILE:
        return item.sha256.startswith(LINK_PREFIX)
    return there != item.sha256


def unrestorable(patch: PatchRecord, now: dict[str, str | None]) -> tuple[str, ...]:
    """The files of the game's own a patch set aside that Unpatch can't put back: their backup is gone, and nothing of
    someone else's is in their place (_someone_elses: what Unpatch leaves, or the game's own put back where the patch
    placed nothing), so the game is without its own until Steam verifies it. `now` is what each placed path, backup
    and original is (a link's identity, a file's sha256, or FILE; None or absent when gone, or for a link leading
    nowhere told without reading)."""
    placed = {item.path: item for item in patch.placed}
    return tuple(
        backup.original
        for backup in patch.backups
        if now.get(backup.backup) is None and not _someone_elses(placed.get(backup.original), now.get(backup.original))
    )


def covers(patch: PatchRecord, paths: frozenset[str]) -> bool:
    """Whether the patch placed every one of `paths`: a version's files that came back after it was patched while
    some were gone (`version_placement.linked_files`) are not in the game until it is patched again."""
    return paths <= {item.path for item in patch.placed}


def plan_unpatch(
    patch: PatchRecord, current: dict[str, str | None], keep: frozenset[str] = frozenset(),
    marker: str | None = bundle.MARKER_FILENAME, *, incomplete: bool = False,
) -> tuple[Operation | RemoveDirIfEmpty, ...]:
    """Undo only verified placements. An interrupted move may still have the original in place.
    A repatch (marker=None) keeps the record until its replacement has been published."""
    operations: list[Operation | RemoveDirIfEmpty] = []
    placed = {item.path: item for item in patch.placed}
    protected = set()
    restores = []
    for backup in patch.backups:
        name, saved = backup.original, backup.backup
        original = patch.fingerprints.get(saved)
        if saved not in current:
            # Before the backup step, or after a restore. Even the bytes may match the patch's.
            here = current.get(name)
            if original == here or ((incomplete or original is None) and not (here or "").startswith(LINK_PREFIX)):
                protected.add(name)
            continue
        if (original is not None and current[saved] != original) or _someone_elses(placed.get(name), current.get(name)):
            raise PlanError(f"Check {name} and {saved}. One has changed. Both files were kept.")
        if name not in keep:
            restores.append(Move(saved, name))
    for item in patch.placed:
        name = item.path
        if name not in current or name in protected:
            continue
        if _someone_elses(item, current[name]):
            if (current[name] or "").startswith(LINK_PREFIX):
                raise PlanError(f"The link at {name} has changed. Check its target before continuing.")
            continue
        if name in keep:
            continue
        if item.sha256 is None and current[name] != patch.fingerprints.get(name):
            if marker is None or any(move.destination == name for move in restores):
                destination = name + SAVED_SUFFIX
                if destination in current:
                    raise PlanError(f"Cannot move {name} over {destination}. Both files were kept.")
                operations.append(Move(name, destination))
            continue
        operations.append(DeleteFile(name))
    operations += restores
    operations += [RemoveDirIfEmpty(path) for path in patch.created_dirs]
    if marker is not None:
        operations.append(DeleteFile(marker))
    return tuple(operations)
