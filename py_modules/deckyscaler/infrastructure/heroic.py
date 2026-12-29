"""Read a Heroic instance's Legendary library and game-specific settings."""

from __future__ import annotations

from pathlib import Path

from deckyscaler.domain import heroic
from deckyscaler.domain.launch_target import Candidate, Discovery
from deckyscaler.infrastructure.launcher_files import read_object, verified_exe


def _settings(root: Path, game_id: str) -> dict:
    path = root / "GamesConfig" / f"{game_id}.json"
    try:
        settings = read_object(path).get(game_id)
    except FileNotFoundError:
        return {}
    if not isinstance(settings, dict):
        raise ValueError("Invalid Heroic game settings")
    return settings


def games(home: Path, launch: heroic.Launch | None = None) -> Discovery:
    candidates, issues, read = [], [], []
    roots = {False: home / ".config" / "heroic", True: home / ".var" / "app" / heroic.FLATPAK / "config" / "heroic"}
    for flatpak, root in roots.items():
        if launch and launch.flatpak != flatpak:
            continue
        try:
            installed = read_object(root / "legendaryConfig" / "legendary" / "installed.json")
        except (OSError, ValueError, RecursionError) as exc:
            if not launch and isinstance(exc, FileNotFoundError) and not root.exists():
                continue
            issues.append(f"Could not read the Heroic library in {root}.")
            continue
        read.append(str(root))
        for game_id, game in installed.items():
            if launch and game_id != launch.game_id:
                continue
            if not isinstance(game, dict) or not heroic.windows_game(game_id, game):
                if launch or not isinstance(game, dict):
                    issues.append("Heroic could not identify an installed Windows game.")
                continue
            try:
                settings = _settings(root, game_id)
                install = game.get("install_path")
                exe = verified_exe(install, heroic.executable(game, settings, launch.alternate if launch else ""))
                if exe is None:
                    issues.append(f"Choose a valid game executable inside the Heroic installation of {game_id}.")
                    continue
                title, prefix = game.get("title"), settings.get("winePrefix")
                candidates.append(Candidate(
                    "heroic", str(root), game_id, title if isinstance(title, str) and title else game_id,
                    str(Path(install).resolve(strict=True)), str(exe), prefix if isinstance(prefix, str) else "",
                ))
            except (OSError, RuntimeError, ValueError):
                issues.append(f"Could not read the installation or settings for {game_id} in Heroic.")
    return Discovery(tuple(candidates), tuple(issues), tuple(read))
