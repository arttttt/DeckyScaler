"""The OptiScaler library: its rules on the device (unit) and the service against a fake GitHub and 7-Zip (integration)."""

from __future__ import annotations

import io
import json
import shutil
import zipfile
from pathlib import Path

import pytest

import main
from conftest import FakeDownload, FAKE_7Z, REPO_ROOT, install_tools, run, sha256, write
from deckyscaler.application.library import Library
from deckyscaler.domain import library, release_assets
from deckyscaler.infrastructure import archive, github_releases

FIXTURES = Path(__file__).parent / "fixtures"
NEWEST = "nightly-20261023"

# ── unit: what the library section lists, and what may be removed ────────────


def installed_entry(version_id: str = NEWEST, channel: str = library.NIGHTLY, date: str = "20261023") -> library.Installed:
    return library.Installed(version_id, channel, "10.0.0-pre1", date, "10", "https://x", "0" * 64, "2026-10-24")


def test_installed_versions_stay_listed_even_when_upstream_no_longer_publishes_them():
    published = library.available(library.NIGHTLY, json.loads((FIXTURES / "optiscaler_nightly.json").read_text()))
    pruned = installed_entry("nightly-20260807", date="20260807")
    current = installed_entry()

    rows = library.catalog([current, pruned], published, {NEWEST: 100, "nightly-20260807": 50})

    assert rows[0] == library.Row(NEWEST, "10.0.0-pre1", "20261023", release_assets.INSTALLED, None, 100, "10")
    assert [row.id for row in rows].count(NEWEST) == 1
    assert rows[-1].id == "nightly-20260807" and rows[-1].state == release_assets.INSTALLED
    assert {row.state for row in rows[1:-1]} == {release_assets.AVAILABLE}


@pytest.mark.parametrize(
    ("version_id", "installed", "users", "refusal"),
    [
        ("a", {"a", "b"}, library.Users(), None),
        ("a", {"a"}, library.Users(), None),  # the last version goes too
        (
            "a", {"a"}, library.Users(unresolved=("Game",)),
            "Game may still use a. Check the patch on the Games page before removing this version.",
        ),
        ("c", {"a"}, library.Users(), "c is not in the library."),
        ("a", {"a", "b"}, library.Users(("Game",)), "Game is patched with a. Unpatch them first."),
        ("a", {"a", "b"}, library.Users(("Game", "Other")), "Game, Other are patched with a. Unpatch them first."),
        (
            "a", {"a", "b"}, library.Users(away=("Card Game",)),
            "Card Game is on a drive that isn't mounted and may be patched with a. Put the drive back in, or forget it on the Games page.",
        ),
        (
            "a", {"a", "b"}, library.Users(away=("Card Game", "USB Game")),
            "Card Game, USB Game are on a drive that isn't mounted and may be patched with a. Put the drive back in, or forget them on the Games page.",
        ),
        ("a", {"a", "b"}, library.Users(("Game",), ("Card Game",)), "Game is patched with a. Unpatch them first."),
    ],
)
def test_a_version_is_removed_unless_games_are_or_may_be_patched_with_it(version_id, installed, users, refusal):
    assert library.removal_refused(version_id, installed, users) == refusal


def test_a_patch_naming_no_version_keeps_the_games_else_takes_the_newest():
    older = installed_entry("nightly-20261001", date="20261001")
    newest = installed_entry()

    assert library.version_to_patch_with([older, newest], None) == newest
    assert library.version_to_patch_with([older, newest], "nightly-20261001") == older  # a newer download doesn't switch it
    assert library.version_to_patch_with([older, newest], "stable-0.9.1") == newest  # since removed: the newest
    assert library.version_to_patch_with([], None) is None


def test_a_version_keeps_the_files_it_was_unpacked_with():
    listed = library.Installed(**{**installed_entry().__dict__, "files": ("OptiScaler.dll", "OptiScaler/libxess.dll")})
    data = library.entry_json(listed)

    assert data["files"] == ["OptiScaler.dll", "OptiScaler/libxess.dll"] and library.parse_entry(data) == listed
    old = {key: value for key, value in data.items() if key != "files"}  # installed before the list was kept
    assert library.parse_entry(old) == installed_entry()
    assert library.parse_entry({**data, "files": "not a list"}).files is None
    assert library.parse_entry({**data, "checksums": []}) is None
    assert library.parse_entry({key: value for key, value in data.items() if key != "checksums"}).checksums is None


