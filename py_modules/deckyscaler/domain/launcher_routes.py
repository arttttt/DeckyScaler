"""The launch routes that share a single patch in the directory beside their EXEs."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from pathlib import PurePosixPath

from . import bundle, launch_target, marker, patch_record
from .patch_plan import PlanError


def fingerprint(*values) -> str:
    """A stable key across Decky calls, including a preview repeated under the patch lock."""
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def candidate_id(game: launch_target.Candidate) -> str:
    """Renaming a shortcut changes no target. Redirecting it invalidates a selection."""
    return fingerprint(asdict(replace(game, name="")))


@dataclass(frozen=True)
class Route:
    game: launch_target.Candidate
    sha256: str

    @property
    def directory(self) -> PurePosixPath:
        return PurePosixPath(self.game.exe).parent

    def matches(self, other: launch_target.Candidate) -> bool:
        """A re-created shortcut in the same profile can have a new Steam number."""
        return replace(self.game, name=other.name, appid=other.appid) == other


def launcher(routes: tuple[Route, ...]) -> dict:
    return {"routes": [{**asdict(route.game), "sha256": route.sha256} for route in routes]}


def read_routes(data: dict) -> tuple[Route, ...]:
    """An incomplete list could hide another launch that would lose its files."""
    routes = []
    try:
        for item in data["routes"]:
            fields = dict(item)
            digest = fields.pop("sha256")
            game = launch_target.Candidate(**fields)
            if not all(isinstance(value, str) for value in asdict(game).values()):
                raise ValueError
            root, exe = PurePosixPath(game.install), PurePosixPath(game.exe)
            if (not game.game_id or not game.source or not game.instance or not launch_target.game_executable(root, exe)
                    or not isinstance(digest, str) or len(digest) != 64):
                raise ValueError
            routes.append(Route(game, digest))
    except (KeyError, TypeError, ValueError):
        raise PlanError("This patch has an unreadable launch record.") from None
    if not routes or len({route.directory for route in routes}) != 1:
        raise PlanError("The launch record does not identify a single game folder.")
    return tuple(routes)


def owned_routes(details: dict) -> tuple[Route, ...]:
    if details.get("appid") or marker.through_wrapper(details) or "launcher" not in details:
        raise PlanError("This folder already has a Steam, wrapper or manual patch. Manage it where it was created.")
    return read_routes(details["launcher"])


def patch_options(dll: str, version: str) -> tuple[str, str]:
    proxy = dll if isinstance(dll, str) and dll in bundle.VALID_DLL_NAMES else ""
    valid = isinstance(version, str) and PurePosixPath(version).name == version and not version.startswith(".")
    return proxy, version if valid else ""


def recorded_patch(details: dict, bound: tuple[Route, ...]) -> patch_record.PatchRecord:
    record = patch_record.parse(details)
    dll, version = patch_options(details.get("dll_name", ""), details.get("optiscaler_version", ""))
    if record is None or details.get("target_dir") != str(bound[0].directory) or not dll or not version:
        raise PlanError("This patch record is damaged. Check the original folder.")
    return record


def bind(routes: tuple[Route, ...], route: Route, details: dict, dll: str, version: str) -> tuple[Route, ...]:
    """Sharing is explicit. Never switch the other launches to a different patch when binding."""
    if (dll and dll != details.get("dll_name")) or (version and version != details.get("optiscaler_version")):
        raise PlanError("All launches in this folder share one proxy, version and settings file. Choose the existing patch.")
    if route.directory != routes[0].directory:
        raise PlanError("Choose an EXE beside the existing patch.")
    # One updated EXE can be shared by several profiles. Refresh its digest only
    # when the selected installation already used this file before the update.
    refresh = any(old.game.exe == route.game.exe and old.game.game_id == route.game.game_id
                  and old.game.instance == route.game.instance for old in routes)
    return tuple(
        replace(old, sha256=route.sha256) if refresh and old.game.exe == route.game.exe else old
        for old in routes if not old.matches(route.game)
    ) + (route,)


def unbind(routes: tuple[Route, ...], selected: str) -> tuple[Route, ...]:
    remaining = tuple(route for route in routes if candidate_id(route.game) != selected)
    if not remaining:
        raise PlanError("This is the last launch. Unpatch the game to remove its files.")
    if len(remaining) == len(routes):
        raise PlanError("This launch has changed. Refresh the list.")
    return remaining


def source_state(route: Route, discovery: launch_target.Discovery) -> str:
    """A missing client cannot attest to an uninstall. A different game at the same path is a conflict."""
    game = route.game
    here = [other for other in discovery.candidates
            if other.instance == game.instance and other.source == game.source and other.install == game.install]
    if any(other.game_id == game.game_id for other in here):
        return "ready"
    if here:
        return "conflict"
    return "unlisted" if game.instance in discovery.read_instances else "unavailable"


def relevant(appid: str, candidates: tuple[launch_target.Candidate, ...], bound: tuple[Route, ...]) -> bool:
    """Keep the former folder visible when a shortcut, install or EXE has moved."""
    if not appid or any(route.game.appid == appid for route in bound):
        return True
    for candidate in candidates:
        for route in bound:
            game = route.game
            if route.directory == PurePosixPath(candidate.exe).parent or (
                game.source == candidate.source and game.instance == candidate.instance and game.game_id == candidate.game_id
            ):
                return True
    return False


def for_action(request: dict, selected: Route | None, details: dict | None) -> tuple[Route, ...]:
    """A discovered game can start a patch or join one. Only the folder's record can request a repatch."""
    action = request.get("action")
    if details is None:
        if action != "patch" or selected is None:
            raise PlanError("Select an installed game to start a new patch.")
        return (selected,)
    bound = owned_routes(details)
    if selected is not None:
        if action != "bind":
            raise PlanError("This folder is already patched. Bind the launch to share its existing files.")
        return bind(bound, selected, details, request.get("dllName", ""), request.get("versionId", ""))
    if action == "unbind":
        return unbind(bound, request.get("id", ""))
    if action not in ("patch", "unpatch", "cleanup"):
        raise PlanError("Select a launch to bind to this patch.")
    return bound
