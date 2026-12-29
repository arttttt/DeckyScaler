"""How a Heroic launch identifies a Legendary game and its selected Windows executable."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import parse_qs, unquote, urlsplit

FLATPAK = "com.heroicgameslauncher.hgl"


@dataclass(frozen=True)
class Launch:
    flatpak: bool
    game_id: str
    alternate: str = ""


def valid_id(value: str) -> bool:
    """A Legendary app name also becomes a single GamesConfig filename."""
    return bool(re.fullmatch(r"[\w.-]+", value)) and value not in (".", "..")


def native_client(name: str) -> bool:
    return name == "heroic" or (name.startswith("heroic") and name.endswith(".appimage"))


def launch(command: list[str]) -> Launch | None:
    if not command:
        return None
    exe = PurePosixPath(command[0]).name.lower()
    flatpak = exe == "flatpak"
    if flatpak:
        if command[1:3] != ["run", FLATPAK]:
            return None
    elif not native_client(exe):
        return None
    args = [arg for arg in command[3 if flatpak else 1:] if arg not in ("--no-gui", "--no-sandbox")]
    if len(args) != 1:
        return None
    try:
        url = urlsplit(args[0])
        query = parse_qs(url.query, keep_blank_values=True, errors="strict")
    except ValueError:
        return None
    if url.scheme != "heroic" or url.netloc != "launch" or url.fragment:
        return None
    if url.path.strip("/"):
        # Older addresses with only an app name don't distinguish stores.
        parts = url.path.strip("/").split("/")
        if len(parts) != 2 or parts[0] != "legendary" or query:
            return None
        return Launch(flatpak, parts[1]) if valid_id(parts[1]) else None
    names = query.get("appName", [])
    alternate = query.get("altExe", [""])
    if query.get("runner") != ["legendary"] or len(names) != 1 or not valid_id(names[0]) or len(alternate) != 1:
        return None
    return Launch(flatpak, names[0], unquote(alternate[0]))


def windows_game(game_id: str, game: dict) -> bool:
    return (
        valid_id(game_id)
        and game.get("app_name", game_id) == game_id
        and game.get("platform", "Windows") in ("Windows", "Win32")
        and not game.get("is_dlc")
        and not game.get("needs_verification")
    )


def executable(game: dict, settings: dict, alternate: str) -> str:
    """A bad override must never silently select the default executable instead."""
    override = alternate or settings.get("targetExe", "")
    if not isinstance(override, str):
        return ""
    # Legendary strips leading separators only from the manifest's executable.
    main = game.get("executable", "")
    return override or (main.replace("\\", "/").lstrip("/") if isinstance(main, str) else "")
