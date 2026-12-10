"""The plugin's own preferences: the button on Steam's game pages, shown until turned off (unit), kept in the plugin's
settings across reloads (integration)."""

from __future__ import annotations

import json

import pytest

from conftest import run, write
from deckyscaler.application.preferences import PluginPreferences
from deckyscaler.domain import preferences

# ── unit: the button shows until the user turns it off ───────────────────────


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        ({}, True),
        ({"game_page_button": True}, True),
        ({"game_page_button": False}, False),
        ({"game_page_button": "off"}, True),
        ({"game_page_button": 0}, True),
        ({"developer_mode": True}, True),
    ],
    ids=["nothing-stored", "on", "off", "not-a-flag", "zero", "other-keys"],
)
def test_the_game_page_button_shows_unless_turned_off(stored, shown):
    assert preferences.game_page_button(stored) is shown


# ── integration: the preferences file in the plugin's settings ───────────────


def test_a_new_install_shows_the_button(tmp_path):
    assert PluginPreferences(tmp_path / "preferences.json").current() == {"game_page_button": True}


def test_turning_the_button_off_and_on_is_kept(tmp_path):
    path = tmp_path / "settings" / "preferences.json"

    assert PluginPreferences(path).set_game_page_button(False) == {"status": "success", "game_page_button": False}
    assert PluginPreferences(path).current() == {"game_page_button": False}
    assert PluginPreferences(path).set_game_page_button(True) == {"status": "success", "game_page_button": True}
    assert json.loads(path.read_text()) == {"game_page_button": True}


def test_other_preferences_in_the_file_are_kept(tmp_path):
    path = tmp_path / "preferences.json"
    write(path, b'{"something_else": 1}')

    PluginPreferences(path).set_game_page_button(False)

    assert json.loads(path.read_text()) == {"something_else": 1, "game_page_button": False}


def test_an_unreadable_file_shows_the_button_and_is_replaced_on_a_change(tmp_path):
    path = tmp_path / "preferences.json"
    write(path, b"{not json")

    assert PluginPreferences(path).current() == {"game_page_button": True}
    assert PluginPreferences(path).set_game_page_button(False)["status"] == "success"
    assert json.loads(path.read_text()) == {"game_page_button": False}


def test_a_change_that_cant_be_saved_says_why_and_changes_nothing(tmp_path):
    blocker = tmp_path / "settings"
    write(blocker, b"a file where the settings folder should be")

    answer = PluginPreferences(blocker / "preferences.json").set_game_page_button(False)

    assert answer["status"] == "error"
    assert answer["message"].startswith("Couldn't save the game page button: ")
    assert PluginPreferences(blocker / "preferences.json").current() == {"game_page_button": True}


def test_the_plugin_keeps_the_preference_in_its_settings(plugin, home):
    assert run(plugin.plugin_preferences()) == {"game_page_button": True}

    assert run(plugin.set_game_page_button(False)) == {"status": "success", "game_page_button": False}

    assert run(plugin.plugin_preferences()) == {"game_page_button": False}
    settings = home.parent / "settings" / "preferences.json"
    assert json.loads(settings.read_text()) == {"game_page_button": False}
