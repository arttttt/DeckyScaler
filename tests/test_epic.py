"""Classic Epic installations are scoped to a launcher's Wine prefix."""

import json
import sqlite3
from pathlib import Path

import pytest

from conftest import NIGHTLY, STABLE, write
from deckyscaler.application.launch_wrapper import LaunchWrapper, WrapperError
from deckyscaler.application.launcher_games import LauncherGames
from deckyscaler.application.patcher import Patcher
from deckyscaler.domain import epic, lutris
from deckyscaler.infrastructure import processes
from deckyscaler.infrastructure.game_locator import discovery
from test_binary_keyvalues import encode
from test_launch_target import lutris_database
from test_launcher_games import confirmed, heroic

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


def test_dos_process_blocks_preview_and_a_pending_confirmation(home, plugin_home, monkeypatch):
    exe = epic_game(home / ".wine", home / "disk")
    games = LauncherGames(Patcher(home))
    game, = games.list_games()["games"]
    lines = []
    monkeypatch.setattr(processes, "command_lines", lambda: lines)
    proxy = write(exe.parent / "dxgi.dll", b"original")
    patch = {"action": "patch", "id": game["id"], "dllName": "dxgi.dll", "versionId": NIGHTLY}
    for request in (patch, {"action": "unpatch", "directory": str(exe.parent)}):
        lines[:] = [r"wine D:\Other\Bin\Game.exe"]
        preview = games.preview(request)
        assert preview["ok"], preview
        before = proxy.lstat().st_ino, proxy.read_bytes()
        lines[:] = [r"wine D:\Quail\Bin\Game.exe"]
        for result in (games.preview(request), games.confirm(request, preview["token"])):
            assert not result["ok"] and "Close the game" in result["error"]
            assert (proxy.lstat().st_ino, proxy.read_bytes()) == before
        lines.clear()
        confirmed(games, request)
    assert proxy.read_bytes() == b"original"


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


def test_a_custom_command_or_external_helper_cannot_claim_an_epic_launch():
    assert lutris.source("Game.exe", {}) == "lutris"
    assert lutris.source("EpicGamesLauncher.exe", {"args": URL}) == "lutris_epic"
    assert lutris.source("Game.exe", {"args": URL}) is None
    assert lutris.source("EpicGamesLauncher.exe", {"command": "", "args": URL}) is None


def lutris_games(home, prefix):
    client = write(prefix / "drive_c/Epic Games/Launcher/Bin/EpicGamesLauncher.exe", b"")
    data = home / ".var/app/net.lutris.Lutris/data/lutris"
    rows = []
    for game_id, app in enumerate(("Quail", "Other", ""), 1):
        rows.append((game_id, "Shared client", str(client.parent), str(game_id), "wine", 1))
        args = "-opengl -" + URL.replace("Quail", app) if app else "-opengl"
        config = f"game:\n  exe: {client.name}\n  prefix: {prefix}\n  args: {args}\n"
        write(data / f"games/{game_id}.yml", config.encode())
    lutris_database(data, rows)
    return data


def test_lutris_redirects_to_the_exact_epic_game_and_blocks_the_wrapper(home):
    prefix = home / "custom"
    data = lutris_games(home, prefix)
    one = epic_game(prefix, home / "games")
    two = epic_game(prefix, home / "games", "Other")
    epic_game(home / ".wine", home / "elsewhere")
    wrapper = LaunchWrapper(home, {"STEAM_COMPAT_INSTALL_PATH": str(two.parent)})
    for game_id, expected in ((1, [one]), (2, [two]), (3, [two, one])):
        args = f"run net.lutris.Lutris lutris:rungameid/{game_id}"
        entry = {"appid": 42, "Exe": "flatpak", "LaunchOptions": args}
        write(home / ".local/share/Steam/userdata/1/config/shortcuts.vdf", encode({"shortcuts": {"0": entry}}))
        found = discovery(home, appid="42")
        assert [c.exe for c in found.candidates] == list(map(str, expected))
        assert all(c.source == "lutris_epic" and c.flatpak and c.variant == str(game_id) for c in found.candidates)
        with pytest.raises(WrapperError):
            wrapper.locate(["flatpak", *args.split()])
    (data / "games/3.yml").unlink()
    assert not discovery(home, appid="42").candidates


def test_lutris_epic_rejects_conflicting_service_id_or_prefix(home):
    prefix = home / "p1"
    data = lutris_games(home, prefix)
    epic_game(prefix, home / "disk")
    epic_game(home / "p2", home / "other")
    db = sqlite3.connect(data / "pga.db")
    with db:
        db.execute("ALTER TABLE games ADD COLUMN service")
        db.execute("ALTER TABLE games ADD COLUMN service_id")
        db.execute("UPDATE games SET service = 'egs', service_id = 'Other' WHERE id = 1")
    db.close()
    entry = {"appid": 42, "Exe": "flatpak", "LaunchOptions": "run net.lutris.Lutris lutris:rungameid/1"}
    write(home / ".local/share/Steam/userdata/1/config/shortcuts.vdf", encode({"shortcuts": {"0": entry}}))
    assert not discovery(home, appid="42").candidates
    config = data / "games/1.yml"
    config.write_text(config.read_text().replace("Quail", "Other").replace(str(prefix), str(home / "p2")))
    epic_game(home / "p2", home / "other", "Other")
    assert not discovery(home, appid="42").candidates


def test_three_launchers_share_a_patch_and_recheck_the_lutris_target(home, plugin_home):
    prefix = home / ".wine"
    data = lutris_games(home, prefix)
    exe = epic_game(prefix, home / "disk")
    other = epic_game(prefix, home / "disk", "Other")
    heroic(home, exe.parent, "Quail")
    games = LauncherGames(Patcher(home))
    choices = {c["source"]: c for c in games.list_games()["games"]
               if c["exe"] == str(exe) and c["variant"] in ("", "1")}
    assert set(choices) == {"epic", "heroic", "lutris_epic"}
    confirmed(games, {"action": "patch", "id": choices["heroic"]["id"], "dllName": "dxgi.dll", "versionId": NIGHTLY})
    confirmed(games, {"action": "bind", "id": choices["epic"]["id"]})
    bind = {"action": "bind", "id": choices["lutris_epic"]["id"]}
    assert not games.preview({**bind, "versionId": STABLE})["ok"]
    token = games.preview(bind)["token"]
    config = data / "games/1.yml"
    original = config.read_text()
    config.write_text(original.replace("Quail", "Other"))
    assert not games.confirm(bind, token)["ok"]
    config.write_text(original)
    confirmed(games, bind)
    patch, = games.list_games()["patches"]
    assert len(patch["routes"]) == 3
    directory = str(exe.parent)
    assert len(games.preview({"action": "unpatch", "directory": directory})["routes"]) == 3
    confirmed(games, {**bind, "action": "unbind", "directory": directory})
    assert (exe.parent / "dxgi.dll").is_symlink()
    confirmed(games, {"action": "unpatch", "directory": directory})
    assert list(other.parent.iterdir()) == [other]
