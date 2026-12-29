"""Removing a shared version must leave visible games' links intact even before recovery."""

import shutil

import pytest

from conftest import NIGHTLY, STABLE, run
from test_epic import epic_game
from test_launcher_games import confirmed, heroic, selection

from deckyscaler.application.launcher_games import LauncherGames
from deckyscaler.application.patcher import Patcher
from deckyscaler.domain import bundle


@pytest.mark.parametrize("copied", [False, True])
def test_removal_sees_a_heroic_copy_or_a_lost_index_without_adopting_either(
    plugin, home, plugin_home, game_dir, copied,
):
    heroic(home, game_dir)
    games = LauncherGames(Patcher(home))
    confirmed(games, selection(games))
    index = plugin_home / "patched.json"
    if copied:
        copy = shutil.copytree(game_dir, game_dir.with_name("Copy"), symlinks=True)
        heroic(home, copy)
        confirmed(games, {"action": "unpatch", "directory": str(game_dir)})
        game_dir = copy
    else:
        index.unlink()
    before = index.read_bytes() if index.exists() else None
    assert run(plugin.library_removal(NIGHTLY))["refused"]
    assert run(plugin.library_remove(NIGHTLY))["status"] == "error"
    (game_dir / bundle.MARKER_FILENAME).unlink()
    assert run(plugin.library_remove(NIGHTLY))["status"] == "error"
    assert run(plugin.library_removal(STABLE))["refused"] is None
    assert (game_dir / "dxgi.dll").is_file()
    assert (index.read_bytes() if index.exists() else None) == before


def test_a_recently_selected_epic_prefix_is_checked_again_without_persisting_its_patch(plugin, home, plugin_home):
    prefix = home / "Other prefix"
    directory = epic_game(prefix, home / "Games").parent
    assert run(plugin.manual_patch_directory(str(directory), "dxgi.dll", NIGHTLY))["status"] == "success"
    index = plugin_home / "patched.json"
    index.unlink()
    assert run(plugin.list_launcher_games(str(prefix)))["games"]
    assert run(plugin.library_remove(NIGHTLY))["status"] == "error"
    assert not index.exists()
    shutil.rmtree(directory)
    assert run(plugin.library_removal(NIGHTLY))["refused"] is None
