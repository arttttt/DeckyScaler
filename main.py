"""Decky entry point: exposes the plugin's backend methods to the frontend.

Each method resolves Decky's paths and delegates to a service in
py_modules/deckyscaler; no decisions are made here.
"""

import asyncio
from pathlib import Path

import decky

from deckyscaler.application.launcher_games import LauncherGames
from deckyscaler.application.plugin_updates import PluginUpdates, Report
from deckyscaler.application.preferences import PluginPreferences
from deckyscaler.application.library import Library
from deckyscaler.application.patcher import Patcher
from deckyscaler.application.proton_builds import ProtonBuilds, builds_json
from deckyscaler.application.settings import Settings
from deckyscaler.application.user_libraries import UserLibraries
from deckyscaler.domain import bundle, launch_options, user_libraries
from deckyscaler.infrastructure import archive, core_install, github_releases


def _decky_events(event: str):
    """A report function for work running in a thread: each call becomes a Decky event to the frontend."""
    loop = asyncio.get_running_loop()

    def report(*args) -> None:
        asyncio.run_coroutine_threadsafe(decky.emit(event, *args), loop)

    return report


def _ignore(*_args) -> None:
    pass


class Plugin:
    async def _main(self):
        decky.logger.info("DeckyScaler loaded")
        # The launch wrappers run the copy in ~/deckyscaler: an updated plugin brings its own before any game starts.
        try:
            await asyncio.to_thread(self._refresh_core)
        except OSError as exc:
            decky.logger.error(f"Updating the core and launch scripts in ~/deckyscaler failed: {exc}")
        # Nothing of the plugin installs by itself as it loads: what a download its last stop cut short staged is a
        # leftover. Each store is cleared on its own, so one that fails leaves the others cleared.
        stores = (("OptiScaler versions", self._library), ("libraries", self._user_libraries), ("Proton builds", self._proton))
        for what, owner in stores:
            try:
                await asyncio.to_thread(owner().clear_interrupted)
            except OSError as exc:
                decky.logger.error(f"Clearing what an interrupted download of {what} left failed: {exc}")
        # After the clear: a version it brings back from a replace cut short gets its list too.
        try:
            await asyncio.to_thread(self._library().keep_file_lists)
        except OSError as exc:
            decky.logger.error(f"Keeping the OptiScaler versions' file lists failed: {exc}")

    async def _unload(self):
        decky.logger.info("DeckyScaler unloaded.")

    def _home_path(self) -> Path:
        return Path(str(decky.HOME))

    def _patcher(self) -> Patcher:
        return Patcher(self._home_path())

    def _refresh_core(self) -> None:
        core_install.refresh_core(self._home_path() / bundle.HOME_DIRNAME, Path(decky.DECKY_PLUGIN_DIR) / "assets")

    def _updates(self, report: Report = _ignore) -> PluginUpdates:
        return PluginUpdates(
            Path(decky.DECKY_PLUGIN_DIR),
            Path(decky.DECKY_PLUGIN_SETTINGS_DIR) / "updates.json",
            github_releases.list_releases,
            github_releases.latest_release,
            github_releases.download,
            Path(decky.DECKY_PLUGIN_RUNTIME_DIR) / "dev-builds",
            report,
        )

    # ── Game patching ─────────────────────────────────────────────────────────

    # Each of these reads game directories or the library, which takes a while on handheld storage:
    # they run in a worker thread so Decky's event loop, and every other RPC, keeps going.

    async def list_installed_games(self) -> dict:
        return await asyncio.to_thread(self._patcher().list_games)

    async def list_launcher_games(self, prefix: str = "", appid: str = "") -> dict:
        return await asyncio.to_thread(LauncherGames(self._patcher()).list_games, prefix, appid)

    async def preview_launcher_action(self, request: dict) -> dict:
        return await asyncio.to_thread(LauncherGames(self._patcher()).preview, request)

    async def confirm_launcher_action(self, request: dict, token: str) -> dict:
        return await asyncio.to_thread(LauncherGames(self._patcher()).confirm, request, token)

    async def manual_patch_directory(
        self,
        directory: str,
        dll_name: str = bundle.DEFAULT_PROXY_DLL,
        version_id: str = "",
    ) -> dict:
        return await asyncio.to_thread(self._patcher().patch_user_directory, directory, dll_name, version_id or None)

    async def preview_unpatch_directory(self, directory: str) -> dict:
        return await asyncio.to_thread(self._patcher().preview_unpatch_directory, directory)

    async def manual_unpatch_directory(
        self, directory: str, confirmed_reset: bool = False, confirmation: str | None = None,
    ) -> dict:
        return await asyncio.to_thread(self._patcher().unpatch_user_directory, directory, confirmed_reset, confirmation)

    # ── OptiScaler settings ───────────────────────────────────────────────────

    async def global_settings(self) -> dict:
        return await asyncio.to_thread(Settings(self._home_path()).global_settings)

    async def game_settings(self, appid: str) -> dict:
        return await asyncio.to_thread(Settings(self._home_path()).game_settings, appid)

    async def set_setting(self, scope: str, section: str, key: str, value: str | None) -> dict:
        """`scope` is "global" or a game's appid; a None value clears the setting."""
        return await asyncio.to_thread(Settings(self._home_path()).set_setting, scope, section, key, value)

    async def reset_game_settings(self, appid: str) -> dict:
        return await asyncio.to_thread(Settings(self._home_path()).reset_game_settings, appid)

    async def game_closed(self, appid: str) -> dict:
        return await asyncio.to_thread(Settings(self._home_path()).game_closed, appid)

    async def launch_setup(self) -> dict:
        return launch_options.setup_json()

    async def get_game_status(self, appid: str) -> dict:
        return await asyncio.to_thread(self._patcher().game_status, appid)

    async def patch_game(
        self,
        appid: str,
        dll_name: str = bundle.DEFAULT_PROXY_DLL,
        current_launch_options: str | None = "",
        version_id: str = "",
    ) -> dict:
        # None: Steam didn't say what the game's launch options are.
        return await asyncio.to_thread(
            self._patcher().patch_game, appid, dll_name, current_launch_options, version_id or None
        )

    async def preview_unpatch_game(self, appid: str, current_launch_options: str | None = None) -> dict:
        return await asyncio.to_thread(self._patcher().preview_unpatch_game, appid, current_launch_options)

    async def unpatch_game(
        self, appid: str, current_launch_options: str | None = None, confirmed_reset: bool = False,
        confirmation: str | None = None,
    ) -> dict:
        return await asyncio.to_thread(self._patcher().unpatch_game, appid, current_launch_options, confirmed_reset, confirmation)

    # ── OptiScaler library ────────────────────────────────────────────────────

    def _library(self, report=_ignore) -> Library:
        patcher = self._patcher()
        return Library(
            self._home_path() / bundle.HOME_DIRNAME,
            Path(decky.DECKY_PLUGIN_DIR) / archive.SEVEN_ZIP,
            github_releases.list_releases,
            github_releases.download,
            report,
            self._refresh_core,
            patcher.games_using,
        )

    async def library_installed(self) -> dict:
        # Sizing every version walks its files.
        return await asyncio.to_thread(self._library().installed)

    async def library_removal(self, version_id: str) -> dict:
        return await asyncio.to_thread(self._library().removal, version_id)

    async def library_versions(self, channel: str) -> dict:
        return await asyncio.to_thread(self._library().versions, channel)

    async def library_install(self, channel: str, version_id: str) -> dict:
        # Download progress goes to the frontend as "library_download" events.
        library = self._library(_decky_events("library_download"))
        return await asyncio.to_thread(library.install, channel, version_id)

    async def library_reinstall(self, version_id: str) -> dict:
        # Progress goes to the frontend as "library_download" events, as for an install.
        library = self._library(_decky_events("library_download"))
        return await asyncio.to_thread(library.reinstall, version_id)

    async def library_remove(self, version_id: str) -> dict:
        # Deleting an unpacked version (hundreds of MB) takes a moment on handheld storage.
        return await asyncio.to_thread(self._library().remove, version_id)

    # ── The user's libraries ──────────────────────────────────────────────────

    # Sizing libraries, reading GitHub, unpacking and patching games again take a while: off Decky's event loop.
    # A download's progress goes to the frontend as "user_library_download" events.

    def _user_libraries(self, report=_ignore) -> UserLibraries:
        return UserLibraries(self._home_path(), github_releases.list_releases, github_releases.download, report)

    async def user_library_sources(self) -> list:
        return user_libraries.sources_json()

    async def user_libraries_installed(self) -> dict:
        return await asyncio.to_thread(self._user_libraries().installed)

    async def user_library_game_choice(self, appid: str) -> dict:
        return await asyncio.to_thread(self._user_libraries().game_choice, appid)

    async def user_library_versions(self, source: str) -> dict:
        return await asyncio.to_thread(self._user_libraries().versions, source)

    async def user_library_install(self, source: str, release_id: str) -> dict:
        libraries = self._user_libraries(_decky_events("user_library_download"))
        return await asyncio.to_thread(libraries.install, source, release_id)

    async def user_library_add(self, path: str) -> dict:
        return await asyncio.to_thread(self._user_libraries().add, path)

    async def user_library_removal(self, library_id: str) -> dict:
        return await asyncio.to_thread(self._user_libraries().removal, library_id)

    async def user_library_remove(self, library_id: str) -> dict:
        return await asyncio.to_thread(self._user_libraries().remove, library_id)

    async def user_library_choose(self, scope: str, slot: str, value: str | None) -> dict:
        """`scope` is "global" or a game's appid; `value` a library id, "none", or None (a game follows the global)."""
        return await asyncio.to_thread(self._user_libraries().choose, scope, slot, value)

    async def user_libraries_apply(self) -> dict:
        return await asyncio.to_thread(self._user_libraries().apply)

    # ── Proton builds ─────────────────────────────────────────────────────────

    # Reading GitHub, unpacking a build (a gigabyte and more) and sizing builds take seconds: off Decky's event
    # loop. An install's download progress goes to the frontend as "proton_download" events.

    def _proton(self, report=_ignore) -> ProtonBuilds:
        return ProtonBuilds(
            self._home_path(),
            github_releases.list_releases,
            github_releases.download,
            report,
            Path(decky.DECKY_PLUGIN_SETTINGS_DIR) / "proton.json",
        )

    async def proton_build_options(self) -> list:
        return builds_json()

    async def proton_installed(self, with_sizes: bool = False) -> dict:
        return await asyncio.to_thread(self._proton().installed, with_sizes)

    async def proton_versions(self, build_id: str) -> dict:
        return await asyncio.to_thread(self._proton().versions, build_id)

    async def proton_install(self, build_id: str, tool: str) -> dict:
        return await asyncio.to_thread(self._proton(_decky_events("proton_download")).install, build_id, tool)

    async def proton_removal(self, tool: str) -> dict:
        return await asyncio.to_thread(self._proton().removal, tool)

    async def proton_remove(self, tool: str) -> dict:
        return await asyncio.to_thread(self._proton().remove, tool)

    async def proton_moved(self, target: str, appids: list[str]) -> dict:
        return await asyncio.to_thread(self._proton().moved, target, appids)

    async def proton_keep(self, target: str) -> dict:
        return await asyncio.to_thread(self._proton().keep, target)

    async def proton_games(self, tool: str) -> dict:
        return await asyncio.to_thread(self._proton().games, tool)

    # ── The plugin's own preferences ──────────────────────────────────────────

    def _preferences(self) -> PluginPreferences:
        return PluginPreferences(Path(decky.DECKY_PLUGIN_SETTINGS_DIR) / "preferences.json")

    async def plugin_preferences(self) -> dict:
        return await asyncio.to_thread(self._preferences().current)

    async def set_game_page_button(self, on: bool) -> dict:
        return await asyncio.to_thread(self._preferences().set_game_page_button, on)

    # ── Plugin updates ────────────────────────────────────────────────────────

    # Requests to GitHub and downloads take seconds: off Decky's event loop. A download's progress goes
    # back to the frontend as "plugin_download" events.

    async def plugin_build(self) -> dict:
        return self._updates().build()

    async def set_developer_mode(self, on: bool) -> dict:
        return self._updates().set_developer_mode(on)

    async def latest_stable(self) -> dict:
        return await asyncio.to_thread(self._updates().latest_stable)

    async def stable_install_request(self) -> dict:
        return await asyncio.to_thread(self._updates(_decky_events("plugin_download")).stable_install_request)

    async def list_dev_builds(self) -> dict:
        return await asyncio.to_thread(self._updates().available_builds)

    async def dev_install_request(self, channel: str) -> dict:
        return await asyncio.to_thread(self._updates(_decky_events("plugin_download")).install_request, channel)

    # ── Misc ──────────────────────────────────────────────────────────────────

    async def patched_games(self) -> dict:
        return await asyncio.to_thread(self._patcher().patched_games)

    async def get_path_defaults(self) -> dict:
        return self._patcher().path_defaults()

    async def log_error(self, error: str) -> None:
        decky.logger.error(f"FRONTEND: {error}")