def test_a_version_without_a_list_lacks_one_and_gets_one_of_what_it_holds():
    listed = library.with_file_list(installed_entry(), frozenset({"libxess.dll", "OptiScaler.dll"}))

    assert library.lacks_file_list(installed_entry())
    assert listed.files == ("OptiScaler.dll", "libxess.dll") and not library.lacks_file_list(listed)


def test_whats_left_of_a_damaged_version_is_listed_by_its_directory_and_size():
    assert library.damaged_json("stable-0.9.4", 12) == {"id": "stable-0.9.4", "size": 12}


def test_an_entry_that_is_not_one_is_not_in_the_library():
    good = library.entry_json(installed_entry())

    assert library.parse_entry(good) == installed_entry()
    assert library.parse_entry({**good, "family": "0.7"}) is None
    assert library.parse_entry({**good, "channel": "beta"}) is None
    assert library.parse_entry({key: value for key, value in good.items() if key != "sha256"}) is None
    assert library.parse_entry([]) is None


# ── unit: what patching offers ──────────────────────────────────────────────


def test_patching_offers_installed_versions_newest_first():
    stable = library.Installed("stable-0.9.4", library.STABLE, "0.9.4", "20260718", "0.9", "u", "0" * 64, "t")
    nightly = installed_entry()

    offered = [library.choice_json(entry, 5, entry is stable) for entry in library.newest_first([stable, nightly])]

    assert offered == [
        # Whether a version takes the user's libraries is its family's: 10 does, 0.9 doesn't.
        {"id": NEWEST, "version": "10.0.0-pre1", "channel": "nightly", "date": "20261023", "size": 5, "libraries": True,
         "incomplete": False},
        {"id": "stable-0.9.4", "version": "0.9.4", "channel": "stable", "date": "20260718", "size": 5, "libraries": False,
         "incomplete": True},
    ]


def test_a_newer_version_is_the_newest_later_build_of_the_same_channel():
    old, mid, new = (installed_entry(f"nightly-2026100{n}", date=f"2026100{n}") for n in (1, 2, 3))
    stable = library.Installed("stable-0.9.5", library.STABLE, "0.9.5", "20261231", "0.9", "u", "0" * 64, "t")
    installed = [mid, stable, new, old]

    assert library.newer_in_channel(installed, old.id) == new.id
    assert library.newer_in_channel(installed, new.id) is None  # a later stable is another channel
    assert library.newer_in_channel(installed, "nightly-20250101") is None  # not in the library any more
    assert library.newer_in_channel(installed, None) is None


# ── integration: the service ────────────────────────────────────────────────

V10_FILES = {
    "OptiScaler.dll": b"opti", "OptiScaler.ini": b"[FrameGen]\n",
    "OptiScaler/amd_fidelityfx_upscaler_dx12.dll": b"sdk", "OptiScaler/D3D12_OptiScaler/D3D12Core.dll": b"d3d",
}


def zip_archive(files: dict[str, bytes]) -> bytes:
    """What the stand-in 7zzs unpacks (it reads zips with 7-Zip's command line)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in files.items():
            zf.writestr(zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0)), data)
    return buffer.getvalue()



@pytest.fixture
def world(home, tmp_path, github_api):
    """~/deckyscaler, the plugin's tools/7zzs (a stand-in), and GitHub publishing the nightly listing
    with the newest build's digest and size matching `world.archive`."""

    class World:
        plugin_home = home / "deckyscaler"
        seven_zip = install_tools(tmp_path / "plugin" / "tools", {"7zzs": FAKE_7Z}) / "7zzs"
        reports: list = []
        refreshes: list = []

        def publish(self, archive_bytes: bytes) -> None:
            listing = json.loads((FIXTURES / "optiscaler_nightly.json").read_text())
            listing[0]["assets"][0]["digest"] = f"sha256:{sha256(archive_bytes)}"
            listing[0]["assets"][0]["size"] = len(archive_bytes)
            github_api.body = json.dumps(listing).encode()
            self.archive = archive_bytes

        def library(self, download=None, games_using=lambda _version_id: library.Users()) -> Library:
            return Library(
                self.plugin_home, self.seven_zip, github_releases.list_releases,
                download or FakeDownload(self.archive), lambda *args: self.reports.append(args),
                lambda: self.refreshes.append("core"), games_using,
            )

        def tree(self) -> list[str]:
            root = self.plugin_home / "library"
            return sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) if root.exists() else []

    world = World()
    world.publish(zip_archive(V10_FILES))
    return world


