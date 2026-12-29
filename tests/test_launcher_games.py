"""Launcher changes against real files and a disposable Heroic library."""

import json

import pytest

from conftest import write
from deckyscaler.application.launcher_games import check_launcher
from deckyscaler.domain import launcher_routes as routes
from deckyscaler.infrastructure import files, game_locator


def heroic(home, directory, game_id="A"):
    path = home / ".config/heroic/legendaryConfig/legendary/installed.json"
    game = {"install_path": str(directory), "executable": "Game.exe", "title": "Game"}
    return write(path, json.dumps({game_id: game}).encode())


def test_bulk_changes_check_the_actual_exe_and_game_even_after_the_shortcut_disappears(home, game_dir):
    source = heroic(home, game_dir)
    game, = game_locator.discovery(home).candidates
    exe = game_dir / "Game.exe"
    details = {"launcher": routes.launcher((routes.Route(game, files.sha256(exe)),))}
    source.unlink()
    check_launcher(home, game_dir, details)
    heroic(home, game_dir, "B")
    with pytest.raises(OSError, match="Another game"):
        check_launcher(home, game_dir, details)
    heroic(home, game_dir)
    exe.write_bytes(b"replacement")
    with pytest.raises(OSError, match="changed"):
        check_launcher(home, game_dir, details)
    exe.unlink()
    with pytest.raises(OSError, match="location"):
        check_launcher(home, game_dir, details)
