"""Which games use a library version: the index of patched directories follows their markers (integration)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from conftest import NIGHTLY, REPO_ROOT, STABLE, make_game_dir, run
from deckyscaler.application.patch_registry import PatchRegistry
from deckyscaler.infrastructure import game_directory
from deckyscaler.infrastructure.patch_index import Indexed, PatchIndex


def using(plugin, version_id: str) -> list[str]:
    """The patched games and directories the plugin lists with a version."""
    return [g["name"] for g in run(plugin.patched_games())["games"] if g["version_id"] == version_id]


def forget(plugin, directory: str) -> dict:
    request = {"action": "forget", "directory": directory}
    preview = run(plugin.preview_launcher_action(request))
    return run(plugin.confirm_launcher_action(request, preview["token"])) if preview["ok"] else preview


_ADD_FROM_A_PROCESS = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from deckyscaler.infrastructure.patch_index import Indexed, PatchIndex
for n in range(int(sys.argv[3]), int(sys.argv[3]) + 100):
    PatchIndex(Path(sys.argv[2])).add(Path(f"/games/{n}"), f"Game {n}")
"""


def test_games_using_a_version_follow_patching_repatching_and_unpatching(plugin, plugin_home, steam_library, tmp_path):
    steam_library.add_game("1234", "Test Game")
    manual = make_game_dir(tmp_path / "games" / "Manual")

    run(plugin.patch_game("1234", "dxgi.dll", "", STABLE))
    run(plugin.manual_patch_directory(str(manual), "dxgi.dll", STABLE))
    assert sorted(using(plugin, STABLE)) == sorted([str(manual), "Test Game"])

    run(plugin.patch_game("1234", "dxgi.dll", "", NIGHTLY))
    assert using(plugin, STABLE) == [str(manual)]
    assert using(plugin, NIGHTLY) == ["Test Game"]

    run(plugin.manual_unpatch_directory(str(manual)))
    run(plugin.unpatch_game("1234"))
    assert using(plugin, STABLE) == []
    assert using(plugin, NIGHTLY) == []
    assert json.loads((plugin_home / "patched.json").read_text()) == {}  # the index does not grow with old patches


