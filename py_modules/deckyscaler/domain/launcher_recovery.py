"""When a folder and its launcher disagree, keep ownership and file removal separate."""

from __future__ import annotations

from dataclasses import replace
from pathlib import PurePosixPath

from . import patch_record
from .launcher_routes import Route
from .patch_plan import DeleteFile, PlanError


def relocated(bound: tuple[Route, ...], directory: PurePosixPath) -> tuple[Route, ...]:
    """Keep the EXE's path inside the installation when an entire game is moved or copied."""
    updated = []
    for route in bound:
        game = route.game
        inside = route.directory.relative_to(game.install)
        root = directory
        for _ in inside.parts:
            root = root.parent
        if root == root.parent or root / inside != directory:
            raise PlanError("The new folder does not match the layout recorded for this game.")
        updated.append(replace(route, game=replace(
            game, install=str(root), exe=str(directory / PurePosixPath(game.exe).name),
        )))
    return tuple(updated)


def cleanup(recorded: patch_record.PatchRecord, current: dict[str, str | None], incomplete: bool) -> tuple:
    """Leave originals in their backup files. Never reinstall game files into an abandoned directory."""
    # Keep the normal undo's ownership checks, including protection for an interrupted backup.
    # Only its deletions and empty-directory removals belong in a cleanup.
    return tuple(
        step for step in patch_record.plan_unpatch(recorded, current, incomplete=incomplete)
        if isinstance(step, (DeleteFile, patch_record.RemoveDirIfEmpty))
    )


def availability(reason: str | None, forgettable: bool) -> tuple[str, str, list[str]]:
    """A missing path alone is no evidence that the game or its patch is gone."""
    messages = {
        "offline": "Reconnect the drive to check this installation.",
        "different_drive": "A different drive is mounted at the recorded location.",
        "unknown_drive": "The drive could not be identified.",
        "missing": "The folder may have moved. Select it to recover the patch.",
        "changed": "The folder or patch record no longer matches this installation.",
        "unreadable": "Check access to this folder and try again.",
        "missing_marker": "The patch record is missing. Review any remaining links.",
        "damaged": "The patch record is unreadable. Check it before making changes.",
    }
    if reason in ("damaged", "missing_marker"):
        return "damaged", messages[reason], ["recover"] if reason == "missing_marker" else []
    state = "conflict" if reason == "changed" else "unavailable"
    return state, messages.get(reason, "Check the game folder."), ["forget"] if forgettable else []


def installed_state(sources: list[str], missing: int, complete: bool) -> tuple[str, str, list[str]]:
    if "conflict" in sources:
        return "conflict", "Another game is now installed at this path.", []
    if missing == len(sources):
        return "leftovers", "The recorded game executables are missing.", ["cleanup"]
    if not complete:
        return "damaged", "The previous patch stopped partway through. Review its files.", ["unpatch"]
    unlink = ["unbind"] if len(sources) > 1 else []
    if missing:
        return "unlisted", "A game executable is missing. Unlink that launch to keep the others.", unlink
    actions = ["patch", "unpatch", *unlink]
    if "unavailable" in sources:
        return "unlisted", "Launcher data is unavailable. Check the last known folder.", actions
    if "unlisted" in sources:
        return "unlisted", "A launcher no longer lists this installation.", actions
    return "ready", "", actions
