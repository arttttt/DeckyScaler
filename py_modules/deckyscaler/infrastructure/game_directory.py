"""Reading game directories and the files a patch copies, and carrying out patch plans."""

from __future__ import annotations

import logging
import os
import shutil
import stat
from pathlib import Path, PurePosixPath

from deckyscaler.domain import patch_record
from deckyscaler.domain import patch_plan as plan
from deckyscaler.infrastructure import files

log = logging.getLogger(__name__)


def bundle_hashes(source: Path, operations: tuple[plan.Operation, ...]) -> dict[str, str]:
    """The identity of every file a plan places, by its path in `source`: a copy's sha256, a link's target."""
    hashes: dict[str, str] = {}
    for operation in operations:
        match operation:
            case plan.Copy(origin, _):
                hashes[origin] = files.sha256(source / origin)
            case plan.Link(origin, _):
                # An absolute origin wins the join: it is its own target.
                if not (source / origin).is_file():
                    raise FileNotFoundError(source / origin)
                hashes[origin] = _link_identity(str((source / origin).absolute()))
    return hashes


def _link_identity(target: str) -> str:
    return f"{patch_record.LINK_PREFIX}{target}"


def _recorded_paths(patch: patch_record.PatchRecord) -> list[str]:
    """The paths a recorded patch names: what it placed, its backups, and the originals it set aside as them."""
    named = [item.path for item in patch.placed]
    for backup in patch.backups:
        named += [backup.backup, backup.original]
    return list(dict.fromkeys(named))


def checked_path(directory: Path, name: str) -> Path:
    """Check every parent before inspecting or writing a path inside the game."""
    relative = PurePosixPath(name)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise OSError(f"Invalid game path: {name}")
    parent = directory
    for part in relative.parts[:-1]:
        parent /= part
        try:
            if not stat.S_ISDIR(parent.lstat().st_mode):
                raise OSError(f"Expected a local directory at {parent}. Check the path before continuing.")
        except FileNotFoundError:
            break
    return directory / name


def identity(directory: Path, name: str) -> str | None:
    full = checked_path(directory, name)
    try:
        mode = full.lstat().st_mode
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(mode):
        return _link_identity(os.readlink(full))
    if not stat.S_ISREG(mode):
        raise OSError(f"Expected a file at {full}.")
    return files.sha256(full)


def current_state(directory: Path, patch: patch_record.PatchRecord) -> dict[str, str | None]:
    """The identity now of every file a recorded patch placed, backed up or set aside that is still there: a symlink's
    target (even a dangling one), a file's sha256."""
    paths = _recorded_paths(patch)
    paths += [p.path + patch_record.SAVED_SUFFIX for p in patch.placed if p.sha256 is None]
    return {path: value for path in paths if (value := identity(directory, path)) is not None}


def operation_state(directory: Path, operations: tuple) -> dict[str, str | None]:
    """Snapshot the game paths a preview refers to, including absent destinations."""
    state = {}
    for operation in operations:
        match operation:
            case plan.Move(source, destination):
                names = (source, destination)
            case plan.Copy(_, name) | plan.Link(_, name):
                names = (name,)
            case _:
                names = (operation.name,)
        for name in names:
            if name not in state:
                path = checked_path(directory, name)
                state[name] = "directory" if not path.is_symlink() and path.is_dir() else identity(directory, name)
                if state[name] == "directory" and isinstance(operation, (plan.RemoveTree, plan.RemoveFileOrTree)):
                    for child in path.rglob("*"):
                        relative = child.relative_to(directory).as_posix()
                        state[relative] = "directory" if not child.is_symlink() and child.is_dir() else identity(directory, relative)
    return state


def executable_state(directory: Path) -> dict[str, tuple[int, int, int, int]]:
    """Bind a preview to the selected installation even if only its EXE is replaced."""
    state = {}
    for path in directory.iterdir():
        if path.suffix.lower() == ".exe":
            info = path.stat()
            state[path.name] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    return state


def contents(directory: Path, dirs: tuple[str, ...]) -> dict[str, str | None]:
    """Every entry right in each of `dirs` of a game directory ("" for its own), by its path in the game, with where
    it points when it is a link (None for a file or a directory). A directory reached through a link is never looked
    into."""
    found: dict[str, str | None] = {}
    for name in dirs:
        relative = PurePosixPath(name)
        folder = directory / relative
        if any((directory / step).is_symlink() for step in (relative, *relative.parents) if str(step) != ".") or not folder.is_dir():
            continue
        for entry in os.scandir(folder):
            found[str(relative / entry.name)] = os.readlink(entry.path) if entry.is_symlink() else None
    return found


