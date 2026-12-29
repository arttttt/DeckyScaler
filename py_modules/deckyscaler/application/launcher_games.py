"""Verify an external launch against its live installation before touching its shared patch."""

from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from deckyscaler.domain import bundle, launch_options, library, patch_record
from deckyscaler.domain import launcher_recovery as recovery
from deckyscaler.domain import launcher_routes as routes
from deckyscaler.domain.launch_target import Candidate
from deckyscaler.domain.patch_plan import PlanError
from deckyscaler.infrastructure import drives, files, game_directory, game_locator, patch_index

from . import launcher_records

if TYPE_CHECKING:
    from .patcher import Patcher


def _game_json(game: Candidate) -> dict:
    return {
        "id": routes.candidate_id(game), "name": game.name, "gameId": game.game_id,
        "source": game.source, "instance": game.instance, "flatpak": game.flatpak,
        "appid": game.appid, "profile": game.profile, "prefix": game.prefix,
        "variant": game.variant, "exe": game.exe, "root": game.install,
        "directory": str(Path(game.exe).parent),
    }


def _check_routes(home: Path, directory: Path, bound: tuple[routes.Route, ...]) -> None:
    if directory != bound[0].directory:
        raise PlanError("This patch belongs to another folder. Check the original location first.")
    hashes = {}
    for route, state in zip(bound, launcher_records.sources(home, bound, {})):
        game = route.game
        if state == "conflict":
            raise PlanError(f"Another game is now installed in {game.install}. Check the previous installation.")
        exe = game_locator.verified_exe(game.install, game.exe)
        if exe != Path(game.exe):
            raise PlanError(f"Check the location of {game.exe} before changing its patch.")
        if exe not in hashes:
            hashes[exe] = files.sha256(exe)
        if hashes[exe] != route.sha256:
            raise PlanError(f"{exe} has changed since this patch was installed. Check the installation.")


def check_launcher(home: Path, directory: Path, details: dict) -> None:
    """The same check for settings and library changes initiated outside the launcher page."""
    if "launcher" in details:
        try:
            _check_routes(home, directory, routes.owned_routes(details))
        except PlanError as exc:
            raise OSError(str(exc)) from exc


