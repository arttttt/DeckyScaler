"""The plugin's core and launch scripts in ~/deckyscaler (integration)."""

import shutil
from pathlib import Path

import pytest

from conftest import REPO_ROOT, run, write
from deckyscaler.domain import bundle
from deckyscaler.infrastructure import core_install, processes


def test_refreshing_replaces_the_core_and_scripts_and_leaves_the_rest(tmp_path):
    plugin_home = tmp_path / "deckyscaler"
    write(plugin_home / "deckyscaler" / "stale_module.py", b"old core")
    write(plugin_home / "patch", b"old script")
    write(plugin_home / "library" / "versions" / "x" / "entry.json", b"{}")

    core_install.refresh_core(plugin_home, REPO_ROOT / "defaults" / "assets")

    assert not (plugin_home / "deckyscaler" / "stale_module.py").exists()
    assert (plugin_home / "deckyscaler" / "__main__.py").read_bytes() == (core_install.CORE_SOURCE / "__main__.py").read_bytes()
    for installed, source in bundle.LAUNCHER_SCRIPTS.items():
        assert (plugin_home / installed).read_bytes() == (REPO_ROOT / "defaults" / "assets" / source).read_bytes()
        assert (plugin_home / installed).stat().st_mode & 0o111 == 0o111
    assert (plugin_home / "library" / "versions" / "x" / "entry.json").read_bytes() == b"{}"
    assert sorted(p.name for p in plugin_home.iterdir() if p.name.startswith(".")) == []


@pytest.mark.parametrize("restore_fails", [False, True])
def test_a_failed_script_update_restores_the_whole_release_or_keeps_the_backup(tmp_path, monkeypatch, restore_fails):
    root = tmp_path / "deckyscaler"
    write(root / "deckyscaler" / "old.py", b"old core")
    write(root / "patch", b"old patch")
    write(root / "unpatch", b"old unpatch")
    replace = Path.replace

    def fail(source, target):
        if target == root / "unpatch" and source.parent.name != "old":
            raise OSError("installation failed")
        if restore_fails and target == root / "patch" and source.parent.name == "old":
            raise OSError("restoration failed")
        return replace(source, target)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(Path, "replace", fail)
        with pytest.raises(OSError, match="out of date"):
            core_install.refresh_core(root, REPO_ROOT / "defaults" / "assets")
    assert (root / "deckyscaler" / "old.py").read_bytes() == b"old core"
    assert (root / "unpatch").read_bytes() == b"old unpatch"
    patch = next(root.glob(".core-*/old/patch")) if restore_fails else root / "patch"
    assert patch.read_bytes() == b"old patch"
    core_install.refresh_core(root, REPO_ROOT / "defaults" / "assets")
    assert (root / "deckyscaler" / "__main__.py").is_file()
    if restore_fails:
        assert patch.read_bytes() == b"old patch"


def test_the_plugin_brings_its_core_into_home_each_time_it_loads(plugin, home, tmp_path):
    shutil.copytree(REPO_ROOT / "defaults" / "assets", tmp_path / "plugin" / "assets")
    write(home / "deckyscaler" / "deckyscaler" / "stale_module.py", b"the core of the plugin before an update")

    run(plugin._main())

    assert not (home / "deckyscaler" / "deckyscaler" / "stale_module.py").exists()
    assert (home / "deckyscaler" / "deckyscaler" / "__main__.py").is_file()
    assert (home / "deckyscaler" / "patch").stat().st_mode & 0o100


def test_a_failed_refresh_doesnt_stop_the_plugin_loading(plugin, home, monkeypatch):
    def refresh(*_args):
        raise OSError("No space left on device")

    monkeypatch.setattr(core_install, "refresh_core", refresh)

    run(plugin._main())  # logged, not raised


def _leftovers(home, steam_library, monkeypatch):
    """What downloads a stop cut short left in each store, in the active Steam's compatibilitytools.d too."""
    monkeypatch.setattr(processes, "started_processes", lambda: [])  # no Steam client running
    steam_library.set_compat_tools({})  # a Steam that has run: the one builds go into
    write(home / "deckyscaler" / "library" / ".partial" / "nightly-20261023" / "files" / "OptiScaler.dll", b"half")
    write(home / "deckyscaler" / "library" / "versions" / ".stable-0.9.4.old" / "entry.json", b"{}")  # a replace cut short
    write(home / "deckyscaler" / "libraries" / ".partial" / "anr-v-b19.zip", b"half")
    tools = steam_library.root / "compatibilitytools.d"
    write(tools / ".deckyscaler-partial" / "GE-Proton11-12-x86_64" / "archive.tar.gz", b"half")
    return tools


def test_loading_clears_what_downloads_the_last_stop_cut_short_left(plugin, home, steam_library, monkeypatch):
    tools = _leftovers(home, steam_library, monkeypatch)

    run(plugin._main())

    assert not (home / "deckyscaler" / "library" / ".partial").exists()
    assert (home / "deckyscaler" / "library" / "versions" / "stable-0.9.4").is_dir()  # the old copy came back
    assert not (home / "deckyscaler" / "libraries" / ".partial").exists()
    assert list((tools / ".deckyscaler-partial").iterdir()) == []  # kept itself: Steam needs no restart for it


def test_a_store_that_fails_to_clear_leaves_the_others_cleared_and_the_plugin_loading(plugin, home, steam_library, monkeypatch):
    from deckyscaler.application.library import Library

    tools = _leftovers(home, steam_library, monkeypatch)

    def clear(_self):
        raise OSError("Read-only file system")

    monkeypatch.setattr(Library, "clear_interrupted", clear)

    run(plugin._main())  # logged, not raised

    assert (home / "deckyscaler" / "library" / ".partial").exists()
    assert not (home / "deckyscaler" / "libraries" / ".partial").exists()
    assert list((tools / ".deckyscaler-partial").iterdir()) == []