def test_installing_adds_the_unpacked_version(world):
    result = world.library().install(library.NIGHTLY, NEWEST)

    assert result == {"status": "success", "id": NEWEST, "message": "OptiScaler 10.0.0-pre1 is installed."}
    files = world.plugin_home / "library" / "versions" / NEWEST / "files"
    assert (files / "OptiScaler" / "amd_fidelityfx_upscaler_dx12.dll").read_bytes() == b"sdk"
    entry = json.loads((world.plugin_home / "library" / "versions" / NEWEST / "entry.json").read_text())
    assert entry["id"] == NEWEST and entry["family"] == "10"
    assert not (world.plugin_home / "library" / ".partial").exists()
    assert world.reports[-1] == (NEWEST, len(world.archive), len(world.archive))
    assert world.refreshes == ["core"]

    listed = world.library().versions(library.NIGHTLY)
    assert listed["versions"][0] | {"size": 0} == {
        "id": NEWEST, "version": "10.0.0-pre1", "date": "20261023", "family": "10",
        "state": "installed", "reason": None, "size": 0,
    }
    assert world.library().installed()["installed_bytes"] == sum(len(data) for data in V10_FILES.values()) + len(
        (world.plugin_home / "library" / "versions" / NEWEST / "entry.json").read_bytes()
    )


def failing(world, case):
    if case == "checksum":
        return world.library(FakeDownload(b"not the published archive"))
    if case == "broken-archive":
        world.publish(b"not a zip, so the stand-in 7-Zip fails")
    if case == "missing-file":
        world.publish(zip_archive({k: v for k, v in V10_FILES.items() if k != "OptiScaler.ini"}))
    return world.library()


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("checksum", "did not match its checksum"),
        ("broken-archive", f"Installing {NEWEST} failed"),
        ("missing-file", "lacks OptiScaler.ini; not added"),
    ],
)
def test_a_failed_install_leaves_the_library_as_it_was(world, case, message):
    result = failing(world, case).install(library.NIGHTLY, NEWEST)

    assert result["status"] == "error"
    assert message in result["message"]
    assert world.tree() == []
    assert world.refreshes == []


def test_an_install_without_room_is_refused_before_downloading(world, monkeypatch):
    download = FakeDownload(world.archive)
    monkeypatch.setattr("deckyscaler.infrastructure.library_store.LibraryStore.free_bytes", lambda self: 10)

    result = world.library(download).install(library.NIGHTLY, NEWEST)

    assert result["message"].startswith("Not enough free space")
    assert download.urls == []


@pytest.mark.parametrize(
    ("version_id", "message"),
    [("nightly-20260101", "is no longer published"), ("stable-0.9.4", "is no longer published")],
)
def test_only_a_version_the_channel_publishes_is_installed(world, version_id, message):
    assert message in world.library().install(library.NIGHTLY, version_id)["message"]


def test_installing_twice_is_refused_and_a_version_is_removed(world):
    first = world.library()
    first.install(library.NIGHTLY, NEWEST)

    assert "already in the library" in first.install(library.NIGHTLY, NEWEST)["message"]
    assert first.remove(NEWEST) == {"status": "success", "message": f"{NEWEST} is removed."}
    assert world.tree() == ["versions"]


def test_a_library_directory_without_a_readable_entry_is_not_a_version_and_installing_it_replaces_it(world):
    write(world.plugin_home / "library" / "versions" / NEWEST / "files" / "OptiScaler.dll", b"leftover")
    write(world.plugin_home / "library" / "versions" / NEWEST / "files" / "stray.dll", b"leftover")

    rows = world.library().versions(library.NIGHTLY)["versions"]
    assert rows[0]["id"] == NEWEST and rows[0]["state"] == "available"

    assert world.library().install(library.NIGHTLY, NEWEST)["status"] == "success"
    files = world.plugin_home / "library" / "versions" / NEWEST / "files"
    assert (files / "OptiScaler.dll").read_bytes() == b"opti" and not (files / "stray.dll").exists()


