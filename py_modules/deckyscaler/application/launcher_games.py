"""Verify an external launch against its live installation before touching its shared patch."""

from __future__ import annotations

from pathlib import Path

from deckyscaler.domain import launcher_routes as routes
from deckyscaler.domain.patch_plan import PlanError
from deckyscaler.infrastructure import files, game_locator


def _check_routes(home: Path, directory: Path, bound: tuple[routes.Route, ...]) -> None:
    if directory != bound[0].directory:
        raise PlanError("This patch belongs to another folder. Check the original location first.")
    libraries = {}
    hashes = {}
    for route in bound:
        game = route.game
        prefix = game.prefix if game.source == "epic" else ""
        if prefix not in libraries:
            libraries[prefix] = game_locator.discovery(home, prefix=prefix)
        if routes.source_state(route, libraries[prefix]) == "conflict":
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
