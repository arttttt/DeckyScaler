"""Launcher changes against real files and a disposable Heroic library."""

import json
import shutil

import pytest

from conftest import NIGHTLY, STABLE, run, write
from deckyscaler.application.launcher_games import LauncherGames, check_launcher
from deckyscaler.application.patcher import Patcher
from deckyscaler.domain import bundle, launcher_routes as routes
from deckyscaler.infrastructure import files, game_locator


def heroic(home, directory, game_id="A"):
    path = home / ".config/heroic/legendaryConfig/legendary/installed.json"
    game = {"install_path": str(directory), "executable": "Game.exe", "title": "Game"}
    return write(path, json.dumps({game_id: game}).encode())


def test_bulk_changes_check_the_actual_exe_and_game_even_after_the_shortcut_disappears(home, game_dir):
    source = heroic(home, game_dir)
    game, = game_locator.discovery(home).candidates
    exe = game_dir / "Game.exe"
    details = {"launcher": routes.launcher((routes.Route(game, files.sha256(exe)),))}
    source.unlink()
    check_launcher(home, game_dir, details)
    heroic(home, game_dir, "B")
    with pytest.raises(OSError, match="Another game"):
        check_launcher(home, game_dir, details)
    heroic(home, game_dir)
    exe.write_bytes(b"replacement")
    with pytest.raises(OSError, match="changed"):
        check_launcher(home, game_dir, details)
    exe.unlink()
    with pytest.raises(OSError, match="location"):
        check_launcher(home, game_dir, details)


@pytest.fixture
def games(home, plugin_home, game_dir):
    heroic(home, game_dir)
    return LauncherGames(Patcher(home))


def selection(games):
    game, = games.list_games()["games"]
    return {"action": "patch", "id": game["id"], "dllName": "dxgi.dll", "versionId": NIGHTLY}


def confirmed(games, request):
    preview = games.preview(request)
    assert preview["ok"], preview
    result = games.confirm(request, preview["token"])
    assert result == {"ok": True}, result
    return preview


def test_preview_is_bound_to_the_exe_plan_and_existing_files(games, game_dir):
    proxy = write(game_dir / "dxgi.dll", b"original")
    request = selection(games)
    preview = games.preview(request)
    assert preview["ok"], preview
    assert preview["exe"] == str(game_dir / "Game.exe")
    assert {"dxgi.dll", "dxgi.dll.b"} <= set(preview["files"])
    token = preview["token"]
    assert not games.confirm({**request, "versionId": STABLE}, token)["ok"]
    proxy.write_bytes(b"updated")
    assert not games.confirm(request, token)["ok"]
    proxy.write_bytes(b"original")
    (game_dir / "Game.exe").write_bytes(b"new")
    assert not games.confirm(request, token)["ok"]
    assert not (game_dir / bundle.MARKER_FILENAME).exists()
    assert proxy.read_bytes() == b"original"


def test_selected_exe_must_stay_inside_install_and_cannot_follow_a_redirect(games, game_dir):
    request = {**selection(games), "exe": str(game_dir / "chosen.exe")}
    choice = game_dir / "chosen.exe"
    choice.symlink_to(game_dir / "Game.exe")
    preview = games.preview(request)
    assert preview["ok"], preview
    choice.unlink()
    choice.symlink_to(write(game_dir.parent / "Other.exe", b"outside"))
    assert not games.confirm(request, preview["token"])["ok"]
    assert not games.preview(request)["ok"]
    assert not (game_dir.parent / bundle.MARKER_FILENAME).exists()


def test_a_second_exe_shares_the_backup_and_unlinking_never_removes_the_patch(games, game_dir):
    proxy = write(game_dir / "dxgi.dll", b"original")
    request = selection(games)
    confirmed(games, request)
    marker = game_dir / bundle.MARKER_FILENAME
    assert files.read_json(marker)["appid"] == ""
    backup = game_dir / "dxgi.dll.b"
    inode = backup.stat().st_ino
    alternate = write(game_dir / "DX12.exe", b"alternative")
    bind = {"action": "bind", "id": request["id"], "exe": str(alternate)}
    assert not games.preview({**bind, "versionId": STABLE})["ok"]
    assert not games.preview(request)["ok"]
    assert confirmed(games, bind)["files"] == [bundle.MARKER_FILENAME]
    patch, = games.list_games()["patches"]
    assert len(patch["routes"]) == 2
    unlink = {"action": "unbind", "directory": str(game_dir), "id": request["id"]}
    (game_dir / "Game.exe").unlink()
    assert games.list_games()["patches"][0]["actions"] == ["unbind"]
    assert len(confirmed(games, unlink)["routes"]) == 2
    assert backup.stat().st_ino == inode
    assert proxy.is_symlink()
    assert not games.preview(unlink)["ok"]
    confirmed(games, {"action": "unpatch", "directory": str(game_dir)})
    assert proxy.read_bytes() == b"original"
    assert not marker.exists()


