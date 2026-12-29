"""Reconcile saved launch routes with known folders. Listing never adopts a newly found patch."""

from __future__ import annotations

from pathlib import Path

from deckyscaler.domain import launcher_recovery as recovery, launcher_routes as routes, patch_record
from deckyscaler.domain.launch_target import Discovery
from deckyscaler.domain.patch_plan import PlanError
from deckyscaler.infrastructure import game_directory, game_locator, patch_index

from .patch_registry import PatchRegistry


def sources(home: Path, bound: tuple[routes.Route, ...], libraries: dict[str, Discovery]) -> list[str]:
    states = []
    for route in bound:
        prefix = route.game.prefix if route.game.source == "epic" else ""
        if prefix not in libraries:
            libraries[prefix] = game_locator.discovery(home, prefix=prefix)
        states.append(routes.source_state(route, libraries[prefix]))
    return states


def _status(directory: Path, bound: tuple[routes.Route, ...], states: list[str]) -> tuple[str, str, list[str]]:
    details = patch_index.read_marker(directory) or {}
    record = patch_record.parse(details)
    if record is None:
        return recovery.availability("damaged", False)
    missing = sum(not Path(route.game.exe).is_file() for route in bound)
    status = recovery.installed_state(states, missing, details.get("complete") is True)
    if status[0] == "ready" and (changed := patch_record.changed(record, game_directory.placed_kinds(directory, record))):
        return "conflict", f"Check these missing or changed files: {', '.join(changed)}.", ["unpatch"]
    return status


def catalog(home: Path, registry: PatchRegistry, found: Discovery, prefix: str, appid: str, issues: list[str]):
    libraries = {} if appid else {prefix: found}
    known = {Path(row["directory"]): row for row in registry.rows()}
    # Only inspect paths named by local clients or the index. In particular, do not
    # follow a marker on another drive that happens to be mounted at a known path.
    for directory in dict.fromkeys([*known, *(Path(game.exe).parent for game in found.candidates)]):
        row = known.get(directory)
        try:
            if row is None:
                registry.check(directory, inspecting=True)
                details = patch_index.read_marker(directory) or {}
                if "launcher" not in details:
                    continue
                bound = routes.owned_routes(details)
                dll, version = details.get("dll_name", ""), details.get("optiscaler_version", "")
            else:
                if row["launcher"] is None:
                    continue
                bound = routes.read_routes(row["launcher"])
                if not routes.relevant(appid, found.candidates, bound):
                    continue
                dll, version = row["dll"], row["version"]
            previous = ""
            if row and row["reason"]:
                status = recovery.availability(row["reason"], row["forgettable"])
            elif row is None or directory != bound[0].directory:
                old = Path(bound[0].directory)
                if old != directory and registry.can_relink(directory, old):
                    previous = str(old)
                    status = "moved", "Check both folders before updating the saved location.", ["relink"]
                else:
                    status = "untracked", "Review the patch before adding this folder to the saved list.", ["recover"]
                bound = recovery.relocated(bound, directory)
            else:
                status = _status(directory, bound, sources(home, bound, libraries))
            state, reason, actions = status
            yield directory, bound, dll, version, dict(state=state, reason=reason, actions=actions, previous=previous)
        except (PlanError, OSError, ValueError, RuntimeError) as exc:
            issues.append(f"{directory} — {exc}")