def test_what_isnt_a_whole_version_is_damaged_and_a_copy_set_aside_is_neither(world):
    world.library().install(library.NIGHTLY, NEWEST)
    versions = world.plugin_home / "library" / "versions"
    write(versions / "stable-0.9.4" / "files" / "OptiScaler.dll", b"leftover")  # an interrupted removal took its entry
    write(versions / "stable-0.9.5" / "entry.json", b"{not json")
    shutil.copytree(versions / NEWEST, versions / "nightly-20261020")  # renamed by hand: its entry names another
    write(versions / f".{NEWEST}.old" / "files" / "OptiScaler.dll", b"set aside")  # a replace's own, settled by clear_partial

    store = world.library().store
    newest = store.installed()
    assert [entry.id for entry in newest] == [NEWEST]
    assert store.damaged() == [("nightly-20261020", newest[0]), ("stable-0.9.4", None), ("stable-0.9.5", None)]
    assert store.listed() == {NEWEST, "nightly-20261020", "stable-0.9.4", "stable-0.9.5"}


def test_whats_left_of_a_damaged_version_is_listed_and_removed_unless_games_are_patched_with_it(world):
    world.library().install(library.NIGHTLY, NEWEST)
    leftover = world.plugin_home / "library" / "versions" / "stable-0.9.4"
    write(leftover / "files" / "OptiScaler.dll", b"leftover")
    sizes = {NEWEST: world.library().store.size(NEWEST), "stable-0.9.4": world.library().store.size("stable-0.9.4")}

    listed = world.library().installed()
    assert [version["id"] for version in listed["versions"]] == [NEWEST]
    assert listed["damaged"] == [{"id": "stable-0.9.4", "size": sizes["stable-0.9.4"]}]
    assert listed["installed_bytes"] == sizes[NEWEST] + sizes["stable-0.9.4"]

    used = world.library(games_using=lambda version_id: library.Users(("Hades II",) if version_id == "stable-0.9.4" else ()))
    assert used.removal("stable-0.9.4") == {
        "status": "success", "refused": "Hades II is patched with stable-0.9.4. Unpatch them first.",
    }  # its games link into what is left of it
    assert used.remove("stable-0.9.4")["status"] == "error" and leftover.exists()

    assert world.library().removal("stable-0.9.4") == {"status": "success", "refused": None}
    assert world.library().remove("stable-0.9.4")["status"] == "success"
    assert not leftover.exists() and world.library().installed()["damaged"] == []
    for outside in ("..", ".", f".{NEWEST}.old", "nothing"):
        assert world.library().remove(outside)["status"] == "error"
    assert [version["id"] for version in world.library().installed()["versions"]] == [NEWEST]


def test_a_version_that_lost_a_file_is_listed_as_incomplete_until_downloaded_again(world):
    world.library().install(library.NIGHTLY, NEWEST)
    files = world.plugin_home / "library" / "versions" / NEWEST / "files"
    entry = json.loads((world.plugin_home / "library" / "versions" / NEWEST / "entry.json").read_text())
    assert entry["files"] == sorted(V10_FILES)
    assert world.library().installed()["versions"][0]["incomplete"] is False

    (files / "OptiScaler" / "amd_fidelityfx_upscaler_dx12.dll").unlink()
    assert world.library().installed()["versions"][0]["incomplete"] is True  # still offered: games keep running

    assert world.library().reinstall(NEWEST)["status"] == "success"
    assert world.library().installed()["versions"][0]["incomplete"] is False