def test_rpc_keeps_launcher_patches_separate_from_steam_and_manual_ownership(plugin, plugin_home, home, game_dir):
    heroic(home, game_dir)
    game, = run(plugin.list_launcher_games("", ""))["games"]
    request = {"action": "patch", "id": game["id"], "exe": game["exe"], "dllName": "dxgi.dll", "versionId": NIGHTLY}
    preview = run(plugin.preview_launcher_action(request))
    assert preview["ok"] and preview["override"] == "dxgi=n,b"
    assert not run(plugin.confirm_launcher_action(request, ""))["ok"]
    assert run(plugin.confirm_launcher_action(request, preview["token"])) == {"ok": True}
    assert run(plugin.manual_patch_directory(str(game_dir)))["status"] == "error"
    assert run(plugin.manual_unpatch_directory(str(game_dir)))["status"] == "error"
    assert not run(plugin.preview_launcher_action({"action": "bind", "directory": str(game_dir)}))["ok"]
    patch, = run(plugin.list_launcher_games())["patches"]
    assert patch["routes"][0]["id"] == game["id"]
    assert files.read_json(game_dir / bundle.MARKER_FILENAME)["appid"] == ""


def test_a_failed_index_update_recovers_the_published_routes_on_restart(games, game_dir, monkeypatch):
    request = selection(games)
    confirmed(games, request)
    alternate = write(game_dir / "Other.exe", b"alternate")
    bind = {"action": "bind", "id": request["id"], "exe": str(alternate)}
    preview = games.preview(bind)

    def full(*args, **kwargs):
        raise OSError("Index volume full")

    monkeypatch.setattr(games.registry, "remember", full)
    assert games.confirm(bind, preview["token"]) == {"ok": False, "error": "Index volume full"}
    restarted = LauncherGames(Patcher(games.home))
    patch, = restarted.list_games()["patches"]
    assert len(patch["routes"]) == 2
    assert restarted.preview({"action": "unpatch", "directory": str(game_dir)})["ok"]


def test_removing_the_game_does_not_restore_a_deleted_dll_or_erase_user_files(games, game_dir):
    proxy = write(game_dir / "dxgi.dll", b"original")
    confirmed(games, selection(games))
    proxy.unlink()
    (game_dir / "Game.exe").unlink()
    ini = write(game_dir / "OptiScaler.ini", b"edited settings")
    custom = write(game_dir / "OptiScaler/notes", b"notes")
    patch, = games.list_games()["patches"]
    assert patch["actions"] == ["cleanup"]
    request = {"action": "cleanup", "directory": str(game_dir)}
    preview = games.preview(request)
    assert preview["ok"], preview
    custom_before = custom.read_bytes()
    write(game_dir / "Game.exe", b"reinstalled")
    assert not games.confirm(request, preview["token"])["ok"]
    (game_dir / "Game.exe").unlink()
    ini.write_bytes(b"edited again")
    assert not games.confirm(request, preview["token"])["ok"]
    confirmed(games, request)
    assert ini.read_bytes() == b"edited again"
    assert custom.read_bytes() == custom_before
    assert (game_dir / "dxgi.dll.b").read_bytes() == b"original"
    assert not proxy.exists()
    assert not games.registry.rows()