class LauncherGames:
    def __init__(self, patcher: Patcher):
        self.patcher = patcher
        self.home = patcher.home
        self.registry = patcher.patches

    def _patch_json(self, directory: Path, bound: tuple[routes.Route, ...], dll: str, version: str) -> dict:
        dll, version = routes.patch_options(dll, version)
        return {
            "directory": str(directory), "routes": [_game_json(route.game) for route in bound],
            "dllName": dll, "versionId": version, "override": (launch_options.override_entry(dll) or "") if dll else "",
            "filesPath": str(self.patcher.library.version_dir(version) / library.FILES_DIRNAME) if version else "",
        }

    def list_games(self, prefix: str = "", appid: str = "") -> dict:
        try:
            found = game_locator.discovery(self.home, prefix=prefix, appid=appid)
            if prefix or appid:
                self.registry.seen_directories(Path(game.exe).parent for game in found.candidates)
            issues = list(found.issues)
            catalog = launcher_records.catalog(self.home, self.registry, found, prefix, appid, issues)
            patches = [{**self._patch_json(path, bound, dll, version), **state}
                       for path, bound, dll, version, state in catalog]
            used = {patch["versionId"] for patch in patches}
            store = self.patcher.library
            damaged = {entry.id for entry in store.installed() if entry.id in used and store.incomplete(entry)}
            for patch in patches:
                if patch["versionId"] in damaged:
                    warning = "OptiScaler files are missing or changed. Choose Download again on the OptiScaler page."
                    patch["reason"] = f"{patch['reason']} {warning}".strip()
                    if patch["state"] == "ready":
                        patch["state"] = "conflict"
            return {"ok": True, "games": [_game_json(game) for game in found.candidates], "patches": patches, "issues": issues}
        except (OSError, ValueError, RuntimeError) as exc:
            return {"ok": False, "error": str(exc)}

    def _selection(self, request: dict) -> routes.Route:
        found = game_locator.discovery(self.home, prefix=request.get("prefix", ""), appid=request.get("appid", ""))
        for game in found.candidates:
            if routes.candidate_id(game) == request["id"]:
                exe = game_locator.verified_exe(game.install, request.get("exe", game.exe))
                if exe is None:
                    raise PlanError(f"Choose an accessible game EXE inside {game.install}.")
                return routes.Route(replace(game, exe=str(exe)), files.sha256(exe))
        raise PlanError("This launch has changed. Refresh the list and choose the game again.")

    def _write_routes(self, directory: Path, previous: dict, details: dict) -> dict:
        # If interrupted after the atomic marker replacement, the registry can still
        # distinguish this exact change from a different installation at the old path.
        revision = datetime.now(timezone.utc).isoformat()
        details = {**details, "patched_at": revision}
        self.registry.begin(directory, previous, details["optiscaler_version"], pending=revision)
        if patch_index.read_marker(directory) != previous:
            raise PlanError("The launch record changed. Review it again.")
        files.replace_json(directory / bundle.MARKER_FILENAME, details)
        self.registry.remember(directory, details, finished=False)
        return {"status": "success"}

    def _restore(self, directory: Path, previous: Path | None, details: dict, bound: tuple[routes.Route, ...]) -> dict:
        result = self.registry.recover(directory, previous)
        if result["status"] != "success" or str(directory) == details.get("target_dir"):
            return result
        return self._write_routes(directory, details, {**details, "target_dir": str(directory), "launcher": routes.launcher(bound)})

    def _account(self, request: dict, directory: Path) -> tuple[dict, Callable[[], dict]]:
        """Recover or forget the accounting only. Never infer permission to undo game files."""
        action = request["action"]
        rows = {item["directory"]: item for item in self.registry.rows()}
        row = rows.get(str(directory), {})
        bound = routes.read_routes(row["launcher"]) if row.get("launcher") else ()
        dll, version = row.get("dll", ""), row.get("version", "")
        warnings, affected = [], []
        evidence = [request, row]
        if action == "forget":
            if not row.get("forgettable"):
                raise PlanError("This patch may still be active. Check its folder first.")
            apply = partial(self.registry.forget, str(directory))
        else:
            self.registry.check(directory, inspecting=True)
            evidence.extend([drives.fingerprint(directory), game_directory.executable_state(directory)])
            details = patch_index.read_marker(directory)
            if self.patcher.is_running(directory, (details or row).get("launcher")):
                raise PlanError("Close the game before changing this patch.")
            if details is None:
                if action != "recover":
                    raise PlanError("A move needs the original patch record.")
                links = self.registry.orphan_links(directory)
                evidence.append(links)
                if links:
                    affected = [f"{name} → {target}" for name, target in sorted(links.items())]
                    warnings.append("Only links remain. This protects their dependencies without removing or restoring any files.")
                    apply = partial(self.registry.recover, directory)
                elif row.get("can_finish"):
                    warnings.append("No patch links remain. Finish the interrupted operation and release its version protection.")
                    apply = partial(self.registry.recover, directory, finish=True)
                else:
                    raise PlanError("No verifiable patch record or patch links remain in this folder.")
            else:
                original = routes.owned_routes(details)
                recorded = routes.recorded_patch(details, original)
                bound = recovery.relocated(original, directory)
                if bound != original:
                    if patch_index.has_duplicate(directory, details):
                        raise PlanError("Check both patch records before updating the location.")
                    _check_routes(self.home, directory, bound)
                    self.patcher.prepare_unpatch(directory, launcher=details["launcher"])
                    affected = [bundle.MARKER_FILENAME]
                    warnings.append(f"The record previously pointed to {original[0].directory}.")
                previous = None
                if action == "relink":
                    previous = Path(request.get("previous", ""))
                    if previous != original[0].directory or not self.registry.can_relink(directory, previous):
                        raise PlanError("The previous folder is still present or does not match this patch.")
                    evidence.append(rows.get(str(previous)))
                dll, version = details.get("dll_name", ""), details.get("optiscaler_version", "")
                evidence.extend([details, game_directory.current_state(directory, recorded)])
                apply = partial(self._restore, directory, previous, details, bound)
        preview = {
            **self._patch_json(directory, bound, dll, version), "files": affected, "warnings": warnings,
            "exe": bound[0].game.exe if bound else "",
        }
        return {"ok": True, **preview, "token": routes.fingerprint(preview, evidence)}, apply

    def _cleanup(self, directory: Path, operations: tuple) -> dict:
        self.registry.begin_unpatch(directory)
        game_directory.execute(operations, directory, self.patcher.plugin_home)
        self.registry.remove(directory)
        return {"status": "success"}

    def _prepare(self, request: dict) -> tuple[dict, Callable[[], dict]]:
        """Resolve the request afresh. Only the callback prepared under the lock can run."""
        if not isinstance(request, dict) or not all(isinstance(value, str) for value in request.values()):
            raise PlanError("Invalid launcher request.")
        action = request.get("action")
        selected = self._selection(request) if action in ("patch", "bind") and request.get("id") else None
        directory = Path(selected.directory if selected else request.get("directory", ""))
        if not directory.is_absolute() or ".." in directory.parts:
            raise PlanError("Select an absolute game directory.")
        if action == "forget":
            return self._account(request, directory)
        if directory.resolve(strict=True) != directory:
            raise PlanError("The game folder has changed. Select the game again.")
        if action in ("relink", "recover"):
            return self._account(request, directory)
        self.registry.check(directory)
        executables = game_directory.executable_state(directory)
        details = patch_index.read_marker(directory)
        bound = routes.for_action(request, selected, details)
        existing = details or {}
        dll = existing.get("dll_name", bundle.DEFAULT_PROXY_DLL)
        version = existing.get("optiscaler_version", "")
        warnings = []
        current = {}
        shown = bound
        if details is not None:
            if not any(row["directory"] == str(directory) and not row["reason"] for row in self.registry.rows()):
                raise PlanError("Recover the patch record for this folder first.")
            if existing.get("target_dir") != str(directory) or not (directory / bundle.MARKER_FILENAME).is_file():
                raise PlanError("The patch record belongs to a different folder.")
            before = routes.owned_routes(details)
            recorded = routes.recorded_patch(details, before)
            if not details.get("complete") and action not in ("unpatch", "cleanup"):
                raise PlanError("This patch was interrupted. Review its removal first.")
            if action in ("bind", "unbind") and patch_index.has_duplicate(directory, details):
                raise PlanError("Check both patch records before changing launch methods.")
            if action == "cleanup":
                if executables:
                    raise PlanError("This folder still contains an executable. Check the game before removing leftovers.")
                if "conflict" in launcher_records.sources(self.home, before, {}):
                    raise PlanError("Another game is installed here. Check the folder before removing leftovers.")
            else:
                _check_routes(self.home, directory, bound)
            if action == "bind" and any(route.game.exe == selected.game.exe and route.sha256 != selected.sha256 for route in before):
                warnings.append("The game EXE has changed. Check this installation before confirming the updated file.")
            if action == "unbind":
                shown = before
            current = game_directory.current_state(directory, recorded)
            if action not in ("unpatch", "cleanup") and not patch_record.intact(recorded, current):
                raise PlanError("Files in this patch have changed. Check the game folder first.")
            if action in ("unpatch", "cleanup"):
                lost = patch_record.unrestorable(recorded, current)
                if lost:
                    warnings.append(f"Missing backups for {', '.join(lost)}. Verify the game files in the launcher.")
        launcher = routes.launcher(bound)
        operations = ()
        planned = None
        if action == "patch":
            old_dll = dll
            dll = request.get("dllName") or dll
            prepared = self.patcher.prepare_patch(directory, dll, version_id=request.get("versionId") or None, launcher=launcher)
            if details and (old_dll != dll or version != prepared.version_id):
                old = self._patch_json(directory, bound, old_dll, version)
                warnings.append(f"Review the previous launch settings ({old['override'] or old_dll}) and access to {old['filesPath']}.")
            version = prepared.version_id
            operations = (*prepared.undo, *prepared.operations)
            planned = asdict(prepared.record)
            apply = partial(self.patcher.apply_patch, directory, prepared)
        else:
            # Include the incoming prefix on bind and the departing one on unbind.
            undo = self.patcher.prepare_unpatch(directory, launcher=launcher if action == "bind" else existing["launcher"])
            if action == "cleanup":
                operations = recovery.cleanup(undo)
                warnings.append("Backups, modified settings and unrelated files stay in the folder.")
                apply = partial(self._cleanup, directory, operations)
            elif action == "unpatch":
                operations = undo
                apply = partial(self.patcher.unpatch_directory, directory, launcher=launcher)
            else:
                apply = partial(self._write_routes, directory, existing, {**existing, "launcher": launcher})
        affected = game_directory.operation_state(directory, operations)
        affected[bundle.MARKER_FILENAME] = game_directory.identity(directory, bundle.MARKER_FILENAME)
        preview = {
            **self._patch_json(directory, shown, dll, version),
            "exe": (selected or bound[0]).game.exe, "files": sorted(affected), "warnings": warnings,
        }
        token = routes.fingerprint(request, preview, drives.fingerprint(directory), executables, launcher, affected, current, planned)
        return {"ok": True, "token": token, **preview}, apply

    def preview(self, request: dict) -> dict:
        try:
            preview, _ = self._prepare(request)
            if request["action"] != "forget":
                # A manual selection can reveal a copy outside the launcher's default EXE folder.
                self.registry.seen_directories([Path(preview["directory"])])
            return preview
        except (PlanError, OSError, ValueError, RuntimeError) as exc:
            return {"ok": False, "error": str(exc)}

    def confirm(self, request: dict, token: str) -> dict:
        try:
            with self.patcher.mutation():
                preview, apply = self._prepare(request)
                if token != preview["token"]:
                    raise PlanError("The game or patch changed after the preview. Review the changes again.")
                result = apply()
                if result["status"] != "success":
                    raise PlanError(result["message"])
                return {"ok": True}
        except (PlanError, OSError, ValueError, RuntimeError) as exc:
            return {"ok": False, "error": str(exc)}