def test_losing_the_marker_does_not_release_a_live_link(plugin, plugin_home, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Game")
    run(plugin.manual_patch_directory(str(game), "dxgi.dll", STABLE))

    (game / "DECKYSCALER_PATCH").unlink()  # e.g. the user deleted the game's files

    assert using(plugin, STABLE) == []
    assert not forget(plugin, str(game))["ok"]
    assert run(plugin.library_remove(STABLE))["status"] == "error"
    assert (game / "dxgi.dll").is_file()


CARD, OTHER_CARD = "a1b2c3d4-0000-4000-8000-000000000001", "ffffffff-0000-4000-8000-000000000002"


def test_a_game_on_a_card_taken_out_stays_indexed_and_keeps_its_version(plugin, plugin_home, media):
    card = media.put_in("SD", CARD)
    game = make_game_dir(card / "Games" / "Card Game")
    run(plugin.manual_patch_directory(str(game), "dxgi.dll", STABLE))
    indexed = lambda: json.loads((plugin_home / "patched.json").read_text())  # noqa: E731
    assert indexed()[str(game)]["drive"] == CARD

    media.take_out(card)

    assert using(plugin, STABLE) == []  # its patch can't be read
    assert str(game) in indexed()
    refused = run(plugin.library_remove(STABLE))
    assert refused == {
        "status": "error",
        "message": (
            f"{game} is on a drive that isn't mounted and may be patched with {STABLE}. "
            "Put the drive back in, or forget it on the Games page."
        ),
    }
    away, = run(plugin.patched_games())["away"]
    assert (away["directory"], away["name"], away["reason"]) == (str(game), str(game), "offline")
    assert away["forgettable"] and away["versions"] == [STABLE]
    # What reaches every patched game says which it can't reach.
    assert run(plugin.set_setting("global", "FSR", "Fsr4Model", "1"))["away"] == [str(game)]
    assert run(plugin.user_libraries_apply())["away"] == [str(game)]
    assert run(plugin.library_remove(NIGHTLY))["status"] == "success"

    media.put_in("SD", CARD)  # back in
    assert using(plugin, STABLE) == [str(game)]

    shutil.rmtree(game)  # deleted from the card while it is in
    assert using(plugin, STABLE) == []
    assert run(plugin.library_remove(STABLE))["status"] == "error"  # indistinguishable from a move
    assert forget(plugin, str(game))["ok"]
    assert str(game) not in indexed()


def test_another_card_with_the_same_label_doesnt_make_a_game_on_the_first_one_gone(plugin, plugin_home, media):
    card = media.put_in("SD", CARD)
    game = make_game_dir(card / "Games" / "Card Game")
    run(plugin.manual_patch_directory(str(game), "dxgi.dll", STABLE))
    original = (game / "DECKYSCALER_PATCH").read_text()
    media.take_out(card)

    other = media.put_in("SD", OTHER_CARD)
    make_game_dir(game)
    (game / "DECKYSCALER_PATCH").write_text(original.replace(STABLE, NIGHTLY))

    assert using(plugin, NIGHTLY) == []
    away, = run(plugin.patched_games())["away"]
    assert (away["directory"], away["drive"], away["reason"]) == (str(game), CARD, "different_drive")
    assert run(plugin.manual_patch_directory(str(game), "dxgi.dll", NIGHTLY))["status"] == "error"
    assert run(plugin.library_remove(STABLE))["status"] == "error"
    media.take_out(other)
    media.put_in("SD", CARD)
    assert using(plugin, STABLE) == [str(game)]


def test_a_game_indexed_before_drives_were_kept_gets_its_drive_once_seen(plugin, plugin_home, media):
    card = media.put_in("SD", CARD)
    game = make_game_dir(card / "Games" / "Card Game")
    run(plugin.manual_patch_directory(str(game), "dxgi.dll", STABLE))
    (plugin_home / "patched.json").write_text(json.dumps({str(game): "Card Game"}))  # as an older build wrote it

    assert using(plugin, STABLE) == ["Card Game"]

    entry = PatchIndex(plugin_home / "patched.json").entries()[str(game)]
    assert (entry.name, entry.drive, entry.versions) == ("Card Game", CARD, (STABLE,))


def test_rebinding_a_remounted_card_requires_the_same_drive_and_directory(plugin, plugin_home, media):
    card = media.put_in("SD", CARD)
    old = make_game_dir(card / "Game")
    run(plugin.manual_patch_directory(str(old), "dxgi.dll", STABLE))
    media.take_out(card)
    moved = media.put_in("Renamed", CARD) / "Game"
    registry = PatchRegistry(plugin_home / "patched.json")
    assert registry.can_relink(moved, old)
    assert registry.recover(moved, old)["status"] == "success"
    assert using(plugin, STABLE) == [str(moved)]


def test_a_game_on_a_card_that_wont_be_back_is_forgotten_and_its_version_can_go(plugin, plugin_home, tmp_path, media):
    here = make_game_dir(tmp_path / "games" / "Here")
    run(plugin.manual_patch_directory(str(here), "dxgi.dll", NIGHTLY))
    away = str(media.base / "deck" / "SD" / "Games" / "Card Game")  # nothing mounted: the card is out
    (plugin_home / "patched.json").write_text(json.dumps({**json.loads((plugin_home / "patched.json").read_text()), away: "Card Game"}))

    assert not forget(plugin, str(here))["ok"]
    assert forget(plugin, away)["ok"]

    assert run(plugin.patched_games())["away"] == []
    assert using(plugin, NIGHTLY) == [str(here)]  # the game that is there stays
    assert run(plugin.library_remove(STABLE))["status"] == "success"


def test_an_interrupted_patch_still_counts_as_using_its_version(plugin, plugin_home, tmp_path, monkeypatch):
    game = make_game_dir(tmp_path / "games" / "Game")

    def crash(operations, directory, source):
        raise OSError("device went to sleep")

    monkeypatch.setattr(game_directory, "execute", crash)
    assert run(plugin.manual_patch_directory(str(game), "dxgi.dll", STABLE))["status"] == "error"

    assert using(plugin, STABLE) == [str(game)]


@pytest.mark.parametrize("corrupt", [False, True])
def test_an_unreadable_index_stops_changes_before_the_first_file(plugin, plugin_home, tmp_path, corrupt):
    game = make_game_dir(tmp_path / "games" / "Game")
    path = plugin_home / "patched.json"
    if corrupt:
        path.write_text('{"game":')
    else:
        path.mkdir()

    result = run(plugin.manual_patch_directory(str(game), "dxgi.dll", STABLE))
    assert result["status"] == "error" and "patched.json" in result["message"]
    assert list(game.iterdir()) == [game / "Game.exe"]
    assert run(plugin.library_remove(STABLE))["status"] == "error"
    if corrupt:
        assert path.read_text() == '{"game":'


def test_recovering_a_move_retains_both_physical_copies_until_each_is_removed(plugin, plugin_home, game_dir):
    registry = PatchRegistry(plugin_home / "patched.json")
    run(plugin.manual_patch_directory(str(game_dir), "dxgi.dll", STABLE))
    moved = game_dir.rename(game_dir.with_name("Moved"))
    assert run(plugin.library_remove(STABLE))["status"] == "error"
    assert registry.recover(moved, game_dir)["status"] == "success"
    alias = moved.with_name("Alias")
    alias.symlink_to(moved)
    assert registry.recover(alias)["status"] == "success"
    assert using(plugin, STABLE) == [str(moved)]

    copy = shutil.copytree(moved, moved.with_name("Copy"), symlinks=True)
    assert registry.recover(copy, moved)["status"] == "error"
    assert registry.recover(copy)["status"] == "success"
    assert sorted(using(plugin, STABLE)) == [str(copy), str(moved)]
    assert run(plugin.manual_unpatch_directory(str(moved)))["status"] == "success"
    assert run(plugin.library_remove(STABLE))["status"] == "error"
    assert (copy / "dxgi.dll").is_file()


def test_recovering_a_lost_index_and_an_interrupted_replacement(plugin, plugin_home, game_dir):
    run(plugin.manual_patch_directory(str(game_dir), "dxgi.dll", STABLE))
    index = plugin_home / "patched.json"
    index.unlink()
    registry = PatchRegistry(index)
    assert registry.recover(game_dir)["status"] == "success"
    details = json.loads((game_dir / "DECKYSCALER_PATCH").read_text())
    registry.begin(game_dir, details, NIGHTLY, "next")
    # Even seeing the previous complete marker through an unrelated listing must not release either version.
    for version in (STABLE, NIGHTLY):
        assert registry.games_using(version).patched == (str(game_dir),)


def test_interruption_after_publishing_the_new_marker_is_recoverable(plugin, plugin_home, game_dir, monkeypatch):
    run(plugin.manual_patch_directory(str(game_dir), "dxgi.dll", STABLE))

    def interrupt(*args, **kwargs):
        raise OSError("interrupted indexing")

    monkeypatch.setattr(PatchRegistry, "remember", interrupt)
    assert run(plugin.manual_patch_directory(str(game_dir), "dxgi.dll", NIGHTLY))["status"] == "error"
    registry = PatchRegistry(plugin_home / "patched.json")
    row, = registry.rows()
    assert row["reason"] is None
    assert row["versions"] == [STABLE, NIGHTLY]
    assert registry.recover(game_dir)["status"] == "success"
    assert run(plugin.manual_unpatch_directory(str(game_dir)))["status"] == "success"


def test_a_conflicting_marker_blocks_removal_of_both_versions(plugin, plugin_home, game_dir):
    run(plugin.manual_patch_directory(str(game_dir), "dxgi.dll", STABLE))
    marker = game_dir / "DECKYSCALER_PATCH"
    marker.write_text(marker.read_text().replace(STABLE, NIGHTLY))
    registry = PatchRegistry(plugin_home / "patched.json")
    assert registry.unavailable()[0]["reason"] == "changed"
    for version in (STABLE, NIGHTLY):
        assert run(plugin.library_remove(version))["status"] == "error"
    with pytest.raises(OSError):
        registry.check(game_dir)


@pytest.mark.parametrize("removing", [False, True])
def test_finishing_a_stopped_operation_rechecks_for_live_links(plugin, plugin_home, game_dir, monkeypatch, removing):
    registry = PatchRegistry(plugin_home / "patched.json")
    if removing:
        run(plugin.manual_patch_directory(str(game_dir), "dxgi.dll", STABLE))

        def interrupted(*args):
            raise OSError("interrupted")

        monkeypatch.setattr(PatchRegistry, "remove", interrupted)
        assert run(plugin.manual_unpatch_directory(str(game_dir)))["status"] == "error"
    else:
        registry.begin(game_dir, {}, STABLE, "planned")
    assert registry.rows()[0]["can_finish"]
    link = game_dir / "dxgi.dll"
    link.symlink_to(plugin_home / "library" / "versions" / STABLE / "files" / "OptiScaler.dll")
    assert registry.recover(game_dir, finish=True)["status"] == "error"
    assert run(plugin.library_remove(STABLE))["status"] == "error"
    link.unlink()
    assert registry.recover(game_dir, finish=True)["status"] == "success"
    assert registry.rows() == []


def test_recovering_links_after_losing_both_records_changes_no_game_files(plugin, plugin_home, game_dir):
    run(plugin.manual_patch_directory(str(game_dir), "dxgi.dll", STABLE))
    (game_dir / "DECKYSCALER_PATCH").unlink()
    index = plugin_home / "patched.json"
    index.unlink()
    registry = PatchRegistry(index)
    links = registry.orphan_links(game_dir)
    assert "dxgi.dll" in links and not index.exists()
    assert registry.recover(game_dir)["links"] == links
    assert registry.unavailable()[0]["versions"] == [STABLE]
    assert registry.forget(str(game_dir))["status"] == "error"
    assert run(plugin.library_remove(STABLE))["status"] == "error"
    assert registry.orphan_links(game_dir) == links


def test_a_read_failure_cannot_be_forgotten_like_a_missing_directory(plugin, plugin_home, game_dir, monkeypatch):
    run(plugin.manual_patch_directory(str(game_dir), "dxgi.dll", STABLE))
    read = Path.read_text

    def denied(path, *args, **kwargs):
        if path.name == "DECKYSCALER_PATCH":
            raise PermissionError
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", denied)
    registry = PatchRegistry(plugin_home / "patched.json")
    assert registry.unavailable()[0]["reason"] == "unreadable"
    assert registry.forget(str(game_dir))["status"] == "error"
    assert registry.games_using(STABLE).unresolved == (str(game_dir),)



def test_changes_the_plugin_and_launch_wrappers_make_at_once_all_land(tmp_path):
    path = tmp_path / "patched.json"

    def add(start: int) -> None:
        for n in range(start, start + 100):
            PatchIndex(path).add(Path(f"/games/{n}"), f"Game {n}")

    wrappers = [
        subprocess.Popen([sys.executable, "-c", _ADD_FROM_A_PROCESS, str(REPO_ROOT / "py_modules"), str(path), str(start)])
        for start in (1000, 1100, 1200)
    ]
    threads = [threading.Thread(target=add, args=(start,)) for start in range(0, 400, 100)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert [wrapper.wait() for wrapper in wrappers] == [0, 0, 0]

    assert len(PatchIndex(path).entries()) == 700

    def remove(start: int) -> None:
        for n in range(start, start + 100):
            PatchIndex(path).remove(Path(f"/games/{n}"))

    threads = [threading.Thread(target=remove, args=(start,)) for start in (0, 100, 1000, 1100)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(PatchIndex(path).entries()) == sorted(
        f"/games/{n}" for n in [*range(200, 400), *range(1200, 1300)]
    )


def test_the_index_reads_entries_from_before_drives_were_kept_and_writes_every_one_with_its_drive(tmp_path):
    path = tmp_path / "patched.json"
    path.write_text(json.dumps({
        "/games/Old": "Old Game",  # an older build's entry: the name alone
        "/games/New": {"name": "New Game", "drive": "0F1E-2D3C"},
        "/games/Edited": {"name": "Edited Game", "drive": 7},  # edited by hand
    }))

    index = PatchIndex(path)
    assert index.entries() == {
        "/games/Old": Indexed("Old Game"),
        "/games/New": Indexed("New Game", "0F1E-2D3C"),
        "/games/Edited": Indexed("Edited Game"),
    }
    index.add(Path("/games/Added"), "Added Game")
    assert json.loads(path.read_text())["/games/Old"] == {"name": "Old Game", "drive": None}
