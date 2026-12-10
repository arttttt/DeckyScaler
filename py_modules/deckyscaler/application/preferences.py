"""The plugin's own preferences on the device: reading them, and turning the button on Steam's game pages on or
off."""

from __future__ import annotations

from pathlib import Path

from deckyscaler.domain import preferences
from deckyscaler.infrastructure.files import read_json, replace_json


class PluginPreferences:
    def __init__(self, settings_path: Path):
        self.settings_path = settings_path
        """Where the preferences are kept; Decky keeps the plugin's settings across reinstalls."""

    def current(self) -> dict:
        return {"game_page_button": preferences.game_page_button(read_json(self.settings_path))}

    def set_game_page_button(self, on: bool) -> dict:
        """Show or hide the DeckyScaler button on Steam's game pages."""
        stored = read_json(self.settings_path)
        stored[preferences.GAME_PAGE_BUTTON] = bool(on)
        try:
            replace_json(self.settings_path, stored)
        except OSError as exc:
            return {"status": "error", "message": f"Couldn't save the game page button: {exc}"}
        return {"status": "success", "game_page_button": preferences.game_page_button(stored)}