def directories_under(directory: Path, roots: tuple[str, ...]) -> frozenset[str]:
    """Every directory in each of `roots` of a game directory, the root included, by its path in the game. A
    directory reached through a link is never looked into."""
    found: set[str] = set()
    for root in roots:
        top = directory / root
        if top.is_symlink() or not top.is_dir():
            continue
        for current, _, _ in os.walk(top):  # a linked directory is listed by its parent, never walked into
            found.add(Path(current).relative_to(directory).as_posix())
    return frozenset(found)


def placed_kinds(directory: Path, patch: patch_record.PatchRecord) -> dict[str, str | None]:
    """What each file a recorded patch placed, backed up or set aside is now, without reading any: a link by where it
    points while that is there, patch_record.FILE for a file, None when it is gone or a link leads nowhere."""
    kinds: dict[str, str | None] = {}
    for path in _recorded_paths(patch):
        full = directory / path
        if full.is_symlink():
            kinds[path] = _link_identity(os.readlink(full)) if full.exists() else None
        else:
            kinds[path] = patch_record.FILE if full.is_file() else None
    return kinds


def same_as_backup(directory: Path, entries: frozenset[str]) -> frozenset[str]:
    """The files among `entries` with a backup beside them (X.b) of the same content; a link is never one."""
    return frozenset(
        name
        for name in entries
        if f"{name}{plan.BACKUP_SUFFIX}" in entries
        and not (directory / name).is_symlink()
        and not (directory / f"{name}{plan.BACKUP_SUFFIX}").is_symlink()
        and files.files_match(directory / name, directory / f"{name}{plan.BACKUP_SUFFIX}")
    )


def listing(directory: Path) -> tuple[frozenset[str], frozenset[str]]:
    """The names in a game directory and in its plugins/ subdirectory (empty when there is none)."""
    entries = frozenset(entry.name for entry in directory.iterdir())
    plugins = directory / plan.PLUGINS_DIR
    plugin_entries = frozenset(entry.name for entry in plugins.iterdir()) if not plugins.is_symlink() and plugins.is_dir() else frozenset()
    return entries, plugin_entries


def execute(operations: tuple, directory: Path, copy_root: Path) -> None:
    """Carry out a plan in order, copying from `copy_root`. Filesystem errors propagate; INI edit failures are only logged."""
    for operation in operations:
        match operation:
            case plan.Move(source, destination):
                origin = checked_path(directory, source)
                target = checked_path(directory, destination)
                if os.path.lexists(target) and not (
                    destination == source + plan.BACKUP_SUFFIX and not origin.is_symlink()
                    and not target.is_symlink() and files.files_match(origin, target)
                ):
                    raise FileExistsError(f"Cannot move {origin} over {target}. Both files were kept.")
                origin.rename(target)
                log.info(f"Moved {source} → {destination} in {directory}")
            case plan.DeleteFile(name):
                checked_path(directory, name).unlink()
                log.info(f"Removed {name} from {directory}")
            case plan.RemoveTree(name):
                shutil.rmtree(checked_path(directory, name))
                log.info(f"Removed directory {name} from {directory}")
            case plan.RemoveFileOrTree(name):
                path = checked_path(directory, name)
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink()
                log.info(f"Removed legacy {name} from {directory}")
            case plan.Copy(origin, destination):
                target = checked_path(directory, destination)
                target.parent.mkdir(parents=True, exist_ok=True)
                with (copy_root / origin).open("rb") as src, target.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                shutil.copystat(copy_root / origin, target)
                log.info(f"Copied {origin} → {destination} in {directory}")
            case plan.Link(origin, destination):
                # As in bundle_hashes, an absolute origin points the link outside the library.
                target = checked_path(directory, destination)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.symlink((copy_root / origin).absolute(), target)
                log.info(f"Linked {destination} → {copy_root / origin} in {directory}")
            case patch_record.RemoveDirIfEmpty(name):
                path = checked_path(directory, name)
                if not path.is_symlink() and path.is_dir() and not any(path.iterdir()):
                    path.rmdir()
                    log.info(f"Removed empty directory {name} from {directory}")


def edit_ini(ini_file: Path, transform, action: str) -> bool:
    """Apply a pure INI transform to a file; failures are logged, never raised."""
    if not ini_file.exists():
        log.warning(f"OptiScaler.ini not found at {ini_file}")
        return False
    try:
        if files.rewrite_text(ini_file, transform):
            log.info(f"OptiScaler.ini: {action} ({ini_file})")
        return True
    except Exception as exc:
        log.error(f"Failed to {action} in {ini_file}: {exc}")
        return False
