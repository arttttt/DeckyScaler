"""How a library version of OptiScaler is laid into a game directory.

The version's archive is laid out as the game needs it, so the plan mirrors it: OptiScaler.dll
goes in under the chosen proxy DLL's name, OptiScaler.ini is placed (or the game's kept), and
every other file goes to the same relative path — except what is only for people reading the
archive (licenses, notes, Windows/Linux setup scripts). Every file in the directory that the plan
would remove or overwrite is backed up first, and only one proxy DLL may load OptiScaler.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath

from .bundle import VALID_DLL_NAMES
from .library import FAMILIES, Family, Installed
from .patch_record import PatchRecord, covers
from .patch_plan import BACKUP_SUFFIX, D3D12_DIR, INI_FILENAME, Copy, Link, Move, Operation, PlanError, preserving_existing

INJECTOR = "OptiScaler.dll"


@dataclass(frozen=True)
class Request:
    dll_name: str
    reset_ini: bool = False
    """Replace the game's OptiScaler.ini with the version's instead of keeping it."""
    libraries: tuple[Copy, ...] = ()
    """The copies of the user's libraries picked for the game (domain/library_placement)."""
    same_as_backup: frozenset[str] = frozenset()
    """Files in the directory with a backup beside it of the same content (patch_plan.preserving_existing)."""


def is_for_the_game(path: str) -> bool:
    """Whether an archive file belongs in the game directory (not licenses, notes or setup scripts)."""
    parts = PurePosixPath(path).parts
    name = parts[-1]
    if parts[0] == "Licenses" or name.endswith(".bat") or name.startswith("setup_"):
        return False
    return not (len(parts) == 1 and name.endswith(".txt"))


def linked_files(files: frozenset[str]) -> frozenset[str]:
    """The files of a version's archive (`files`) a patch links into a game at their own paths: all those for the
    game, but the injector (linked as the proxy DLL) and OptiScaler.ini (copied)."""
    return frozenset(path for path in files if path not in (INJECTOR, INI_FILENAME) and is_for_the_game(path))


def placed_dirs(files: frozenset[str]) -> tuple[str, ...]:
    """The directories of a game a version's files are linked into, every one on the way included, deepest first,
    and the game's own ("") last."""
    dirs = {str(parent) for path in linked_files(files) for parent in PurePosixPath(path).parents if str(parent) != "."}
    return (*sorted(dirs, key=lambda path: (-path.count("/"), path)), "")


def family_dirs() -> tuple[str, ...]:
    """The folders a version of any family keeps its own files in, whatever the library holds now: OptiScaler 10's
    OptiScaler/, 0.9's D3D12_Optiscaler/."""
    return tuple(sorted({family.main_dir for family in FAMILIES.values() if family.main_dir} | {D3D12_DIR}))


def lost_files(installed: Installed, present: frozenset[str]) -> frozenset[str]:
    """The files a game gets from a version (`is_for_the_game`) that it was unpacked with and are gone from it now
    (`present`): it is incomplete, and downloading it again brings them back. A lost licence or note is no loss to
    a game. Nothing for a version that keeps no list."""
    return frozenset(game_files(installed)) - present


def game_files(installed: Installed) -> tuple[str, ...]:
    """Files to fingerprint when installing or checking a shared version."""
    return tuple(path for path in installed.files or () if is_for_the_game(path))


def changed_files(installed: Installed, observed: dict[str, str | None]) -> frozenset[str]:
    """A missing file is already reported separately. An unreadable or replaced file needs the same repair."""
    if installed.checksums is None:
        return frozenset()
    return frozenset(
        name for name, digest in observed.items()
        if digest is None or installed.checksums.get(name) != digest
    )


def placed_every_file(patch: PatchRecord, version_files: frozenset[str]) -> bool:
    """Whether a game's patch placed every file its version holds now (`version_files`) that a patch links at its
    own path: one patched while some were gone lacks them until patched again."""
    return covers(patch, linked_files(version_files))


def plan_patch(entries: frozenset[str], files: frozenset[str], family: Family, request: Request) -> tuple[Operation, ...]:
    """The operations that patch a directory holding `entries` with a version whose archive holds `files`.

    The version's files are symlinks into the library, so a game holds no copy of OptiScaler. Only
    OptiScaler.ini is copied: OptiScaler writes the user's settings to it, which stay the game's own."""
    if request.dll_name not in VALID_DLL_NAMES:
        raise PlanError(f"Invalid proxy DLL name: {request.dll_name}")
    missing = family.required - files
    if missing:
        raise PlanError(f"The OptiScaler version lacks {', '.join(sorted(missing))}. Install it again.")

    operations: list[Operation] = []
    # Another proxy left in the directory would load OptiScaler a second time.
    for name in sorted(VALID_DLL_NAMES):
        if name in entries and name + BACKUP_SUFFIX not in entries:
            operations.append(Move(name, name + BACKUP_SUFFIX))
    operations.append(Link(INJECTOR, request.dll_name))

    fresh_ini = request.reset_ini or INI_FILENAME not in entries
    if fresh_ini:
        # The user's settings go into it after placing (Patcher, domain settings_layers).
        operations.append(Copy(INI_FILENAME, INI_FILENAME))

    operations += [Link(path, path) for path in sorted(linked_files(files))]

    operations += request.libraries
    return preserving_existing(tuple(operations), entries, request.same_as_backup)