def test_a_replaced_shared_dll_needs_repair_even_when_both_games_links_still_work(world, tmp_path, monkeypatch):
    from deckyscaler.infrastructure import files

    service = world.library()
    assert service.install(library.NIGHTLY, NEWEST)["status"] == "success"
    entry, = service.store.installed()
    dll = service.store.version_dir(NEWEST) / "files" / "OptiScaler.dll"
    links = [tmp_path / name / "dxgi.dll" for name in ("Game A", "Game B")]
    for link in links:
        link.parent.mkdir()
        link.symlink_to(dll)
    assert entry.checksums["OptiScaler.dll"] == sha256(b"opti")
    assert not service.store.changed_files(entry)

    reads, digest = [], files.sha256
    monkeypatch.setattr(files, "sha256", lambda path: reads.append(path) or digest(path))
    changed = dll.with_suffix(".new")
    changed.write_bytes(b"edit")  # same size as the original
    changed.replace(dll)
    assert all(link.is_file() for link in links)
    assert world.library().store.changed_files(entry) == {"OptiScaler.dll"}
    assert world.library().installed()["versions"][0]["incomplete"]
    assert reads == [dll]  # reuse unchanged checks across games and calls
    assert service.reinstall(NEWEST)["status"] == "success"
    assert not service.installed()["versions"][0]["incomplete"]
    assert all(link.read_bytes() == b"opti" for link in links)


def test_loading_gives_a_version_from_before_file_lists_one_and_a_file_it_loses_later_is_seen(plugin, plugin_home, monkeypatch):
    from conftest import STABLE
    from deckyscaler.infrastructure.library_store import LibraryStore

    version = plugin_home / "library" / "versions" / STABLE
    assert json.loads((version / "entry.json").read_text()).get("files") is None  # no list, as before lists were kept

    run(plugin._main())

    assert json.loads((version / "entry.json").read_text())["files"] == sorted(
        p.relative_to(version / "files").as_posix() for p in (version / "files").rglob("*") if p.is_file()
    )
    (version / "files" / "libxess.dll").unlink()
    assert {v["id"]: v["incomplete"] for v in run(plugin.library_installed())["versions"]}[STABLE] is True

    read, real = [], LibraryStore.files_of
    monkeypatch.setattr(LibraryStore, "files_of", lambda self, version_id: read.append(version_id) or real(self, version_id))
    run(plugin._main())
    assert read == []  # every version has its list now: loading again reads none of them


def test_loading_lists_the_files_of_a_version_a_cut_short_replace_brings_back(plugin, plugin_home):
    from conftest import STABLE

    versions = plugin_home / "library" / "versions"
    (versions / STABLE).rename(versions / f".{STABLE}.old")  # set aside, and the stop came before the new copy

    run(plugin._main())

    assert json.loads((versions / STABLE / "entry.json").read_text())["files"] is not None


def test_github_failing_still_lists_what_is_installed(world, github_api):
    world.library().install(library.NIGHTLY, NEWEST)
    github_api.status, github_api.body = 403, b'{"message": "API rate limit exceeded"}'

    listed = world.library().versions(library.NIGHTLY)

    assert [row["id"] for row in listed["versions"]] == [NEWEST]
    assert listed["listing_error"].startswith("GitHub answered 403")


def test_the_plugin_installs_with_progress_events(plugin, world, tmp_path, monkeypatch):
    monkeypatch.setattr(github_releases, "download", FakeDownload(world.archive))
    events = []

    async def emit(event, *args):
        events.append((event, *args))

    monkeypatch.setattr(main.decky, "emit", emit, raising=False)
    assert (tmp_path / "plugin" / archive.SEVEN_ZIP).exists()  # the fake decky's DECKY_PLUGIN_DIR
    shutil.copytree(REPO_ROOT / "defaults" / "assets", tmp_path / "plugin" / "assets")

    result = run(plugin.library_install(library.NIGHTLY, NEWEST))

    assert result["status"] == "success"
    assert ("library_download", NEWEST, len(world.archive), len(world.archive)) in events
    # Installing also brings the plugin's core and launch scripts into ~/deckyscaler.
    assert (world.plugin_home / "deckyscaler" / "__main__.py").is_file()
    assert (world.plugin_home / "patch").stat().st_mode & 0o100
    assert run(plugin.library_versions(library.NIGHTLY))["versions"][0]["state"] == "installed"


def test_a_version_listed_as_unsupported_is_never_downloaded(world, github_api):
    listing = json.loads(github_api.body)
    listing[0]["assets"][0].pop("digest")
    github_api.body = json.dumps(listing).encode()
    download = FakeDownload(world.archive)

    result = world.library(download).install(library.NIGHTLY, NEWEST)

    assert result["message"] == f"{NEWEST} can't be downloaded now. Check again."  # the dialog said why
    assert download.urls == []


