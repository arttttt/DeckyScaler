"""Classic Epic installations are scoped to a launcher's Wine prefix."""

import json
from pathlib import Path

import pytest

from conftest import write
from deckyscaler.domain import epic
from deckyscaler.infrastructure.game_locator import discovery
from test_binary_keyvalues import encode

MANIFESTS = "drive_c/ProgramData/Epic/EpicGamesLauncher/Data/Manifests"
URL = "com.epicgames.launcher://apps/ns%3Aitem%3AQuail?action=launch&silent=true"
BASE = {
    "AppName": "Quail", "CatalogNamespace": "ns", "CatalogItemId": "item", "MainGameAppName": "Quail",
    "AppCategories": ["public", "games", "applications"], "LaunchExecutable": "Bin\\Game.exe",
    "InstallLocation": "D:\\Quail", "bIsIncompleteInstall": False, "bNeedsValidation": False,
}


def test_only_exact_launch_ids_match_and_non_launch_actions_are_rejected():
    selected = epic.launch_id(["-opengl", "-" + URL, "-AUTH_PASSWORD=secret"])
    assert selected == ("ns", "item", "Quail")
    assert epic.matches(BASE, selected)
    for key in ("CatalogNamespace", "CatalogItemId", "AppName"):
        assert not epic.matches(BASE | {key: "different"}, selected)
    assert epic.launch_id([URL.replace("ns%3Aitem%3A", "")]) == ("Quail",)
    assert epic.launch_id([]) == ()
    for args in ([URL, URL], [URL.replace("=launch", "=install")], [URL + "&action=install"],
                 [URL.replace("apps/", "store/")], [URL.replace("ns%3Aitem%3A", "D%3A%5C")]):
        with pytest.raises(ValueError):
            epic.launch_id(args)


def test_only_completed_base_games_on_local_drives_are_eligible():
    assert epic.installed_game(BASE)
    for invalid in (
        {"bIsIncompleteInstall": True}, {"bNeedsValidation": True}, {"bIsExecutable": False},
        {"MainGameAppName": "Another"}, {"AppCategories": ["tools"]}, {"HostInstallationGuid": "Base"},
        {"TechnicalType": "TOOL"}, {"bIsApplication": False},
    ):
        assert not epic.installed_game(BASE | invalid)
    assert epic.location("D:\\Game Folder\\Install") == ("d:", ("Game Folder", "Install"))
    for path in ("D:folder", "folder", "D:\\..\\game", "\\\\network\\share\\app", "C:\\"):
        with pytest.raises(ValueError):
            epic.location(path)


def epic_game(prefix: Path, drive: Path, app="Quail"):
    manifest = BASE | {"AppName": app, "MainGameAppName": app, "InstallLocation": f"D:\\{app}"}
    write(prefix / MANIFESTS / f"{app}.item", json.dumps(manifest).encode("utf-8-sig"))
    device = prefix / "dosdevices/d:"
    device.parent.mkdir(parents=True, exist_ok=True)
    if not device.is_symlink():
        device.symlink_to(drive)
    return write(drive / app / "Bin/Game.exe", b"").resolve()


def test_explicit_and_known_prefixes_resolve_only_their_own_drives(home):
    wine = home / ".wine"
    compat = home / ".local/share/Steam/steamapps/compatdata/7"
    native = epic_game(wine, home / "disk1")
    proton = epic_game(compat / "pfx", home / "disk2")
    assert {c.exe for c in discovery(home).candidates} == {str(native), str(proton)}
    game, = discovery(home, prefix=str(compat)).candidates
    assert game.exe == str(proton) and game.prefix == str((compat / "pfx").resolve())
    drive = wine / "dosdevices/d:"
    drive.unlink()
    assert not discovery(home, prefix=str(wine)).candidates
    drive.symlink_to(home / "disk2")
    shared = discovery(home).candidates
    assert len({c.prefix for c in shared}) == 2 and {c.exe for c in shared} == {str(proton)}
    proton.unlink()
    assert not discovery(home).candidates
    assert native.is_file()


def test_shortcut_distinguishes_store_launch_and_install_without_persisting_arguments(home):
    prefix = home / "custom"
    client = write(prefix / "drive_c/Epic Games/Launcher/Bin/EpicGamesLauncher.exe", b"")
    selected = epic_game(prefix, home / "games")
    epic_game(prefix, home / "games", "Other")
    entry = {"appid": 42, "Exe": f'"{client}"'}
    for uri, count in (("", 2), (URL, 1), (URL.replace("ns%3A", "other%3A"), 0),
                       (URL.replace("=launch", "=install"), 0)):
        entry["LaunchOptions"] = f"-AUTH_PASSWORD=secret {uri}"
        write(home / ".local/share/Steam/userdata/1/config/shortcuts.vdf", encode({"shortcuts": {"0": entry}}))
        found = discovery(home, appid="42")
        assert len(found.candidates) == count and "secret" not in repr(found)
        if count == 1:
            assert found.candidates[0].exe == str(selected)
        else:
            assert found.issues
    assert list(client.parent.iterdir()) == [client]


def test_preview_corrupt_manifests_and_missing_prefix_leave_external_game_alone(home):
    prefix = home / "custom"
    exe = epic_game(prefix, home / "games")
    write(prefix / MANIFESTS / "broken.item", b"{")
    result = discovery(home, prefix=str(prefix))
    assert len(result.candidates) == 1 and result.issues
    write(prefix / "drive_c/users/deck/AppData/Local/com.epicgames.eglv2/installations.jsonl", b"{")
    assert not discovery(home, prefix=str(prefix)).candidates
    prefix.rename(home / "gone")
    assert not discovery(home, prefix=str(prefix)).read_instances
    assert exe.is_file()
