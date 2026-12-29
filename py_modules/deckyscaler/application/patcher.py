"""Patching and unpatching games: the one owner of the patch lifecycle.

Manual directory patching and Steam AppID patching are two entry points into
the same plan-and-execute path. Results are the plain dicts the frontend reads.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from deckyscaler.domain import (
    bundle,
    exe_target,
    fsr4,
    ini,
    ini_schema,
    launch_options,
    launcher_recovery,
    launcher_routes,
    library,
    library_choice,
    library_placement,
    marker,
    patch_record,
    settings_layers,
    steam,
    stock_reset,
    version_placement,
)
from deckyscaler.domain import patch_plan as plan
from deckyscaler.application.launcher_games import check_launcher
from deckyscaler.application.patch_registry import PatchRegistry
from deckyscaler.infrastructure import dll_version, drives, files, game_directory, gpu, pe_file, processes
from deckyscaler.infrastructure.launcher_files import store_directory
from deckyscaler.infrastructure.library_store import LibraryStore
from deckyscaler.infrastructure.patch_index import has_duplicate, read_marker
from deckyscaler.infrastructure.settings_store import SettingsStore
from deckyscaler.infrastructure.user_library_store import LibraryChoicesStore, UserLibraryStore
from deckyscaler.infrastructure import steam as steam_library

log = logging.getLogger(__name__)

NO_VERSION = "No OptiScaler version is downloaded. Download one under Open DeckyScaler → OptiScaler first."
BUNDLE_IS_NOT_A_GAME = "The target directory is in DeckyScaler's own folder (~/deckyscaler), not a game. Aborting to prevent accidental deletion."
PATCHED_BY_DECKY_FRAMEGEN = (
    "This game was patched by Decky Framegen. Unpatch it first: the plugin shows what that removes."
)
DAMAGED_RECORD = (
    "DeckyScaler's record of this patch is damaged, so it can't be undone by it. Patch the game again to repair it."
)
LAUNCH_OPTIONS_UNKNOWN = (
    "Steam didn't say what this game's launch options are, so Unpatch couldn't put them back. "
    "Nothing was changed; try patching again."
)
RECORD = "record"
"""How a directory is unpatched: by its patch record, exactly as the patch recorded it."""
RESET = "reset"
"""How a directory Decky Framegen patched is unpatched: by what it placed, after the user confirms."""
REPAIR = "repair"
"""A directory whose record is damaged isn't unpatched: patching it again repairs the record first."""


def _marker_of(directory: Path) -> Path:
    """The file a directory's patch is recorded in: the plugin's marker, or the original's name when an early build
    recorded its patch there; where the plugin's marker goes when there is neither."""
    upstream = directory / bundle.UPSTREAM_MARKER_FILENAME
    if not (directory / bundle.MARKER_FILENAME).is_file() and upstream.is_file():
        if patch_record.state_of(upstream.name, files.read_json(upstream)) != patch_record.UPSTREAM:
            return upstream
    return directory / bundle.MARKER_FILENAME


def _patched_by_upstream(directory: Path) -> bool:
    """Whether the original Decky Framegen patched a directory (and this plugin didn't since): its patch has
    no record, so it is reset after the user confirms, never patched over or unpatched by a record."""
    upstream = directory / bundle.UPSTREAM_MARKER_FILENAME
    return upstream.is_file() and _marker_of(directory) != upstream and not (directory / bundle.MARKER_FILENAME).is_file()


def _options_left(current: str | None, after: str | None, by_wrapper: bool) -> str:
    """What an unpatch says of a game's launch options: the launch wrapper taken out of them, or why they were left."""
    if after is not None:
        return " The launch wrapper's command is out of its launch options." if launch_options.without_wrapper(current) is not None else ""
    if current is None:
        unknown = " Steam didn't say what its launch options are, so they were left as they are."
        return unknown + (" If the launch wrapper is still in them, it patches the game again at its next start." if by_wrapper else "")
    if by_wrapper:
        return " Its launch options no longer start it through the launch wrapper."
    return " Its launch options were changed since it was patched, so they were left as they are."


WRAPPER_COMES_BACK = (
    " The launch wrapper still starts this game, so it patches it again at its next start: take ~/deckyscaler/patch out "
    "of how the game is started to keep it unpatched."
)


def _lost_said(lost: list[str]) -> str:
    """What an unpatch says of the game's own files it couldn't put back, their backup gone."""
    if not lost:
        return ""
    return f" No backup of {', '.join(lost)} was left, so the game's own couldn't be put back: restore it with Steam's Verify integrity of game files."


def _error(message: str) -> dict:
    return {"status": "error", "message": message}


def _carried_fsr4(target_dir: Path, family: library.Family | None) -> dict | None:
    """The FSR 4 a patched game's OptiScaler carries, read from its upscaler DLL without running it, as fsr4.carried
    tells it; None too for a patch of a family the plugin doesn't know, which says nowhere to look."""
    if family is None:
        return None
    upscaler = target_dir / family.upscaler
    rtti = pe_file.sections(upscaler, frozenset({fsr4.RTTI_SECTION})).get(fsr4.RTTI_SECTION)
    carried = fsr4.carried(gpu.amd_gpu(), rtti, dll_version.file_version(upscaler))
    return None if carried is None else {"version": carried.version, "models": list(carried.models)}


@dataclass(frozen=True)
class PreparedPatch:
    version_id: str
    version: str
    source: Path
    previous: dict
    details: dict
    record: patch_record.PatchRecord
    undo: tuple[plan.Operation | patch_record.RemoveDirIfEmpty, ...]
    operations: tuple[plan.Operation, ...]
    carried: frozenset[str]
    settings_appid: str | None
    current: bool


def mutating(method):
    """Hold the same lock from target selection through the last write and return failures to the caller."""
    @wraps(method)
    def run(self, *args, **kwargs):
        try:
            with files.mutation(self.plugin_home):
                return method(self, *args, **kwargs)
        except (OSError, plan.PlanError) as exc:
            return _error(str(exc))
    return run


