"""Integration: executing plans on disk."""

import subprocess
import sys

import pytest

from conftest import write
from deckyscaler.domain import patch_plan as plan
from deckyscaler.domain import patch_record
from deckyscaler.infrastructure import files, game_directory


def test_nested_operations_hold_the_lock_against_another_process_until_the_outermost_returns(tmp_path):
    probe = """
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_DIRECTORY)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(2)
"""
    def try_lock():
        return subprocess.run([sys.executable, "-IB", "-c", probe, str(tmp_path)]).returncode

    with files.mutation(tmp_path):
        with files.mutation(tmp_path):
            assert try_lock() == 2
        assert try_lock() == 2
    assert try_lock() == 0


def test_execute_carries_out_every_operation_kind(tmp_path):
    source = tmp_path / "version"
    write(source / "OptiScaler.dll", b"opti")
    write(source / "OptiScaler" / "libxess.dll", b"xess")
    game = tmp_path / "Game"
    write(game / "keep.dll", b"keep")
    write(game / "old.dll", b"old")
    write(game / "legacy_dir/file", b"x")
    write(game / "legacy_file.ini", b"x")
    write(game / "tree/file", b"x")
    write(game / "plugins/OtherMod.asi", b"other")
    write(game / "OptiScaler.ini", b"[A]\nX=1\n")
    (game / "empty").mkdir()

    game_directory.execute(
        (
            plan.Move("keep.dll", "keep.dll.b"),
            plan.DeleteFile("old.dll"),
            plan.RemoveFileOrTree("legacy_dir"),
            plan.RemoveFileOrTree("legacy_file.ini"),
            plan.RemoveTree("tree"),
            plan.Copy("OptiScaler.dll", "dxgi.dll"),
            plan.Copy("OptiScaler/libxess.dll", "OptiScaler/libxess.dll"),
            patch_record.RemoveDirIfEmpty("empty"),
            patch_record.RemoveDirIfEmpty("plugins"),
        ),
        game,
        source,
    )

    assert sorted(p.relative_to(game).as_posix() for p in game.rglob("*")) == [
        "OptiScaler",
        "OptiScaler.ini",
        "OptiScaler/libxess.dll",
        "dxgi.dll",
        "keep.dll.b",
        "plugins",
        "plugins/OtherMod.asi",
    ]
    assert (game / "OptiScaler.ini").read_text() == "[A]\nX=1\n"


def test_a_failing_ini_edit_is_logged_and_leaves_the_file_as_it_was(tmp_path, caplog):
    ini_file = write(tmp_path / "Game" / "OptiScaler.ini", b"X=1\n")

    def broken(_content):
        raise ValueError("bad edit")

    assert game_directory.edit_ini(ini_file, broken, "break") is False
    assert ini_file.read_bytes() == b"X=1\n"
    assert "bad edit" in caplog.text


def test_an_interrupted_ini_rewrite_keeps_the_last_copy(tmp_path, monkeypatch):
    ini = write(tmp_path / "OptiScaler.ini", b"key=old\r\n")

    def full_disk(path, *args, **kwargs):
        path.write_bytes(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(type(ini), "write_text", full_disk)
    assert not game_directory.edit_ini(ini, lambda _: "key=new", "edit")
    assert ini.read_bytes() == b"key=old\r\n"
    assert list(tmp_path.iterdir()) == [ini]


def test_file_operations_never_follow_replacement_links_or_overwrite_a_restore_target(tmp_path):
    game = tmp_path / "game"
    original = write(game / "x.b", b"original")
    update = write(game / "x", b"update")
    other = write(tmp_path / "other" / "x", b"other")
    (game / "sub").symlink_to(other.parent)
    (game / "OptiScaler.ini").symlink_to(other)
    assert not game_directory.edit_ini(game / "OptiScaler.ini", lambda _: "new", "edit")
    for action in (plan.Move("x.b", "x"), plan.DeleteFile("sub/x"), plan.Copy("x", "OptiScaler.ini")):
        with pytest.raises(OSError):
            game_directory.execute((action,), game, game)
    assert (original.read_bytes(), update.read_bytes(), other.read_bytes()) == (b"original", b"update", b"other")
