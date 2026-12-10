"""The plugin's own preferences: how it shows itself in Steam, apart from OptiScaler's settings."""

from __future__ import annotations

GAME_PAGE_BUTTON = "game_page_button"


def game_page_button(stored: dict) -> bool:
    """Whether the DeckyScaler button shows on Steam's game pages: it does until the user turns it off, so a missing
    or unreadable value keeps it."""
    return stored.get(GAME_PAGE_BUTTON) is not False
