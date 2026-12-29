"""Identity and launch rules for the classic Windows Epic Games Launcher."""

from __future__ import annotations

import re
from pathlib import PureWindowsPath
from urllib.parse import parse_qs, unquote, urlsplit

CLIENT = "epicgameslauncher.exe"
PROTOCOL = "com.epicgames.launcher:"


def launch_id(args: list[str]) -> tuple[str, ...]:
    """A store shortcut has no game. A game URL must explicitly launch an app, never install it."""
    urls = [arg.removeprefix("-") for arg in args if PROTOCOL in arg.lower()]
    if not urls:
        return ()
    if len(urls) != 1:
        raise ValueError("Ambiguous Epic launch")
    url = urlsplit(urls[0])
    if (url.scheme + ":" != PROTOCOL or url.netloc != "apps" or url.fragment
            or parse_qs(url.query, keep_blank_values=True).get("action") != ["launch"]):
        raise ValueError("Unsupported Epic action")
    parts = tuple(unquote(url.path.removeprefix("/")).split(":"))
    if len(parts) not in (1, 3) or not all(re.fullmatch(r"[\w.-]+", part) for part in parts):
        raise ValueError("Unknown Epic app ID")
    return parts


def matches(item: dict, selected: tuple[str, ...]) -> bool:
    if not selected:
        return True
    identity = (item.get("CatalogNamespace"), item.get("CatalogItemId"), item.get("AppName"))
    return identity[-len(selected):] == selected


def installed_game(item: dict) -> bool:
    app = item.get("AppName")
    categories = item.get("AppCategories")
    return (
        isinstance(app, str) and bool(app)
        and item.get("MainGameAppName") == app
        and item.get("bIsIncompleteInstall") is False
        and item.get("bNeedsValidation") is False
        and item.get("bIsExecutable", True) is True
        and item.get("bIsApplication", True) is True
        and not item.get("HostInstallationGuid")
        and isinstance(categories, list) and "games" in categories
        and not any(tag in categories for tag in ("dlc", "addons", "tools"))
        and item.get("TechnicalType", "") in ("", "GAME", "Game", "game")
    )


def location(value: str) -> tuple[str, tuple[str, ...]]:
    """A local drive in the selected Wine prefix, never a UNC path or a drive-relative folder."""
    path = PureWindowsPath(value)
    if (not path.is_absolute() or not re.fullmatch("[a-zA-Z]:", path.drive)
            or len(path.parts) < 2 or ".." in path.parts):
        raise ValueError("Invalid Epic install location")
    return path.drive.lower(), path.parts[1:]
