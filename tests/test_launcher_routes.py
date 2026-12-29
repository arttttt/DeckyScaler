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
