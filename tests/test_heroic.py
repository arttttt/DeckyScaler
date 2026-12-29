"""Heroic discovery through Steam shortcuts and installation records."""

import json
from pathlib import Path

import pytest

from conftest import write
from deckyscaler.domain import heroic, launch_target
from deckyscaler.infrastructure.game_locator import discovery, verified_exe
from test_binary_keyvalues import encode

URL = "heroic://launch?appName=Quail&runner=legendary"


def test_heroic_launch_requires_a_known_client_and_an_unambiguous_store():
    assert heroic.launch(["/opt/Heroic-1.AppImage", "heroic://launch/legendary/Quail"]) == heroic.Launch(False, "Quail")
    assert heroic.launch(["flatpak", "run", heroic.FLATPAK, URL + "&altExe=Alt%2520Game.exe"]) == heroic.Launch(
        True, "Quail", "Alt Game.exe"
    )
    for args in (
        ["heroic", "heroic://launch/Quail"],
        ["heroic", "heroic://launch/gog/Quail"],
        ["heroic", URL.replace("legendary", "gog")],
        ["heroic", URL + "&appName=Other"],
        ["heroic", URL.replace("Quail", "../Quail")],
        ["heroic", URL, URL],
        ["flatpak", "run", "another.app", URL],
        ["external.desktop", URL],
    ):
        assert heroic.launch(args) is None


def test_windows_game_and_launch_override_precedence():
    game = {"executable": "Main.exe"}
    assert heroic.windows_game("Quail", game)
    for invalid in ({"platform": "Mac"}, {"is_dlc": True}, {"app_name": "Other"}, {"needs_verification": True}):
        assert not heroic.windows_game("Quail", game | invalid)
    settings = {"targetExe": "Settings.exe"}
    assert heroic.executable(game, settings, "Launch.exe") == "Launch.exe"
    assert heroic.executable(game, settings, "") == "Settings.exe"
    assert heroic.executable(game, {}, "") == "Main.exe"
    assert heroic.executable({"executable": "/Bin/Game.exe"}, {}, "") == "Bin/Game.exe"
    assert heroic.executable(game, {"targetExe": False}, "") == ""
    assert heroic.executable(game, {"targetExe": []}, "") == ""


def test_game_executable_excludes_store_paths_and_helpers():
    root = Path("/games")
    assert launch_target.game_executable(root, root / "Bin/Game.EXE")
    for path in ("../Game.exe", "/other/Game.exe", "Launcher.exe", "Epic Games/Launcher/Bin/Game.exe", "game.sh",
                 "EpicWebHelper.exe", "Heroic.exe", "CrashReportClient.exe"):
        assert not launch_target.game_executable(root, root / path)


def library(home, flatpak=False):
    root = home / ".var/app" / heroic.FLATPAK / "config" if flatpak else home / ".config"
    folder = home / ("sandbox-game" if flatpak else "native-game")
    write(folder / "Bin/Game.exe", b"")
    game = {"title": "Game", "install_path": str(folder), "executable": "Bin\\Game.exe"}
    write(root / "heroic/legendaryConfig/legendary/installed.json", json.dumps({"Quail": game}).encode())
    return root / "heroic", folder


def shortcut(home, user, exe, options):
    path = home / ".local/share/Steam/userdata" / user / "config/shortcuts.vdf"
    entry = {"AppName": "Renamed", "appid": -1, "Exe": f'"{exe}"', "LaunchOptions": options}
    return write(path, encode({"shortcuts": {"0": entry}}))


def test_shortcuts_keep_profiles_separate_and_never_switch_heroic_instances(home):
    root, native = library(home)
    _, sandbox = library(home, flatpak=True)
    shortcut(home, "11", "/usr/bin/heroic", f'--no-gui --no-sandbox "{URL}"')
    second = shortcut(home, "22", "flatpak", f'run {heroic.FLATPAK} --no-gui "{URL}"')
    appid = "4294967295"
    found = discovery(home, appid=appid)
    assert found.issues
    assert [(Path(c.profile).name, c.appid, c.flatpak, c.install) for c in found.candidates] == [
        ("11", appid, False, str(native.resolve())), ("22", appid, True, str(sandbox.resolve()))
    ]
    second.unlink()
    assert len(discovery(home).candidates) == 2
    manifest = root / "legendaryConfig/legendary/installed.json"
    manifest.write_text("{}")
    assert discovery(home, appid=appid) == launch_target.Discovery(read_instances=(str(root),))
    for data in ("{", "[]", None):
        if data is None:
            manifest.unlink()
        else:
            manifest.write_text(data)
        missing = discovery(home, appid=appid)
        assert missing.issues and not missing.candidates and not missing.read_instances


def test_shortcut_override_and_missing_or_escaping_exe_never_fall_back(home):
    root, folder = library(home)
    alternate = write(folder / "Alternate.exe", b"")
    write(root / "config.json", b'{"defaultSettings":{"targetExe":"Alternate.exe","winePrefix":"~/default"}}')
    write(root / "GamesConfig/Quail.json", b'{"Quail":{"winePrefix":"/wine"}}')
    game, = discovery(home).candidates
    assert game.exe == str(alternate.resolve()) and game.prefix == "/wine"
    shortcut(home, "11", "heroic", URL + "&altExe=Bin%2FGame.exe")
    selected, = discovery(home, appid="4294967295").candidates
    assert selected.exe == str((folder / "Bin/Game.exe").resolve())
    alternate.unlink()
    assert not discovery(home).candidates
    alternate.symlink_to(write(home / "outside.exe", b""))
    assert not discovery(home).candidates
    assert verified_exe(str(folder), str(alternate)) is None
    alias = home / "link"
    alias.symlink_to(folder)
    assert verified_exe(str(alias), str(alias / "Bin/Game.exe")) == (folder / "Bin/Game.exe").resolve()


@pytest.mark.parametrize("options", [URL + ' ; echo secret', 'unclosed"secret'])
def test_unsupported_or_corrupt_shortcuts_do_not_leak_commands_or_expose_other_games(home, options):
    library(home)
    shortcut(home, "11", "heroic", options)
    shortcut(home, "22", "heroic", URL).write_bytes(b"broken")
    found = discovery(home, appid="4294967295")
    assert not found.candidates and found.issues and "secret" not in repr(found)