def test_a_failed_core_refresh_does_not_turn_an_install_into_a_failure(world):
    def refresh():
        raise OSError("No space left on device")

    lib = world.library()
    lib.refresh_core = refresh

    result = lib.install(library.NIGHTLY, NEWEST)

    assert result["status"] == "success"
    assert result["message"].endswith("Updating the launch scripts in ~/deckyscaler failed: No space left on device")
    assert (world.plugin_home / "library" / "versions" / NEWEST / "entry.json").exists()


def test_the_plugin_lists_what_games_can_be_patched_with(plugin, plugin_home):
    from conftest import NIGHTLY, STABLE

    installed = run(plugin.library_installed())

    assert installed.keys() == {"versions", "damaged", "installed_bytes"} and installed["damaged"] == []
    assert [version["id"] for version in installed["versions"]] == [NIGHTLY, STABLE]
    assert installed["installed_bytes"] == sum(version["size"] for version in installed["versions"]) > 0


def test_a_game_status_names_a_newer_version_of_its_channel(plugin, plugin_home, steam_library):
    from conftest import NIGHTLY, NIGHTLY_FILES, NIGHTLY_INI, install_version

    steam_library.add_game("1234", "Test Game")
    run(plugin.patch_game("1234", "dxgi.dll", "", NIGHTLY))
    assert run(plugin.get_game_status("1234"))["newer_version"] is None

    install_version(plugin_home, "nightly-20261101", "10", NIGHTLY_FILES, NIGHTLY_INI)

    assert run(plugin.get_game_status("1234"))["newer_version"] == "nightly-20261101"


def test_downloading_a_version_again_swaps_in_a_fresh_copy(world):
    world.library().install(library.NIGHTLY, NEWEST)
    files = world.plugin_home / "library" / "versions" / NEWEST / "files"
    write(files / "OptiScaler.dll", b"corrupted")
    (files / "OptiScaler.ini").unlink()

    result = world.library().reinstall(NEWEST)

    assert result == {"status": "success", "id": NEWEST, "message": "OptiScaler 10.0.0-pre1 is downloaded again."}
    assert (files / "OptiScaler.dll").read_bytes() == b"opti"
    assert (files / "OptiScaler.ini").exists()
    assert not (world.plugin_home / "library" / ".partial").exists()


def test_a_failed_download_again_keeps_the_copy_the_library_has(world):
    world.library().install(library.NIGHTLY, NEWEST)
    before = world.tree()

    result = world.library(FakeDownload(b"not the published archive")).reinstall(NEWEST)

    assert result["status"] == "error" and "did not match its checksum" in result["message"]
    assert world.tree() == before


def test_a_failed_swap_puts_the_old_copy_back(world, monkeypatch):
    world.library().install(library.NIGHTLY, NEWEST)
    before = world.tree()
    from deckyscaler.infrastructure.library_store import LibraryStore

    def fail(self, stage, installed):
        raise OSError("disk full")

    monkeypatch.setattr(LibraryStore, "commit", fail)
    result = world.library().reinstall(NEWEST)

    assert result["status"] == "error" and "disk full" in result["message"]
    assert world.tree() == before


def test_only_a_version_in_the_library_is_downloaded_again(world):
    download = FakeDownload(world.archive)

    result = world.library(download).reinstall(NEWEST)

    assert result == {"status": "error", "message": f"{NEWEST} is not in the library."}
    assert download.urls == []


def test_a_replace_cut_short_between_its_two_moves_gets_the_old_copy_back(world):
    world.library().install(library.NIGHTLY, NEWEST)
    before = world.tree()
    versions = world.plugin_home / "library" / "versions"
    (versions / NEWEST).replace(versions / f".{NEWEST}.old")  # the device slept right after setting it aside

    world.library(FakeDownload(b"not the published archive")).install(library.NIGHTLY, "nightly-20261020")

    assert world.tree() == before


def test_a_finished_replace_leaves_no_old_copy_behind(world):
    world.library().install(library.NIGHTLY, NEWEST)
    world.library().reinstall(NEWEST)

    assert not list((world.plugin_home / "library" / "versions").glob(".*"))


