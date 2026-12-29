"""Filesystem and Lutris lookups for finding a game directory from its launch command."""

from __future__ import annotations

import fnmatch
import shlex
from dataclasses import replace
from pathlib import Path

from deckyscaler.domain import binary_keyvalues, epic, heroic, launch_target, lutris, steam
from deckyscaler.domain.launch_target import Discovery
from deckyscaler.infrastructure import epic as epic_library
from deckyscaler.infrastructure import heroic as heroic_library
from deckyscaler.infrastructure import lutris as lutris_library
from deckyscaler.infrastructure import steam as steam_library
from deckyscaler.infrastructure.launcher_files import verified_exe

__all__ = ["discovery", "verified_exe", "lutris_game_dir", "unreal_binaries_dir"]


def lutris_game_dir(command: list[str], home: Path) -> Path | None:
    """The wrapper can only act on a single, direct Wine launch."""
    if launch := lutris.launch(command):
        result = lutris_library.games(home, launch)
        if len(result.candidates) == 1 and not result.issues and result.candidates[0].source == "lutris":
            return Path(result.candidates[0].exe).parent
    return None


def _shortcut(home: Path, entry: dict, appid: str, prefix: str) -> Discovery:
    exe, options = entry.get("exe"), entry.get("launchoptions", "")
    if isinstance(exe, str) and isinstance(options, str):
        try:
            command = [exe.strip('"'), *shlex.split(options)]
        except ValueError:
            return Discovery(issues=("Could not read the shortcut launch options.",))
        client = Path(command[0])
        if client.name.lower() == epic.CLIENT:
            return epic_library.shortcut(home, appid, prefix, client, command[1:])
        if prefix:
            return Discovery(issues=("Choose an Epic Games Launcher shortcut for this prefix.",))
        if launch := heroic.launch(command):
            return heroic_library.games(home, launch)
        if selection := lutris.launch(command):
            return lutris_library.games(home, selection)
    return Discovery(issues=("The shortcut does not identify a supported game. Choose the game folder manually.",))


def discovery(home: Path, *, appid: str = "", prefix: str = "") -> Discovery:
    """Return possible installations without running shortcuts or choosing between profiles."""
    if not appid:
        if prefix:
            return epic_library.games(Path(prefix), [])
        return Discovery.combine(heroic_library.games(home), lutris_library.games(home), epic_library.known_games(home))
    results = []
    for root in steam_library.steam_roots(home):
        for path in sorted(root.glob("userdata/*/config/shortcuts.vdf")):
            try:
                shortcuts = binary_keyvalues.parse(path.read_bytes())
            except (OSError, ValueError, RecursionError):
                results.append(Discovery(issues=(f"Could not read Steam shortcuts in {path.parent.parent}.",)))
                continue
            for shortcut_id, entry in steam.shortcut_entries(shortcuts):
                if shortcut_id != appid:
                    continue
                result = _shortcut(home, entry, appid, prefix)
                candidates = tuple(
                    replace(game, profile=str(path.parent.parent), appid=appid) for game in result.candidates
                )
                results.append(replace(result, candidates=candidates))
    found = Discovery.combine(*results)
    if len(found.candidates) > 1:
        warning = "Several launches match this shortcut. Check the Steam profile and game path."
        return replace(found, issues=(*found.issues, warning))
    return found


def unreal_binaries_dir(root: Path) -> Path | None:
    """For an Unreal Engine install, the directory of `<Project>/Binaries/Win64/<Game>.exe`."""
    for candidate in sorted(root.glob("*/*/*/*")):
        path = str(candidate)
        if fnmatch.fnmatch(path, launch_target.UNREAL_BINARY_PATTERN) and "/Engine/" not in path:
            return candidate.parent
    return None
