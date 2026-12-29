"""Filesystem and Lutris lookups for finding a game directory from its launch command."""

from __future__ import annotations

import fnmatch
import json
import logging
import shlex
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

from deckyscaler.domain import binary_keyvalues, heroic, launch_target, steam
from deckyscaler.domain.launch_target import Discovery
from deckyscaler.infrastructure import heroic as heroic_library
from deckyscaler.infrastructure import steam as steam_library
from deckyscaler.infrastructure.launcher_files import verified_exe

__all__ = ["discovery", "verified_exe", "lutris_game_dir", "unreal_binaries_dir"]

log = logging.getLogger(__name__)


def _shortcut(home: Path, entry: dict) -> Discovery:
    exe, options = entry.get("exe"), entry.get("launchoptions", "")
    if isinstance(exe, str) and isinstance(options, str):
        try:
            command = [exe.strip('"'), *shlex.split(options)]
        except ValueError:
            command = []
        if launch := heroic.launch(command):
            return heroic_library.games(home, launch)
    return Discovery(issues=("The shortcut does not identify a supported game. Choose the game folder manually.",))


def discovery(home: Path, *, appid: str = "", prefix: str = "") -> Discovery:
    """Return possible installations without running shortcuts or choosing between profiles."""
    if prefix:
        return Discovery(issues=("Could not identify a supported game in this prefix.",))
    if not appid:
        return heroic_library.games(home)
    candidates, issues, read = [], [], []
    for root in steam_library.steam_roots(home):
        for path in sorted(root.glob("userdata/*/config/shortcuts.vdf")):
            try:
                shortcuts = binary_keyvalues.parse(path.read_bytes())
            except (OSError, ValueError, RecursionError):
                issues.append(f"Could not read Steam shortcuts in {path.parent.parent}.")
                continue
            for shortcut_id, entry in steam.shortcut_entries(shortcuts):
                if shortcut_id != appid:
                    continue
                result = _shortcut(home, entry)
                candidates.extend(
                    replace(game, profile=str(path.parent.parent), appid=appid) for game in result.candidates
                )
                issues.extend(result.issues)
                read.extend(result.read_instances)
    if len(candidates) > 1:
        issues.append("Several launches match this shortcut. Check the Steam profile and game path.")
    return Discovery(tuple(dict.fromkeys(candidates)), tuple(dict.fromkeys(issues)), tuple(dict.fromkeys(read)))


def unreal_binaries_dir(root: Path) -> Path | None:
    """For an Unreal Engine install, the directory of `<Project>/Binaries/Win64/<Game>.exe`."""
    for candidate in sorted(root.glob("*/*/*/*")):
        path = str(candidate)
        if fnmatch.fnmatch(path, launch_target.UNREAL_BINARY_PATTERN) and "/Engine/" not in path:
            return candidate.parent
    return None


def lutris_game_dir(game_id: str, home: Path) -> Path | None:
    """The directory of a Lutris game's executable, from `lutris --list-games` and its YAML config."""
    if shutil.which("lutris") is None:
        log.info("Lutris launch command, but lutris is not installed")
        return None
    try:
        listing = subprocess.run(["lutris", "--list-games", "--json"], capture_output=True, text=True, check=False)
        games = json.loads(listing.stdout or "[]")
    except (OSError, ValueError) as exc:
        log.error(f"Could not list Lutris games: {exc}")
        return None
    slug = next((game.get("slug") for game in games if str(game.get("id")) == game_id), None)
    if not slug:
        log.info(f"Could not find slug for Lutris ID {game_id}")
        return None
    configs = sorted(
        path
        for path in (home / ".config" / "lutris" / "games").glob("*.yml")
        if path.name.lower().startswith(f"{slug.lower()}-")
    )
    if not configs:
        log.info(f"No config file found for slug '{slug}'")
        return None
    exe = launch_target.lutris_exe(configs[0].read_text(encoding="utf-8", errors="replace"))
    if not exe:
        log.info(f"Executable path not found in {configs[0]}")
        return None
    return Path(launch_target.dirname(exe))
