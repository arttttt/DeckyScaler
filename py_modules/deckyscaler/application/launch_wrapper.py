"""What the ~/deckyscaler launch wrappers do before starting a game: find its directory, then patch or unpatch it."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from pathlib import Path

from deckyscaler.application.patcher import Patcher
from deckyscaler.domain import ini, launch_target, marker, patch_record
from deckyscaler.domain.patch_plan import INI_FILENAME
from deckyscaler.infrastructure import game_directory, game_locator
from deckyscaler.infrastructure.launcher_files import store_directory
from deckyscaler.infrastructure.patch_index import read_marker

log = logging.getLogger(__name__)


class WrapperError(Exception):
    """The wrapper cannot proceed; the message is shown to the user."""


class LaunchWrapper:
    def __init__(self, home: Path, environ: Mapping[str, str]):
        self.home = home
        self.environ = environ
        self.patcher = Patcher(home, launching=True)

    def locate(self, command: list[str]) -> Path:
        """The directory to patch for a launch command, checked to exist and be writable."""
        if launch_target.launcher_command(command):
            directory = game_locator.lutris_game_dir(command, self.home)
        else:
            found = launch_target.game_dir_from_command(command) or self.environ.get("STEAM_COMPAT_INSTALL_PATH")
            directory = Path(found) if found else None
            if directory and (directory / "Engine").is_dir():
                directory = game_locator.unreal_binaries_dir(directory) or directory
        if directory is None or not directory.is_dir():
            raise WrapperError("Could not resolve game directory!")
        try:
            if store_directory(directory.resolve(strict=True)):
                raise WrapperError("Choose the game folder instead of the Epic Games Launcher folder.")
        except (OSError, RuntimeError) as exc:
            raise WrapperError("Could not check the game folder.") from exc
        if not os.access(directory, os.W_OK):
            raise WrapperError("No write permission to the game folder!")
        log.info(f"Target directory: {directory}")
        return directory

    def patch(
        self, command: list[str], dll_name: str, version_id: str = "", reset_ini: bool = False
    ) -> Path:
        with self.patcher.mutation():
            return self._patch(command, dll_name, version_id, reset_ini)

    def _patch(self, command: list[str], dll_name: str, version_id: str, reset_ini: bool) -> Path:
        directory = self.locate(command)
        appid = self.environ.get("SteamAppId") or None
        # Run on every launch: a game already patched this way starts at once, untouched.
        result = self.patcher.patch_directory(
            directory,
            dll_name,
            version_id=version_id or None,
            reset_ini=reset_ini,
            unless_current=True,
            # Steam names the game it starts: its page then shows it, and its own settings go in on top of the global ones.
            through=marker.WRAPPER,
            settings_appid=appid,
            keep_libraries=True,
        )
        if result["status"] != "success":
            raise WrapperError(result["message"])
        # OptiScaler settings given as environment variables override the game's ini on every launch.
        details = read_marker(directory) or {}
        recorded = patch_record.parse(details)
        if recorded and patch_record.editable_ini(recorded, details.get("complete", True), game_directory.current_state(directory, recorded)):
            environ = dict(self.environ)
            game_directory.edit_ini(
                directory / INI_FILENAME,
                lambda text: ini.set_values(text, ini.env_overrides(text, environ)),
                "settings from environment variables",
            )
        return directory

    def unpatch(self, command: list[str]) -> Path:
        with self.patcher.mutation():
            directory = self.locate(command)
            result = self.patcher.unpatch_directory(directory, appid=self.environ.get("SteamAppId"))
        if result["status"] != "success":
            raise WrapperError(result["message"])
        return directory