def test_an_old_copy_left_after_the_new_one_landed_is_cleared_by_the_next_install(world):
    world.library().install(library.NIGHTLY, NEWEST)
    versions = world.plugin_home / "library" / "versions"
    write(versions / f".{NEWEST}.old" / "files" / "OptiScaler.dll", b"the old copy")  # slept before deleting it

    world.library(FakeDownload(b"not the published archive")).install(library.NIGHTLY, "nightly-20261020")

    assert not (versions / f".{NEWEST}.old").exists()
    assert (versions / NEWEST / "files" / "OptiScaler.dll").read_bytes() == b"opti"


def test_a_second_download_into_the_library_is_turned_away_while_the_first_goes_on(world):
    busy = world.library()
    with busy.store.assembling():
        write(busy.store.partial_dir / NEWEST / "files" / "OptiScaler.dll", b"half")  # the first one's
        refused = world.library().install(library.NIGHTLY, NEWEST)
        world.library().clear_interrupted()  # the load's clear leaves an install going on alone
        assert (busy.store.partial_dir / NEWEST / "files" / "OptiScaler.dll").exists()

    assert refused == {"status": "error", "message": "Another download into the OptiScaler library is still running: try again once it's done."}
    assert world.library().install(library.NIGHTLY, NEWEST)["status"] == "success"


def test_loading_waits_for_an_unpacker_a_stop_left_running_before_clearing(world, monkeypatch):
    from deckyscaler.application import library as library_module

    staging = world.plugin_home / "library" / ".partial"
    write(staging / NEWEST / "files" / "OptiScaler.dll", b"half")
    running = [f"7zzs x -o{staging}/{NEWEST}/files {staging}/{NEWEST}.7z"] * 2
    seen: list[bool] = []

    def command_lines() -> list[str]:
        seen.append(staging.exists())
        return [running.pop()] if running else []

    monkeypatch.setattr(library_module.processes, "command_lines", command_lines)
    monkeypatch.setattr(library_module.processes.time, "sleep", lambda _: None)

    world.library().clear_interrupted()

    assert seen == [True, True, True] and not staging.exists()  # cleared only once it had ended


def test_an_unpacker_that_never_ends_is_waited_for_a_while_only(world, monkeypatch):
    from deckyscaler.application import library as library_module

    staging = world.plugin_home / "library" / ".partial"
    write(staging / NEWEST / "half", b"")
    monkeypatch.setattr(library_module.processes, "command_lines", lambda: [f"7zzs x {staging}/{NEWEST}.7z"])
    monkeypatch.setattr(library_module, "UNPACKER_GRACE", 0.05)
    monkeypatch.setattr(library_module.processes.time, "sleep", lambda _: None)

    world.library().clear_interrupted()

    assert not staging.exists()


def test_what_a_cut_short_install_left_is_cleared_before_the_next_downloads(world):
    leftover = world.plugin_home / "library" / ".partial" / "nightly-20260101" / "files" / "OptiScaler.dll"
    write(leftover, b"half")
    fake = FakeDownload(world.archive)
    seen: list[bool] = []

    def download(url, destination, on_progress):
        seen.append(leftover.exists())
        fake(url, destination, on_progress)

    assert world.library(download).install(library.NIGHTLY, NEWEST)["status"] == "success"
    assert seen == [False]  # the room it took is free before the download starts


def test_a_version_removed_while_it_downloads_again_stays_removed_and_is_told(world):
    world.library().install(library.NIGHTLY, NEWEST)
    fake = FakeDownload(world.archive)

    def download(url, destination, on_progress):
        fake(url, destination, on_progress)
        assert world.library().remove(NEWEST)["status"] == "success"  # Remove, while the download runs

    again = world.library(download).reinstall(NEWEST)

    assert again == {"status": "error", "message": f"{NEWEST} was removed while it downloaded again: download it to add it back."}
    assert world.library().installed()["versions"] == []


def test_loading_makes_no_store_on_a_device_that_never_downloaded(plugin, home):
    from deckyscaler.domain import bundle

    run(plugin._main())

    assert not (home / bundle.HOME_DIRNAME / "library").exists()
    assert not (home / bundle.HOME_DIRNAME / "libraries").exists()