class Patcher:
    def __init__(self, home: Path, *, launching: bool = False):
        self.home = home
        self.launching = launching
        self.plugin_home = home / bundle.HOME_DIRNAME
        self.library = LibraryStore(self.plugin_home / "library")
        self.settings = SettingsStore(self.plugin_home / "settings")
        self.patches = PatchRegistry(self.plugin_home / "patched.json")
        self.user_libraries = UserLibraryStore(self.plugin_home / "libraries")
        self.library_choices = LibraryChoicesStore(self.plugin_home / "settings" / "libraries.json")

    # ── directories ──────────────────────────────────────────────────────────

    def mutation(self):
        return files.mutation(self.plugin_home)

    def resolve_directory(self, directory: str) -> Path:
        """A user-supplied directory, checked to exist and be writable."""
        target = Path(directory).expanduser()
        if not target.exists():
            raise FileNotFoundError(f"Target directory does not exist: {directory}")
        if not target.is_dir():
            raise NotADirectoryError(f"Target path is not a directory: {directory}")
        if not os.access(target, os.W_OK | os.X_OK):
            raise PermissionError(f"Insufficient permissions for {directory}")
        return target

    def _check_directory(self, directory: Path, *, checked_running: bool = False, launcher: dict | None = None) -> None:
        if self._is_bundle(directory):
            raise plan.PlanError(BUNDLE_IS_NOT_A_GAME)
        self.patches.check(directory)
        if store_directory(directory.resolve(strict=True)):
            raise plan.PlanError("Choose the game folder instead of the Epic Games Launcher folder.")
        if not checked_running and self.is_running(directory, launcher):
            raise plan.PlanError("Close the game before changing its patch.")

    def _read_patch(
        self, directory: Path, launcher: dict | None, appid: str | None, *, checked_running: bool = False,
    ) -> tuple[Path, dict]:
        self._check_directory(directory, checked_running=checked_running, launcher=launcher)
        path = _marker_of(directory)
        details = read_marker(directory) or {}
        if _patched_by_upstream(directory):
            raise plan.PlanError(PATCHED_BY_DECKY_FRAMEGEN)
        patch_record.check_owner(details, appid, launcher)
        if "format" in details and patch_record.parse(details) is None:
            raise plan.PlanError("The patch record is invalid or from an unsupported version. Check it before continuing.")
        return path, details

    def prepare_patch(
        self,
        directory: Path,
        dll_name: str,
        *,
        version_id: str | None = None,
        reset_ini: bool = False,
        steam_game: marker.SteamGame | None = None,
        through: str | None = None,
        unless_current: bool = False,
        settings_appid: str | None = None,
        keep_libraries: bool = False,
        launcher: dict | None = None,
    ) -> PreparedPatch:
        """Plan against the directory that would remain after undoing the old patch, without changing it."""
        settings_appid = steam_game.appid if steam_game else settings_appid
        recorded_in, previous_details = self._read_patch(directory, launcher, settings_appid, checked_running=steam_game is not None)
        previous = patch_record.parse(previous_details)
        installed = self.library.installed()
        if version_id:
            entry = next((e for e in installed if e.id == version_id), None)
            if entry is None:
                raise plan.PlanError(f"OptiScaler {version_id} is not in the library.")
        else:
            entry = library.version_to_patch_with(installed, previous_details.get("optiscaler_version"))
            if entry is None:
                raise plan.PlanError(NO_VERSION)
        if self.library.changed_files(entry):
            raise plan.PlanError(f"OptiScaler {entry.id} has changed. Download it again before patching.")
        family = library.FAMILIES[entry.family]
        source = self.library.version_dir(entry.id) / library.FILES_DIRNAME
        had = library_choice.recorded_picks(previous_details.get("libraries")) if recorded_in.exists() else None
        to_place = self._libraries_to_place(settings_appid, had if keep_libraries else None, family)
        placement = self.placement(to_place, family)
        version_files = files.files_under(source)
        looked_into = (
            *version_placement.placed_dirs(version_files),
            *sorted(game_directory.directories_under(directory, version_placement.family_dirs())),
        )
        here = game_directory.contents(directory, looked_into)
        carried = frozenset()
        repairing = False
        current = False
        if previous is not None:
            now = game_directory.current_state(directory, previous)
            if previous_details.get("family") == entry.family and not reset_ini and patch_record.editable_ini(
                previous, previous_details.get("complete", True), now,
            ):
                carried = frozenset({plan.INI_FILENAME})
            undo = patch_record.plan_unpatch(
                previous, now, carried, marker=None, incomplete=previous_details.get("complete") is False,
            )
            current = (
                unless_current and not reset_ini
                and marker.describes(previous_details, entry.id, dll_name, library_choice.placed(to_place))
                and patch_record.intact(previous, now)
                and version_placement.placed_every_file(previous, version_files)
            )
        else:
            lost = patch_record.made_by_the_plugin(here, str(self.plugin_home.absolute()))
            repairing = recorded_in.exists() or bool(lost)
            if repairing and (through == marker.WRAPPER or launcher is not None or previous_details):
                raise plan.PlanError(DAMAGED_RECORD)
            undo = patch_record.left_behind(lost)
        if has_duplicate(directory, previous_details):
            undo = (plan.DeleteFile(bundle.UPSTREAM_MARKER_FILENAME), *undo)
        remaining = patch_record.after_undo(frozenset(here), undo)
        entries = frozenset(remaining)
        request = version_placement.Request(
            dll_name, reset_ini or repairing, placement.copies, game_directory.same_as_backup(directory, entries),
        )
        operations = version_placement.plan_patch(entries, version_files, family, request)
        hashes = game_directory.bundle_hashes(source, operations)
        record = patch_record.record(
            operations, entries, hashes, carried, placement.settings_files, placement.owned_dirs,
            frozenset(path for path, target in here.items() if target is not None),
        )
        originals = {}
        for backup in record.backups:
            name = remaining.get(backup.original, remaining.get(backup.backup))
            value = game_directory.identity(directory, name) if name else None
            if value is None:
                raise plan.PlanError(f"Cannot verify {backup.original} and {backup.backup}.")
            originals[backup.backup] = value
        editable = {}
        for operation in operations:
            if isinstance(operation, (plan.Copy, plan.Link)):
                target = game_directory.checked_path(directory, operation.destination)
                if target.is_dir() and not target.is_symlink():
                    raise plan.PlanError(f"Expected a file at {target}.")
                if operation.destination in placement.settings_files or operation.destination == plan.INI_FILENAME:
                    editable[operation.destination] = hashes[operation.source]
        record = patch_record.protected_record(record, originals, editable, previous, carried)
        if through == marker.WRAPPER and steam_game is None and not current:
            steam_game = self.wrapper_game(directory, settings_appid)
        details = marker.build(
            dll_name=dll_name, target_dir=directory, backed_up_files=[backup.original for backup in record.backups],
            optiscaler_version=entry.id, family=entry.family, patched_at=datetime.now(timezone.utc).isoformat(),
            steam_game=steam_game, libraries=placement.recorded, library_layer=placement.layer, through=through,
            launcher=launcher,
        )
        return PreparedPatch(
            entry.id, entry.version, source, previous_details, details, record, undo, operations, carried, settings_appid, current,
        )

    @mutating
    def patch_directory(
        self, directory: Path, dll_name: str, *, version_id: str | None = None, reset_ini: bool = False,
        steam_game: marker.SteamGame | None = None, through: str | None = None, unless_current: bool = False,
        settings_appid: str | None = None, keep_libraries: bool = False, launcher: dict | None = None,
    ) -> dict:
        try:
            prepared = self.prepare_patch(
                directory, dll_name, version_id=version_id, reset_ini=reset_ini, steam_game=steam_game, through=through,
                unless_current=unless_current, settings_appid=settings_appid, keep_libraries=keep_libraries, launcher=launcher,
            )
            return self.apply_patch(directory, prepared)
        except plan.PlanError as exc:
            return _error(str(exc))
        except PermissionError as exc:
            return _error(f"Permission error while patching: {exc}")
        except Exception as exc:
            log.error(f"Patch failed: {exc}")
            return _error(f"Patch failed: {exc}")

    def apply_patch(self, directory: Path, prepared: PreparedPatch) -> dict:
        previous, details = prepared.previous, prepared.details
        path = _marker_of(directory)
        result = {
            "status": "success", "message": f"OptiScaler {prepared.version} is in {directory}.",
            "optiscaler_version": prepared.version_id,
        }
        if prepared.current:
            if details.get("through") and previous.get("through") != details["through"]:
                files.replace_json(path, {**previous, "through": details["through"]})
            if patch_record.placed_by(patch_record.parse(previous), plan.INI_FILENAME):
                self.apply_settings(directory, prepared.source, prepared.settings_appid)
            return result
        self.patches.begin(directory, previous, prepared.version_id, details["patched_at"])
        if prepared.undo:
            if patch_record.parse(previous):
                files.replace_json(path, {**previous, "complete": False})
            game_directory.execute(prepared.undo, directory, prepared.source)
        marker_path = directory / bundle.MARKER_FILENAME
        record = prepared.record
        pending = {**details, **patch_record.to_json(record, complete=False)}
        files.replace_json(marker_path, pending)
        if path != marker_path:
            path.unlink()
        self.patches.remember(directory, pending)
        game_directory.execute(prepared.operations, directory, prepared.source)
        finished = {**details, **patch_record.to_json(record, complete=True)}
        files.replace_json(marker_path, finished)
        self.patches.remember(directory, finished)
        if patch_record.placed_by(record, plan.INI_FILENAME):
            before = marker.library_layer(previous) if prepared.carried else {}
            released = library_placement.released(before, marker.library_layer(details))
            self.apply_settings(directory, prepared.source, prepared.settings_appid, released)
        return result

    def check_installed(self, directory: Path, details: dict, appid: str | None) -> None:
        """Validate a saved patch for a settings or library change without changing its owner or location."""
        _, current = self._read_patch(directory, details.get("launcher"), appid)
        if details != current or patch_record.state(current) != patch_record.OK:
            raise plan.PlanError("Check the patch record before changing this game.")
        check_launcher(self.home, directory, current)
        if appid:
            game = steam_library.find_game(self.home, appid)
            if game is None or not directory.resolve().is_relative_to(game.install_path.resolve()):
                raise plan.PlanError("The Steam game has moved. Check the game folder.")
            if self._is_running(game):
                raise plan.PlanError("Close the game before changing its patch.")
        recorded = patch_record.parse(current)
        now = game_directory.current_state(directory, recorded)
        patch_record.plan_unpatch(recorded, now)
        changed = patch_record.changed(recorded, game_directory.placed_kinds(directory, recorded))
        if changed or not patch_record.intact(recorded, now) or patch_record.unrestorable(recorded, now):
            raise plan.PlanError("Patch files or backups have changed. Check the game folder.")
        entry = next((e for e in self.library.installed() if e.id == current.get("optiscaler_version")), None)
        if entry is None or self.library.incomplete(entry):
            raise plan.PlanError("Check the installed OptiScaler version and download it again.")

    def reapply(self, directory: Path, details: dict) -> dict:
        """Apply library choices at the recorded location. Steam's launch options stay untouched."""
        appid = str(details.get("appid") or "") or None
        self.check_installed(directory, details, appid)
        steam_game = marker.SteamGame(
            appid, details.get("game_name", ""), details.get("original_launch_options", ""), details.get("launch_options", ""),
        ) if appid else None
        return self.patch_directory(
            directory, details["dll_name"], version_id=details["optiscaler_version"], steam_game=steam_game,
            through=details.get("through"), launcher=details.get("launcher"),
        )

    def apply_settings(
        self, directory: Path, source: Path, appid: str | None, released: frozenset[settings_layers.Key] = frozenset()
    ) -> None:
        """Write the user's settings into a game's OptiScaler.ini: the global ones with the game's own over
        them, as far as the version's own OptiScaler.ini (`source`) offers each key and value, and over both
        what the game's libraries set, as its marker records. Only an ini the patch placed gets them: one the
        game had before is someone else's, and unpatching must leave it as it was."""
        try:
            schema = ini_schema.parse(files.read_text(source / plan.INI_FILENAME))
        except OSError as exc:
            log.warning(f"Reading the version's OptiScaler.ini failed, settings left as they are: {exc}")
            return
        game = self.settings.game_layer(appid) if appid else {}
        path = _marker_of(directory)
        details = read_marker(directory) or {}
        record = patch_record.parse(details)
        original = game_directory.identity(directory, plan.INI_FILENAME)
        backup = plan.INI_FILENAME + plan.BACKUP_SUFFIX
        current = {plan.INI_FILENAME: original, backup: game_directory.identity(directory, backup)}
        if not patch_record.editable_ini(record, details.get("complete", True), current):
            return
        libraries = marker.library_layer(details)
        values = settings_layers.to_write(schema, self.settings.global_layer(), game, libraries, released)
        # A settings write only advances the baseline when the user has not edited the file since.
        edited = game_directory.edit_ini(directory / plan.INI_FILENAME, lambda text: ini.set_values(text, values), "the user's settings")
        if edited and original and original == record.fingerprints.get(plan.INI_FILENAME):
            updated = game_directory.identity(directory, plan.INI_FILENAME)
            if updated and updated != original:
                files.replace_json(path, {**details, "fingerprints": {**record.fingerprints, plan.INI_FILENAME: updated}})

    # ── the user's libraries ─────────────────────────────────────────────────

    def _libraries_to_place(
        self, appid: str | None, recorded: tuple[library_choice.Pick, ...] | None, family: library.Family
    ) -> library_choice.ToPlace:
        installed = self.user_libraries.installed()
        chosen = library_choice.to_patch_with(self.library_choices.read(), appid, recorded, installed)
        return library_choice.to_place(chosen, installed, family)

    def wrapper_game(self, directory: Path, appid: str | None) -> marker.SteamGame | None:
        """The Steam game the launch wrapper starts (`appid`, from SteamAppId), for its patch's marker: the user's own
        launch options a patch from the panel kept stay kept, as the wrapper never reads them. None for a game Steam's
        libraries don't hold (a shortcut, another launcher)."""
        game = steam_library.find_game(self.home, appid) if appid else None
        if game is None:
            return None
        recorded = files.read_json(_marker_of(directory))
        return marker.SteamGame(appid, game.name, str(recorded.get("original_launch_options") or ""))

    def placement(self, to_place: library_choice.ToPlace, family: library.Family) -> library_placement.Placement:
        """How a game's libraries go into a game of `family`, from their files on the device."""
        libraries = [item for _, item in to_place.picked] + list(to_place.offered)
        files_dirs = {item.id: str(self.user_libraries.files_dir(item.id)) for item in libraries}
        return library_placement.place(to_place, family.main_dir, files_dirs)

    def chosen_layer(self, chosen: dict[str, str], family: library.Family) -> settings_layers.LibraryLayer:
        """The ini keys the libraries of a choice would set in a game patched with a version of `family`."""
        return self.placement(library_choice.to_place(chosen, self.user_libraries.installed(), family), family).layer

    def library_users(self, library_id: str) -> list[str]:
        """The patched games whose patch placed a library, picked or offered."""
        return library_choice.users(library_id, [(name, details.get("libraries")) for _, name, details in self.patched_markers()])

    def _is_bundle(self, directory: Path) -> bool:
        """Whether `directory` is ~/deckyscaler or inside it: never a game, never to be unpatched or reset."""
        return directory.resolve().is_relative_to(self.plugin_home.resolve())

    def prepare_unpatch(self, directory: Path, *, launcher: dict | None = None, appid: str | None = None) -> tuple:
        """Check the whole undo before any file is removed."""
        return self._undo(directory, launcher, appid)[0]

    def _undo(self, directory: Path, launcher: dict | None, appid: str | None) -> tuple[tuple, list[str]]:
        path, details = self._read_patch(directory, launcher, appid)
        if not path.exists():
            return (), []
        recorded = patch_record.parse(details)
        if recorded is None:
            raise plan.PlanError(DAMAGED_RECORD)
        current = game_directory.current_state(directory, recorded)
        operations = patch_record.plan_unpatch(
            recorded, current, marker=path.name, incomplete=details.get("complete") is False,
        )
        if has_duplicate(directory, details):
            operations = (plan.DeleteFile(bundle.UPSTREAM_MARKER_FILENAME), *operations)
        return operations, list(patch_record.unrestorable(recorded, current))

    @mutating
    def unpatch_directory(self, directory: Path, *, launcher: dict | None = None, appid: str | None = None) -> dict:
        """The marker goes last so that a stopped restore can be safely retried."""
        try:
            operations, lost = self._undo(directory, launcher, appid)
            if not operations:
                return {"status": "success", "message": f"No DeckyScaler patch found in {directory}"}
            self.patches.begin_unpatch(directory)
            game_directory.execute(operations, directory, self.plugin_home)
            self.patches.remove(directory)
        except plan.PlanError as exc:
            return _error(str(exc))
        except PermissionError as exc:
            return _error(f"Permission error while unpatching: {exc}")
        except Exception as exc:
            log.error(f"Unpatch failed: {exc}")
            return _error(f"Unpatch failed: {exc}")
        message = f"OptiScaler files removed from {directory}" + ("." + _lost_said(lost) if lost else "")
        return {"status": "success", "message": message, "lost_backups": lost}

    def patched_markers(self) -> list[tuple[Path, str, dict]]:
        """Every indexed directory whose patch can be read now, with its name and marker."""
        return self.patches.indexed()[0]

    def away(self) -> list[str]:
        """The names of the indexed directories on a drive that isn't mounted: what reaches every patched game
        doesn't reach them until the drive is back."""
        return sorted(name for _, name in self.patches.indexed()[1])

    def _against_its_files(self, directory: Path, details: dict) -> dict:
        """What a game's files say of its patch, without reading any: the files it placed that aren't as it placed them
        (patch_record.changed), but its proxy, told on its own (by its name, and whether the game's own took its place
        back); the game's own files Unpatch can't put back, their backup gone; and whether an earlier version of the
        plugin set the game up for AMD's FSR 4 driver DLL, which patching again takes out (marker.earlier_fsr4)."""
        recorded = patch_record.parse(details)
        earlier_fsr4 = marker.earlier_fsr4(details)
        if recorded is None:
            return {"dll_present": False, "changed_files": [], "lost_backups": [], "proxy_taken_back": False, "earlier_fsr4": earlier_fsr4}
        proxy = details.get("dll_name") or bundle.DEFAULT_PROXY_DLL
        now = game_directory.placed_kinds(directory, recorded)
        changed = patch_record.changed(recorded, now)
        return {
            "dll_present": proxy in now and proxy not in changed,
            "changed_files": [path for path in changed if path != proxy],
            "lost_backups": list(patch_record.unrestorable(recorded, now)),
            # The game's own proxy back in its place (Steam's Verify): OptiScaler doesn't load, though a file is there.
            "proxy_taken_back": proxy in patch_record.taken_back(recorded, now),
            "earlier_fsr4": earlier_fsr4,
        }

    def _against_version(self, details: dict, installed: list[library.Installed], seen: dict[str, frozenset[str]]) -> dict:
        """What a patched game's version, while still in the library, says of the game: whether the game lacks files
        the version holds now (patched while they were gone, it gets them only when patched again, which the launch
        wrapper does at launch), and whether the version is incomplete (files a game gets are gone from it, so the
        game's links to them lead nowhere). `seen` keeps each version's files for the rest of one listing."""
        version = str(details.get("optiscaler_version") or "")
        entry, recorded = next((e for e in installed if e.id == version), None), patch_record.parse(details)
        if entry is None or recorded is None:
            return {"lacks_version_files": False, "version_incomplete": False, "version_changed": False}
        if version not in seen:
            seen[version] = self.library.files_of(version)
        return {
            "lacks_version_files": not version_placement.placed_every_file(recorded, seen[version]),
            "version_incomplete": bool(version_placement.lost_files(entry, seen[version])),
            "version_changed": bool(self.library.changed_files(entry)),
        }

    def patched_games(self) -> dict:
        """Every game and directory the plugin patched, by name: what it was patched with, what its version says of it
        (`_against_version`), and whether it has settings of its own. A Steam game has its appid; a directory patched
        by path has none. Those on a drive that isn't mounted are listed apart (`away`), by name alone."""
        installed = self.library.installed()
        seen: dict[str, frozenset[str]] = {}
        games = []
        for directory, name, details in self.patched_markers():
            appid = str(details.get("appid") or "")
            dll_name = details.get("dll_name") or bundle.DEFAULT_PROXY_DLL
            version = details.get("optiscaler_version")
            games.append({
                "directory": str(directory),
                **({"launcher": True} if "launcher" in details else {}),
                "name": name,
                "appid": appid,
                "dll_name": dll_name,
                "version_id": version,
                "newer_version": library.newer_in_channel(installed, version),
                **self._against_version(details, installed, seen),
                **self._against_its_files(directory, details),
                "patched_at": details.get("patched_at"),
                "record": patch_record.state(details),
                "own_settings": bool(appid) and bool(self.settings.game_layer(appid)),
                "by_wrapper": marker.through_wrapper(details),
                "libraries": details.get("libraries") or [],
            })
        return {
            "status": "success",
            "games": sorted(games, key=lambda game: game["name"].lower()),
            "away": [
                {**row, "launcher": bool(row.get("launcher")),
                 "message": launcher_recovery.availability(row["reason"], row["forgettable"])[1]}
                for row in self.patches.unavailable()
            ],
        }

    def games_using(self, version_id: str) -> library.Users:
        return self.patches.games_using(version_id)

    @mutating
    def patch_user_directory(
        self, directory: str, dll_name: str, version_id: str | None = None
    ) -> dict:
        try:
            target = self.resolve_directory(directory)
        except (FileNotFoundError, NotADirectoryError, PermissionError) as exc:
            log.error(f"Manual patch validation failed: {exc}")
            return _error(str(exc))
        return self.patch_directory(target, dll_name, version_id=version_id)

    @mutating
    def unpatch_user_directory(self, directory: str, confirmed_reset: bool = False, confirmation: str | None = None) -> dict:
        """Unpatch a directory the user picked: by its record, or — for a Decky Framegen version's
        patch, once the user confirmed what the preview showed — by resetting it."""
        try:
            target = self.resolve_directory(directory)
        except (FileNotFoundError, NotADirectoryError, PermissionError) as exc:
            log.error(f"Manual unpatch validation failed: {exc}")
            return _error(str(exc))
        self._check_directory(target)
        if confirmation is not None or confirmed_reset:
            self._confirm(self.preview_unpatch_directory(directory), confirmed_reset, confirmation)
        if confirmed_reset:
            return self._reset_directory(target)
        by_wrapper = marker.through_wrapper(files.read_json(_marker_of(target)))
        # Decky Framegen's marker is refused there: its patch needs the confirmed reset.
        result = self.unpatch_directory(target)
        if result["status"] == "success" and by_wrapper:
            return {**result, "message": result["message"] + "." + WRAPPER_COMES_BACK}
        return result

    def preview_unpatch_directory(self, directory: str) -> dict:
        try:
            target = self.resolve_directory(directory)
            self._check_directory(target)
            return self._preview(target, _marker_of(target), None, None)
        except Exception as exc:
            log.error(f"[DeckyScaler] preview_unpatch_directory failed for {directory}: {exc}")
            return _error(str(exc))

    def _preview(self, target: Path, path: Path | None, appid: str | None, options: str | None) -> dict:
        mode = self._unpatch_mode(path)
        if mode == REPAIR:
            return _error(DAMAGED_RECORD)
        if mode == RECORD:
            operations = self.prepare_unpatch(target, appid=appid)
            preview = {"status": "success", "target_dir": str(target)}
        else:
            preview, operations = self._reset_plan(target, path if appid else None, options)
            if preview["status"] != "success":
                return preview
        token = launcher_routes.fingerprint(
            appid, options, mode, preview, drives.fingerprint(target), game_directory.executable_state(target),
            game_directory.operation_state(target, operations),
        )
        return {**preview, "mode": mode, "confirmation": token}

    @staticmethod
    def _confirm(preview: dict, reset: bool, token: str | None) -> None:
        if preview["status"] != "success":
            raise plan.PlanError(preview["message"])
        if not token or token != preview["confirmation"] or reset != (preview["mode"] == RESET):
            raise plan.PlanError("The patch or game folder has changed. Review it again before continuing.")

    @staticmethod
    def _unpatch_mode(marker_path: Path | None) -> str:
        """RECORD when the marker holds a patch record; REPAIR when it is the plugin's and its record is damaged;
        RESET for anything else (Decky Framegen's marker, or no marker — then only the reset's own evidence rules
        decide whether anything is ours)."""
        if marker_path is None or not marker_path.is_file():
            return RESET
        state = patch_record.state_of(marker_path.name, files.read_json(marker_path))
        return {patch_record.UPSTREAM: RESET, patch_record.DAMAGED: REPAIR}.get(state, RECORD)

    def path_defaults(self) -> dict:
        """Starting points for the pickers: home; the games of the first Steam library found (native or Flatpak),
        else where native Steam would keep them; and Downloads, where Desktop Mode puts what the user brings, or
        home when there is none."""
        libraries = [library for library in steam_library.library_paths(self.home) if (library / "steamapps").is_dir()]
        steam_root = libraries[0] if libraries else steam.steam_root_candidates(self.home)[0]
        downloads = self.home / "Downloads"
        return {
            "home": str(self.home),
            "steam_common": str(steam_root / "steamapps" / "common"),
            "downloads": str(downloads if downloads.is_dir() else self.home),
        }

    # ── Steam games ──────────────────────────────────────────────────────────

    def list_games(self) -> dict:
        try:
            games = [
                {"appid": game.appid, "name": game.name, "install_found": game.install_path.exists()}
                for game in steam_library.installed_games(self.home)
            ]
        except Exception as exc:
            log.error(str(exc))
            return _error(str(exc))
        return {"status": "success", "games": games}

    def is_running(self, directory: Path, launcher: dict | None = None) -> bool:
        """Whether a game in `directory` runs: one of its executables is in a process's command line."""
        executables = [exe for exe in directory.iterdir() if exe.suffix.lower() == ".exe" and exe.is_file()]
        return self._running_executable(executables, launcher) is not None

    def _running_executable(self, candidates: list[Path], launcher: dict | None = None) -> Path | None:
        if not candidates:
            return None
        lines = processes.command_lines(launching=True) if self.launching else processes.command_lines()
        drives = ()
        if launcher is not None:
            prefixes = {Path(route.game.prefix) for route in launcher_routes.read_routes(launcher) if route.game.prefix}
            drives = processes.wine_drives(prefixes, lines)
        return exe_target.running_executable(candidates, lines, drives)

    def _is_running(self, game: steam_library.InstalledGame) -> bool:
        return self._running_executable(steam_library.executables(game.install_path)) is not None

    def _patch_target(self, game: steam_library.InstalledGame) -> tuple[Path, Path | None]:
        candidates = steam_library.executables(game.install_path)
        running = self._running_executable(candidates)
        return exe_target.patch_target(game.install_path, game.name, candidates, running)

    def find_marker(self, install_root: Path) -> Path | None:
        """The game's patch marker: where the patch index says the plugin patched it, else by searching
        the whole install, for the plugin's marker and then the original Decky Framegen's (whose patch is
        reset, having no record). A patch of the plugin's found by searching, its record under either name, goes
        back into the index."""
        if not install_root.exists():
            return None
        for directory, _, _ in self.patched_markers():
            marker_path = _marker_of(directory)
            if marker_path.parent.is_relative_to(install_root) and marker_path.is_file():
                return marker_path
        try:
            for name in (bundle.MARKER_FILENAME, bundle.UPSTREAM_MARKER_FILENAME):
                found = next((path for path in install_root.rglob(name) if path.is_file()), None)
                if found is not None:
                    break
            else:
                return None
        except OSError:
            return None
        self.patches.check(found.parent)
        details = read_marker(found.parent) or {}
        if patch_record.state_of(found.name, details) != patch_record.UPSTREAM:
            # The index learns a patch of ours it didn't know, so the pages listing from it show the game again.
            self.patches.remember(found.parent, details, finished=False)
        return found

    def game_status(self, appid: str) -> dict:
        try:
            return self._game_status(appid)
        except Exception as exc:
            log.error(f"[DeckyScaler] get_game_status failed for {appid}: {exc}")
            return _error(str(exc))

    def _game_status(self, appid: str) -> dict:
        game = steam_library.find_game(self.home, str(appid))
        unpatched = {
            "status": "success",
            "appid": str(appid),
            "patched": False,
            "dll_name": None,
            "target_dir": None,
            "newer_version": None,
            "lacks_version_files": False,
            "version_incomplete": False,
            "version_changed": False,
            "fsr4": None,
            "record": None,
        }
        if game is None:
            return {**unpatched, "install_found": False, "message": "Game not found in Steam library."}
        if not game.install_path.exists():
            return {**unpatched, "name": game.name, "install_found": False, "message": "Game install directory not found."}
        marker_path = self.find_marker(game.install_path)
        if marker_path is None:
            return {**unpatched, "name": game.name, "install_found": True, "message": "Not patched."}

        metadata = files.read_json(marker_path)
        record = patch_record.state_of(marker_path.name, metadata)
        if record in (patch_record.UPSTREAM, patch_record.DAMAGED):
            return {
                **unpatched, "name": game.name, "install_found": True, "patched": True, "record": record,
                "target_dir": str(marker_path.parent),
                "message": PATCHED_BY_DECKY_FRAMEGEN if record == patch_record.UPSTREAM else DAMAGED_RECORD,
            }
        dll_name = metadata.get("dll_name", bundle.DEFAULT_PROXY_DLL)
        # The marker sits in the directory it patched; the path written into it can go stale.
        target_dir = marker_path.parent
        file_status = self._against_its_files(target_dir, metadata)
        dll_present = file_status.pop("dll_present")
        family = library.FAMILIES.get(str(metadata.get("family")))
        version = metadata.get("optiscaler_version")
        installed = self.library.installed()
        if dll_present:
            message = f"Patched with OptiScaler {version} using {dll_name}."
        else:
            message = f"Check {dll_name}. It is missing or has changed."
        return {
            "status": "success",
            "appid": str(appid),
            "name": game.name,
            "install_found": True,
            "patched": dll_present,
            "dll_name": dll_name,
            "target_dir": str(target_dir),
            "patched_at": metadata.get("patched_at"),
            "optiscaler_version": version,
            "newer_version": library.newer_in_channel(installed, version),
            **self._against_version(metadata, installed, {}),
            **file_status,
            "fsr4": _carried_fsr4(target_dir, family),
            "libraries": metadata.get("libraries") or [],
            "by_wrapper": marker.through_wrapper(metadata),
            "record": record,
            "message": message,
        }

    @mutating
    def patch_game(
        self, appid: str, dll_name: str, current_launch_options: str | None, version_id: str | None = None
    ) -> dict:
        """Patch a Steam game. `current_launch_options` is None when Steam didn't say what they are."""
        try:
            return self._patch_game(appid, dll_name, current_launch_options, version_id)
        except Exception as exc:
            log.error(f"[DeckyScaler] patch_game failed for {appid}: {exc}")
            return _error(str(exc))

    def _patch_game(
        self, appid: str, dll_name: str, current_launch_options: str | None, version_id: str | None
    ) -> dict:
        game = steam_library.find_game(self.home, str(appid))
        if game is None:
            return _error("Game not found in Steam library.")
        if not game.install_path.exists():
            return _error("Game install directory does not exist.")
        candidates = steam_library.executables(game.install_path)
        if self._running_executable(candidates) is not None:
            return _error("Close the game before patching.")
        existing_marker = self.find_marker(game.install_path)
        existing = files.read_json(existing_marker) if existing_marker else {}
        stored = str(existing.get("original_launch_options") or "") if existing_marker else None
        # Ours are told by the proxy the game is patched with, else the one it is about to be.
        patched_with = str(existing.get("dll_name") or dll_name)
        original_options = marker.original_launch_options(current_launch_options, stored, patched_with)
        if original_options is None:
            return _error(LAUNCH_OPTIONS_UNKNOWN)

        target_dir, target_exe = exe_target.patch_target(game.install_path, game.name, candidates, None)
        log.info(f"[DeckyScaler] patch_game: appid={appid} dll={dll_name} target={target_dir} exe={target_exe}")
        # A game the launch wrapper starts stays its: patched from here too, its launch options aren't the plugin's to
        # set, or the wrapper would be dropped from them without a word.
        by_wrapper = marker.started_by_wrapper(current_launch_options, existing)
        managed_options = "" if by_wrapper else launch_options.managed(dll_name)
        prepared = self.prepare_patch(
            target_dir,
            dll_name,
            version_id=version_id,
            steam_game=marker.SteamGame(str(appid), game.name, original_options, managed_options),
            through=marker.WRAPPER if by_wrapper else None,
        )
        if existing_marker and existing_marker.parent != target_dir:
            # Validate the new location and version before undoing the old installation.
            moved = self.unpatch_directory(existing_marker.parent, appid=str(appid))
            if moved["status"] != "success":
                return moved
        result = self.apply_patch(target_dir, prepared)
        if result["status"] != "success":
            return result

        options = (
            None
            if by_wrapper
            else marker.launch_options_after_patch(existing.get("launch_options"), managed_options, current_launch_options)
        )
        log.info(f"[DeckyScaler] patch_game success: appid={appid}")
        return {
            "status": "success",
            "appid": str(appid),
            "name": game.name,
            "dll_name": dll_name,
            "target_dir": str(target_dir),
            "launch_options": options,
            "original_launch_options": original_options,
            "optiscaler_version": result.get("optiscaler_version"),
            "message": f"Patched {game.name} with OptiScaler {result.get('optiscaler_version')} using {dll_name}."
            + (" The launch wrapper stays in its launch options." if by_wrapper else ""),
        }

    @mutating
    def unpatch_game(
        self, appid: str, current_launch_options: str | None = None, confirmed_reset: bool = False, confirmation: str | None = None,
    ) -> dict:
        """Unpatch a Steam game: by its record, or — for a Decky Framegen patch, once the
        user confirmed what the preview showed — by resetting it. `current_launch_options` is None when Steam didn't
        say what they are; the answer's `launch_options` is what Steam is to set, None to leave them."""
        try:
            if confirmation is not None or confirmed_reset:
                self._confirm(self.preview_unpatch_game(appid, current_launch_options), confirmed_reset, confirmation)
            return self._unpatch_game(appid, current_launch_options, confirmed_reset)
        except Exception as exc:
            log.error(f"[DeckyScaler] unpatch_game failed for {appid}: {exc}")
            return _error(str(exc))

    def _unpatch_game(self, appid: str, current_launch_options: str | None, confirmed_reset: bool) -> dict:
        game = steam_library.find_game(self.home, str(appid))
        if game is None:
            return _error("Game not found in Steam library.")
        not_patched = {"status": "success", "appid": str(appid), "name": game.name, "launch_options": None}
        if not game.install_path.exists():
            return {**not_patched, "message": "Game install directory does not exist."}
        if self._is_running(game):
            return _error("Close the game before unpatching.")
        marker_path = self.find_marker(game.install_path)
        if self._unpatch_mode(marker_path) == RESET:
            if confirmed_reset:
                return self._reset_game(appid, current_launch_options)
            if marker_path is None:
                return {**not_patched, "message": "No DeckyScaler patch found for this game."}
            return _error(PATCHED_BY_DECKY_FRAMEGEN)

        metadata = files.read_json(marker_path)
        target_dir = marker_path.parent
        result = self.unpatch_directory(target_dir, appid=str(appid))
        if result["status"] != "success":
            return result
        log.info(f"[DeckyScaler] unpatch_game success: appid={appid} target={target_dir}")
        options = marker.launch_options_after_unpatch(
            current_launch_options, str(metadata.get("original_launch_options") or ""), metadata.get("dll_name")
        )
        return {
            "status": "success",
            "appid": str(appid),
            "name": game.name,
            "launch_options": options,
            "message": f"Unpatched {game.name}."
            + _options_left(current_launch_options, options, marker.through_wrapper(metadata))
            + _lost_said(result["lost_backups"]),
        }

    # ── unpatching what Decky Framegen patched ──────────────────────
    # Such a patch has no record, so Unpatch resets the directory instead: for one game the
    # user picked, shown first (preview), carried out only once the user confirms.

    def _reset_target(self, appid: str) -> tuple[steam_library.InstalledGame, Path, Path | None]:
        game = steam_library.find_game(self.home, str(appid))
        if game is None:
            raise LookupError("Game not found in Steam library.")
        if not game.install_path.exists():
            raise LookupError("Game install directory does not exist.")
        marker_path = self.find_marker(game.install_path)
        # The marker sits in the directory it patched. The path Decky Framegen wrote into it is not
        # trusted: it can name a mount point or a library location that no longer exists.
        target = marker_path.parent if marker_path is not None else self._patch_target(game)[0]
        return game, target, marker_path

    def _reset_plan(
        self, directory: Path, marker_path: Path | None, current_launch_options: str | None
    ) -> tuple[dict, tuple[plan.Operation, ...]]:
        """What resetting `directory` does, as the frontend shows it, and the operations that do it."""
        self._check_directory(directory)
        if read_marker(directory) is not None or self.patches.orphan_links(directory):
            return _error(DAMAGED_RECORD), ()
        entries, plugin_entries = game_directory.listing(directory)
        marked_elsewhere = marker_path is not None and marker_path.parent != directory
        reset = stock_reset.plan(entries, plugin_entries, marked_elsewhere)
        if reset.evidence is None:
            return _error(f"No sign of DeckyScaler in {directory}; nothing to reset."), ()
        found = files.read_json(marker_path) if marker_path else {}
        # The original's marker names its proxy too: ours are told by it, else by any.
        new_options = marker.launch_options_after_unpatch(
            current_launch_options, str(found.get("original_launch_options") or ""), found.get("dll_name") or None
        )
        preview = {
            "status": "success",
            "target_dir": str(directory),
            "evidence": reset.evidence,
            "remove": list(reset.removed),
            "restore": list(reset.restored),
            "unrecoverable": list(reset.unrecoverable),
            "launch_options": new_options,
        }
        return preview, reset.operations

    def preview_unpatch_game(self, appid: str, current_launch_options: str | None) -> dict:
        """How unpatching a game goes: by its record (nothing to confirm), or a reset whose preview
        the user confirms first."""
        try:
            game, target, marker_path = self._reset_target(appid)
            preview = self._preview(target, marker_path, str(appid), current_launch_options)
            return {**preview, "name": game.name} if preview["status"] == "success" else preview
        except Exception as exc:
            log.error(f"[DeckyScaler] preview_unpatch_game failed for {appid}: {exc}")
            return _error(str(exc))

    def _reset_game(self, appid: str, current_launch_options: str | None) -> dict:
        try:
            game, target, marker_path = self._reset_target(appid)
            if self._is_running(game):
                return _error("Close the game before resetting it.")
            preview, operations = self._reset_plan(target, marker_path, current_launch_options)
            if preview["status"] != "success":
                return preview
            game_directory.execute(operations, target, self.plugin_home)
            if marker_path is not None and marker_path.exists():
                marker_path.unlink()
            self.patches.remove(target)
            log.info(f"[DeckyScaler] reset_game: appid={appid} target={target}")
            return {**preview, "name": game.name, "message": f"{game.name} is back to how it shipped."}
        except Exception as exc:
            log.error(f"[DeckyScaler] reset_game failed for {appid}: {exc}")
            return _error(str(exc))

    def _reset_directory(self, target: Path) -> dict:
        try:
            preview, operations = self._reset_plan(target, None, None)
            if preview["status"] != "success":
                return preview
            game_directory.execute(operations, target, self.plugin_home)
            self.patches.remove(target)
            log.info(f"[DeckyScaler] reset_directory: {target}")
            return {**preview, "message": f"{target} is back to how it shipped."}
        except Exception as exc:
            log.error(f"[DeckyScaler] reset_directory failed for {target}: {exc}")
            return _error(str(exc))
