"""When game files disappear, recovery never guesses what to restore or delete."""

from pathlib import PurePosixPath

import pytest

from deckyscaler.domain import bundle, launcher_recovery as recovery, patch_record
from deckyscaler.domain.launch_target import Candidate
from deckyscaler.domain.launcher_routes import Route
from deckyscaler.domain.patch_plan import DeleteFile, PlanError


def test_relocation_keeps_the_game_layout_and_does_not_change_the_old_record():
    game = Candidate("heroic", "/client", "A", "A", "/old", "/old/bin/Game.exe")
    original = Route(game, "a" * 64)
    moved, = recovery.relocated((original,), PurePosixPath("/new/bin"))
    assert moved.game.install == "/new"
    assert moved.game.exe == "/new/bin/Game.exe"
    assert moved.sha256 == original.sha256
    with pytest.raises(PlanError):
        recovery.relocated((original,), PurePosixPath("/new/other"))


def test_cleanup_drops_only_recognised_files_without_restoring_backups_or_deleting_changed_settings():
    patch = patch_record.PatchRecord(
        (patch_record.Placed("dxgi.dll", "link:/proxy"), patch_record.Placed("OptiScaler.ini", None)),
        (patch_record.Backup("dxgi.dll", "dxgi.dll.b"),), (), fingerprints={"OptiScaler.ini": "old"},
    )
    current = {"dxgi.dll": "link:/proxy", "dxgi.dll.b": "original", "OptiScaler.ini": "edited"}
    assert recovery.cleanup(patch, current, False) == (DeleteFile("dxgi.dll"), DeleteFile(bundle.MARKER_FILENAME))
    with pytest.raises(PlanError):
        recovery.cleanup(patch, {**current, "dxgi.dll": "new-game"}, False)


def test_actions_follow_the_folder_even_if_the_launcher_went_away():
    assert recovery.installed_state(["unavailable"], 0, True)[2] == ["patch", "unpatch"]
    assert recovery.installed_state(["unlisted"], 1, True)[2] == ["cleanup"]
    assert recovery.installed_state(["ready", "unlisted"], 1, True)[2] == ["unbind"]
    assert recovery.installed_state(["conflict"], 1, True)[2] == []
    assert recovery.installed_state(["ready"], 0, False)[2] == ["unpatch"]
    assert recovery.availability("offline", True)[2] == ["forget"]
    assert recovery.availability("unreadable", False)[2] == []
    assert recovery.availability("damaged", False)[2] == []
