"""Identifying patches and the versions they protect independently of today's mount table."""

from dataclasses import replace
from pathlib import Path

import pytest

from deckyscaler.domain import marker, patch_record
from deckyscaler.domain.patch_tracking import Indexed, Observation, users


def test_a_launcher_patch_keeps_all_routes_without_claiming_a_steam_game():
    folder = Path("/games/Bin")
    routes = {"routes": [{"name": "Game", "appid": "123"}, {"name": "Other route"}]}
    details = marker.build(
        dll_name="dxgi.dll", target_dir=folder, backed_up_files=[], optiscaler_version="stable",
        family="10", patched_at="now", launcher=routes,
    )
    assert details["launcher"] == routes
    assert details["appid"] == ""
    assert marker.shown_name(details, folder) == "Game"
    assert marker.shown_name({"launcher": {"routes": [None]}}, folder) == str(folder)


def test_only_finishing_a_replacement_releases_the_old_version():
    record = patch_record.to_json(patch_record.PatchRecord((), (), ()), complete=True)
    old = dict(record, optiscaler_version="old")
    new = dict(record, optiscaler_version="new")
    pending = Indexed("Game").recorded(old).starting("new")
    assert pending.recorded(old).versions == ("old", "new")
    assert pending.recorded(dict(new, complete=False), finished=True).versions == ("old", "new")
    assert pending.recorded(new, finished=True).versions == ("new",)


def test_an_unknown_version_blocks_all_but_a_known_one_protects_only_its_users():
    entries = [
        Observation("/a", Indexed("A"), "offline"),
        Observation("/b", Indexed("B", versions=("stable",)), "missing"),
        Observation("/c", Indexed("C", versions=("stable", "nightly"))),
    ]
    assert users(entries, "stable").unresolved == ("B",)
    assert users(entries, "nightly").unresolved == ()
    assert users(entries, "nightly").patched == ("C",)
    assert users(entries, "other").away == ("A",)
    assert users(entries, "other").patched == ()


def test_a_known_card_must_be_present_and_identifiable_before_inspecting_its_files():
    game = Indexed("Game", drive="ABC", inode=1)
    assert game.volume_issue(True, False, None) == "offline"
    assert game.volume_issue(True, True, None) == "unknown_drive"
    assert game.volume_issue(True, True, "DEF") == "different_drive"
    assert game.volume_issue(True, True, "ABC") is None
    assert Indexed("Legacy").volume_issue(True, True, "ABC") is None


def test_a_launcher_patch_cannot_be_taken_over_by_a_manual_repair():
    missing = Observation("/a", Indexed("Game", launcher={"routes": []}), "missing_marker")
    assert missing.accessible(inspecting=True)
    assert not missing.accessible(inspecting=False)
    assert replace(missing, entry=Indexed("Game")).accessible(inspecting=False)
    assert not replace(missing, reason="unreadable").accessible(inspecting=True)


def test_missing_marker_alone_never_proves_an_interruption():
    entry = Indexed("Game", pending="planned")
    assert Observation("/a", entry, "missing_marker").interrupted
    assert not Observation("/a", entry, "unreadable").interrupted
    previous = replace(entry, patched_at="old")
    assert not Observation("/a", previous, "missing_marker").interrupted
    assert Observation("/a", replace(previous, removing=True), "missing_marker").interrupted


def test_dependencies_inferred_from_orphan_links_never_escape_the_version_directory():
    known = Indexed("Game", versions=("old",))
    links = {"a": "/versions/new/files/a", "b": "/versions/../files/b", "c": "/other/v/files/c"}
    assert known.with_links(links, Path("/versions")).versions == ("new", "old")


def test_an_unindexed_launch_target_needs_evidence_of_a_dependency():
    versions = Path("/versions")
    target = Observation("/game", Indexed("Game"), "missing_marker")
    assert target.untracked({}, versions) is None
    links = {"proxy": "/versions/new/files/a"}
    assert target.untracked(links, versions).versions == ("new",)
    copied = Observation("/game", Indexed("Game", versions=("old",)))
    assert copied.untracked(links, versions).versions == ("new", "old")
    assert copied.untracked({}, versions).reason == "untracked"


def test_only_the_planned_replacement_or_the_same_record_can_be_read_back():
    old = Indexed("Game", versions=("A",), patched_at="old").starting("B", "new")
    assert old.accepts(old)
    assert old.accepts(replace(old, patched_at="new"))
    assert not old.accepts(replace(old, patched_at="other"))
    assert not old.accepts(replace(old, patched_at="new", versions=("C",)))
    assert not old.accepts(replace(old, appid="another"))
    assert users([Observation("/a", old, "changed")], "unknown").unresolved == ("Game",)


@pytest.mark.parametrize("reason", [None, "unreadable", "missing_marker", "damaged", "changed", "unknown_drive"])
def test_only_a_missing_directory_or_absent_drive_can_be_forgotten_or_rebound(reason):
    game = Indexed("Game", drive="ABC", inode=1, patched_at="then", versions=("stable",))
    here = Observation("/a", game, reason)
    assert not here.forgettable
    assert not here.can_move_to(game)


def test_a_move_requires_a_matching_patch_and_a_missing_folder_or_the_same_remounted_drive():
    game = Indexed("Game", drive="ABC", inode=1, patched_at="then", versions=("stable",))
    missing = Observation("/a", game, "missing")
    assert missing.forgettable and missing.can_move_to(game)
    assert not missing.can_move_to(replace(game, patched_at="now"))
    assert not missing.can_move_to(replace(game, launcher={"routes": []}))
    offline = replace(missing, reason="offline")
    assert offline.can_move_to(game)
    assert not offline.can_move_to(replace(game, drive="DEF"))