def test_only_a_confirmed_move_replaces_the_old_location_and_a_copy_keeps_both(games, home, game_dir):
    confirmed(games, selection(games))
    moved = game_dir.rename(game_dir.with_name("Moved"))
    heroic(home, moved)
    new = next(p for p in games.list_games()["patches"] if p["state"] == "moved")
    assert new["previous"] == str(game_dir)
    assert games.registry.rows()[0]["directory"] == str(game_dir)
    confirmed(games, {"action": "relink", "previous": str(game_dir), "directory": str(moved)})
    patch, = games.list_games()["patches"]
    assert patch["routes"][0]["exe"] == str(moved / "Game.exe")
    shutil.copytree(moved, game_dir, symlinks=True)
    heroic(home, game_dir)
    assert not games.preview({"action": "relink", "previous": str(moved), "directory": str(game_dir)})["ok"]
    confirmed(games, {"action": "recover", "directory": str(game_dir)})
    assert len(games.registry.rows()) == 2
    confirmed(games, {"action": "unpatch", "directory": str(game_dir)})
    assert games.registry.games_using(NIGHTLY).patched
    assert (moved / "dxgi.dll").is_symlink()


def test_a_lost_index_is_recovered_only_by_confirmation_and_links_alone_never_authorize_deletion(games, game_dir, plugin_home):
    confirmed(games, selection(games))
    index = plugin_home / "patched.json"
    index.unlink()
    assert games.list_games()["patches"][0]["actions"] == ["recover"]
    assert not index.exists()
    request = {"action": "recover", "directory": str(game_dir)}
    confirmed(games, request)
    assert games.registry.games_using(NIGHTLY).patched
    index.unlink()
    (game_dir / bundle.MARKER_FILENAME).unlink()
    assert any("dxgi.dll" in line for line in confirmed(games, request)["files"])
    assert games.registry.games_using(NIGHTLY).unresolved
    assert not games.preview({"action": "unpatch", "directory": str(game_dir)})["ok"]
    assert (game_dir / "dxgi.dll").is_symlink()


def test_reviewing_an_alternate_exe_directory_protects_its_version_without_registering_it(games, game_dir, plugin_home):
    exe = write(game_dir / "Bin/DX12.exe", b"alternate")
    confirmed(games, {**selection(games), "exe": str(exe)})
    folder = game_dir.rename(game_dir.with_name("Moved")) / "Bin"
    index = plugin_home / "patched.json"
    index.unlink()
    request = {"action": "recover", "directory": str(folder)}
    assert games.preview(request)["ok"]
    assert Patcher(games.home).games_using(NIGHTLY).unresolved
    assert not index.exists()


def test_forgetting_a_missing_folder_requires_that_it_is_still_gone(games, game_dir):
    confirmed(games, selection(games))
    moved = game_dir.rename(game_dir.with_name("Elsewhere"))
    request = {"action": "forget", "directory": str(game_dir)}
    preview = games.preview(request)
    assert preview["ok"]
    moved.rename(game_dir)
    assert not games.confirm(request, preview["token"])["ok"]
    assert games.registry.games_using(NIGHTLY).patched
    game_dir.rename(moved)
    confirmed(games, request)
    assert not games.registry.rows()
    assert (moved / "dxgi.dll").is_symlink()


def test_updated_exe_needs_a_new_confirmed_bind_and_a_replaced_game_blocks_changes(games, home, game_dir):
    request = selection(games)
    confirmed(games, request)
    (game_dir / "Game.exe").write_bytes(b"latest")
    remove = {"action": "unpatch", "directory": str(game_dir)}
    assert not games.preview(remove)["ok"]
    confirmed(games, {"action": "bind", "id": request["id"]})
    preview = games.preview(remove)
    assert preview["ok"]
    heroic(home, game_dir, "B")
    assert not games.confirm(remove, preview["token"])["ok"]
    assert not games.preview({"action": "bind", "id": selection(games)["id"]})["ok"]
    assert (game_dir / "dxgi.dll").is_symlink()


def test_interrupted_patches_can_be_removed_and_a_missing_marker_can_finish_an_interrupted_removal(games, game_dir):
    confirmed(games, selection(games))
    path = game_dir / bundle.MARKER_FILENAME
    files.replace_json(path, {**files.read_json(path), "complete": False})
    assert games.list_games()["patches"][0]["actions"] == ["unpatch"]
    games.registry.begin_unpatch(game_dir)
    path.unlink()
    request = {"action": "recover", "directory": str(game_dir)}
    links = games.preview(request)
    assert links["ok"] and links["files"]
    for link in game_dir.rglob("*"):
        if link.is_symlink():
            link.unlink()
    assert not games.confirm(request, links["token"])["ok"]
    assert not confirmed(games, request)["files"]
    assert not games.registry.rows()
