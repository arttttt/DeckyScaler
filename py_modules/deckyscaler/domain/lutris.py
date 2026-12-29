"""Selecting a Wine game and a named launch from a Lutris shortcut."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import unquote

FLATPAK = "net.lutris.Lutris"


@dataclass(frozen=True)
class Launch:
    flatpak: bool
    game_id: str
    variant: str


def launch(command: list[str]) -> Launch | None:
    if not command:
        return None
    exe, *args = command
    client = PurePosixPath(exe).name
    if client == "flatpak":
        if args[:2] == ["LC_ALL=C.UTF-8", "%command%"]:
            args = args[2:]
        if args[:2] != ["run", FLATPAK]:
            return None
        args = args[2:]
    elif client != "lutris":
        return None
    match = re.fullmatch(r"lutris:rungameid/([1-9][0-9]*)(?:/([^/?#]+))?", args[0]) if len(args) == 1 else None
    if not match:
        return None
    return Launch(client == "flatpak", match[1], unquote(match[2] or ""))


def variants(game: dict, configs: list[dict], selected: str | None) -> dict[str, dict]:
    """Without a shortcut, offer each distinct launch. A named shortcut must match exactly once."""
    launches = {"": game}
    for config in configs:
        name = config.get("name")
        if not name or name in launches:
            raise ValueError("Ambiguous Lutris launch")
        launches[name] = config
    if selected is not None:
        if selected not in launches:
            raise ValueError("Unknown Lutris launch")
        return {selected: launches[selected]}
    return launches
