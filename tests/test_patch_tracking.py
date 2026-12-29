"""Identifying patches and the versions they protect independently of today's mount table."""

from pathlib import Path

from deckyscaler.domain import marker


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
