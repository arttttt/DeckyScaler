"""Binding another launch to an existing patch changes only the launch record."""

from dataclasses import replace

import pytest

from deckyscaler.domain import launcher_routes as routes
from deckyscaler.domain.launch_target import Candidate, Discovery
from deckyscaler.domain.patch_plan import PlanError


GAME = Candidate("heroic", "/local", "A", "A", "/games/A", "/games/A/Game.exe", profile="1", appid="12")
FIRST = routes.Route(GAME, "1" * 64)
PATCH = {"dll_name": "dxgi.dll", "optiscaler_version": "v1", "launcher": routes.launcher((FIRST,))}


def test_renamed_shortcut_keeps_its_target_but_profile_instance_variant_and_exe_are_distinct():
    selected = routes.candidate_id(GAME)
    assert routes.candidate_id(replace(GAME, name="New")) == selected
    recreated = replace(FIRST, game=replace(GAME, appid="34"))
    assert routes.bind((FIRST,), recreated, PATCH, "", "") == (recreated,)
    for fields in ({"profile": "2"}, {"instance": "/other"}, {"variant": "DX12"},
                   {"exe": "/games/A/Other.exe"}, {"prefix": "/wine"}):
        second = replace(FIRST, game=replace(GAME, **fields))
        shared = routes.bind((FIRST,), second, PATCH, "dxgi.dll", "v1")
        assert routes.read_routes(routes.launcher(shared)) == (FIRST, second)
        assert routes.unbind(shared, selected) == (second,)
    with pytest.raises(PlanError):
        routes.unbind((FIRST,), selected)


def test_different_patch_requirements_or_folders_cannot_share_a_record():
    for dll, version in (("other.dll", ""), ("", "v2")):
        with pytest.raises(PlanError):
            routes.bind((FIRST,), FIRST, PATCH, dll, version)
    outside = replace(FIRST, game=replace(GAME, exe="/games/A/bin/Game.exe"))
    with pytest.raises(PlanError):
        routes.bind((FIRST,), outside, PATCH, "", "")
    with pytest.raises(PlanError):
        routes.read_routes(routes.launcher((FIRST, outside)))


def test_owner_checks_never_drop_unreadable_routes_or_claim_an_existing_patch():
    assert routes.owned_routes(PATCH) == (FIRST,)
    for details in ({}, {**PATCH, "appid": "2"}, {**PATCH, "through": "wrapper"},
                    {"launcher": {"routes": [*PATCH["launcher"]["routes"], {}]}}):
        with pytest.raises(PlanError):
            routes.owned_routes(details)


def test_another_game_at_the_same_path_is_not_an_unavailable_source():
    assert routes.source_state(FIRST, Discovery()) == "unavailable"
    assert routes.source_state(FIRST, Discovery(read_instances=("/local",))) == "unlisted"
    assert routes.source_state(FIRST, Discovery((replace(GAME, game_id="B"),))) == "conflict"
    assert routes.source_state(FIRST, Discovery((GAME,))) == "ready"


def test_shortcut_filter_keeps_the_old_folder_when_the_id_or_installation_changes():
    moved = replace(GAME, install="/new", exe="/new/Game.exe", appid="13")
    assert routes.relevant("13", (moved,), (FIRST,))
    assert routes.relevant("12", (), (FIRST,))
    assert routes.relevant("13", (replace(GAME, source="lutris"),), (FIRST,))
    assert not routes.relevant("13", (replace(moved, instance="/other"),), (FIRST,))


def test_a_new_launch_cannot_start_a_shared_repatch():
    request = {"action": "patch"}
    assert routes.for_action(request, FIRST, None) == (FIRST,)
    assert routes.for_action(request, None, PATCH) == (FIRST,)
    assert routes.for_action({"action": "bind"}, FIRST, PATCH) == (FIRST,)
    with pytest.raises(PlanError, match="already patched"):
        routes.for_action(request, FIRST, PATCH)
    with pytest.raises(PlanError):
        routes.for_action(request, None, None)


def test_refreshing_the_same_shared_binary_covers_other_profiles_but_never_a_new_owner():
    second = replace(FIRST, game=replace(GAME, profile="2"))
    updated = replace(FIRST, sha256="2" * 64)
    shared = routes.bind((FIRST, second), updated, PATCH, "", "")
    assert [route.sha256 for route in shared] == [updated.sha256, updated.sha256]
    different = replace(updated, game=replace(GAME, game_id="B"))
    assert routes.bind((FIRST,), different, PATCH, "", "") == (FIRST, different)


def test_unknown_proxy_or_a_version_outside_the_library_never_produces_launch_guidance():
    assert routes.patch_options("strange.dll", "../outside") == ("", "")
    details = {**PATCH, "format": 2, "placed": [], "backups": [], "created_dirs": [], "target_dir": "/games/A"}
    assert routes.recorded_patch(details, (FIRST,))
    for fields in ({"target_dir": "/other"}, {"dll_name": []}, {"optiscaler_version": "../v1"}):
        with pytest.raises(PlanError):
            routes.recorded_patch({**details, **fields}, (FIRST,))
