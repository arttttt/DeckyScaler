"""The user's OptiScaler settings: what each page shows, and changing them, global or a game's own."""

from __future__ import annotations

import logging
from pathlib import Path

from deckyscaler.application.patcher import NO_VERSION, Patcher, mutating
from deckyscaler.domain import ini_schema, library, library_choice, marker, patch_record, settings_layers
from deckyscaler.domain import patch_plan as plan
from deckyscaler.domain.settings_layers import Key
from deckyscaler.infrastructure import files
from deckyscaler.infrastructure import steam as steam_library

log = logging.getLogger(__name__)

GLOBAL_SCOPE = "global"
GAME_RUNNING = "Close the game first: OptiScaler reads its settings when the game starts, and saving in its menu would overwrite them."


def _error(message: str) -> dict:
    return {"status": "error", "message": message}


def _set_by(section: str, key: str, owned: settings_layers.Owned) -> str:
    return f"{section}.{key} is set by {owned.library}. Pick another library to change it."


class Settings:
    def __init__(self, home: Path):
        self.patcher = Patcher(home)
        self.plugin_home = self.patcher.plugin_home
        self.home = home
        self.library = self.patcher.library
        self.store = self.patcher.settings

    # ── schemas ──────────────────────────────────────────────────────────────

    def _schema(self, version_id: str | None) -> tuple[library.Installed, tuple[ini_schema.Section, ...]] | None:
        """The settings of a version: the one named while it is downloaded, else the newest."""
        installed = self.library.installed()
        entry = library.version_to_patch_with(installed, version_id)
        if entry is None:
            return None
        source = self.library.version_dir(entry.id) / library.FILES_DIRNAME / plan.INI_FILENAME
        return entry, ini_schema.parse(files.read_text(source))

    def _global_libraries(self, entry: library.Installed) -> settings_layers.LibraryLayer:
        """What the libraries chosen for every game set in a game patched with this version."""
        chosen = library_choice.resolved(self.patcher.library_choices.read(), None)
        return self.patcher.chosen_layer(chosen, library.FAMILIES[entry.family])

    def _game(self, appid: str) -> tuple[Path | None, dict]:
        """A Steam game's patched directory (None when it isn't patched) and its marker."""
        game = steam_library.find_game(self.home, appid)
        return self._patched(game)

    def _patched(self, game: steam_library.InstalledGame | None) -> tuple[Path | None, dict]:
        marker_path = self.patcher.find_marker(game.install_path) if game else None
        return (marker_path.parent, files.read_json(marker_path)) if marker_path else (None, {})

    # ── what the pages show ──────────────────────────────────────────────────

    def global_settings(self) -> dict:
        """Global settings against the newest downloaded version's settings."""
        schema = self._schema(None)
        if schema is None:
            return _error(NO_VERSION)
        entry, sections = schema
        global_layer = self.store.global_layer()
        return {
            "status": "success",
            "version": entry.id,
            "sections": settings_layers.view_json(sections, global_layer, None, self._global_libraries(entry)),
            "unsupported": [f"{s}.{k}" for s, k in settings_layers.unsupported(sections, global_layer)],
        }

    def game_settings(self, appid: str) -> dict:
        """A game's settings against its version's (the newest when it isn't patched), each with its source."""
        game = steam_library.find_game(self.home, appid)
        directory, details = self._patched(game)
        schema = self._schema(details.get("optiscaler_version"))
        if schema is None:
            return _error(NO_VERSION)
        entry, sections = schema
        game_layer = self.store.game_layer(appid)
        return {
            "status": "success",
            "version": entry.id,
            "name": game.name if game else appid,
            "patched": directory is not None,
            "running": directory is not None and self.patcher.is_running(directory),
            "sections": settings_layers.view_json(sections, self.store.global_layer(), game_layer, marker.library_layer(details)),
            "unsupported": [f"{s}.{k}" for s, k in settings_layers.unsupported(sections, game_layer)],
        }

    # ── changing them ────────────────────────────────────────────────────────

    @mutating
    def set_setting(self, scope: str, section: str, key: str, value: str | None) -> dict:
        """Set a global or a game's value (None clears it), then write the settings into the games they
        reach: every patched game for a global one, the game for its own. A running game is refused, or
        for a global change skipped and named."""
        target: Key = (section, key)
        if scope == GLOBAL_SCOPE:
            schema = self._schema(None)
            if schema is None:
                return _error(NO_VERSION)
            owned = self._global_libraries(schema[0]).get(target)
            if owned is not None:
                return _error(_set_by(section, key, owned))
            if value is not None and not self._accepted(schema[1], target, value):
                return _error(f"{section}.{key} doesn't take {value!r}.")
            patched = self.patcher.patched_markers()
            self.store.save_global(settings_layers.with_value(self.store.global_layer(), target, value))
            skipped = self._apply_everywhere(patched)
            return {"status": "success", "skipped": skipped, "away": self.patcher.away()}
        directory, details = self._game(scope)
        if directory is not None and self.patcher.is_running(directory):
            return _error(GAME_RUNNING)
        schema = self._schema(details.get("optiscaler_version"))
        if schema is None:
            return _error(NO_VERSION)
        owned = marker.library_layer(details).get(target)
        if owned is not None:
            return _error(_set_by(section, key, owned))
        if value is not None and not self._accepted(schema[1], target, value):
            return _error(f"{section}.{key} doesn't take {value!r}.")
        layer = settings_layers.with_value(self.store.game_layer(scope), target, value)
        self._save_and_apply(directory, details, scope, layer)
        return {"status": "success", "skipped": []}

    @mutating
    def reset_game_settings(self, appid: str) -> dict:
        """Drop a game's own settings: it follows the global ones again."""
        directory, details = self._game(appid)
        if directory is not None and self.patcher.is_running(directory):
            return _error(GAME_RUNNING)
        self._save_and_apply(directory, details, appid, {})
        return {"status": "success"}

    def _save_and_apply(self, directory: Path | None, details: dict, appid: str, layer: dict) -> None:
        if directory is not None:
            self.patcher.check_installed(directory, details, appid)
        self.store.save_game(appid, layer)
        if directory is not None:
            self._apply(directory, details, appid)

    @mutating
    def game_closed(self, appid: str) -> dict:
        """Write a game's settings once it has closed: a change made while it ran (a global one skipped it)
        reaches it, and its own and global values win over what OptiScaler's menu saved for them. A game
        whose patch doesn't run through the wrapper gets them nowhere else before its next start."""
        directory, details = self._game(appid)
        if directory is None or self.patcher.is_running(directory):
            return {"status": "success", "applied": False}
        self.patcher.check_installed(directory, details, appid)
        self._apply(directory, details, appid)
        return {"status": "success", "applied": True}

    def _accepted(self, sections: tuple[ini_schema.Section, ...], target: Key, value: str) -> bool:
        setting = next((s for section in sections for s in section.settings if (s.section, s.key) == target), None)
        return setting is not None and settings_layers.accepts(setting, value)

    def _apply(self, directory: Path, details: dict, appid: str | None) -> None:
        """The settings into one patched directory's ini, if the patch placed it."""
        version_id = details.get("optiscaler_version")
        if not version_id or not patch_record.placed_by(patch_record.parse(details), plan.INI_FILENAME):
            return
        source = self.library.version_dir(version_id) / library.FILES_DIRNAME
        self.patcher.apply_settings(directory, source, appid)

    def _apply_everywhere(self, patched: list[tuple[Path, str, dict]]) -> list[str]:
        """The settings into every patched game; the names of the running ones, which are left alone."""
        skipped = []
        for path, name, details in patched:
            try:
                if self.patcher.is_running(path, details.get("launcher")):
                    skipped.append(name)
                    continue
                appid = str(details.get("appid") or "") or None
                self.patcher.check_installed(path, details, appid)
                self._apply(path, details, appid)
            except (OSError, plan.PlanError) as exc:
                skipped.append(f"{name} ({exc})")
        return skipped
