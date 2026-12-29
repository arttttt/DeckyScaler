"""Finding the game directory from a launch command: rules (unit), lookups and the CLI (integration)."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import NIGHTLY, REPO_ROOT, STABLE, game_file, make_game_dir, write
from deckyscaler.application.launch_wrapper import LaunchWrapper, WrapperError
from deckyscaler.domain import launch_target, lutris
from deckyscaler.infrastructure import game_locator, lutris_config
from test_binary_keyvalues import encode

# ── unit: rules ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("path", "expected"),
    [("/games/Game/Game.exe", "/games/Game"), ("Game.exe", "."), ("/games/Game/", "/games"), ("/", "/")],
)
def test_dirname_behaves_like_the_dirname_command(path, expected):
    assert launch_target.dirname(path) == expected


def test_a_single_argument_is_the_exe_or_the_directory_itself():
    assert launch_target.game_dir_from_command(["/g/Game/Game.exe"]) == "/g/Game"
    assert launch_target.game_dir_from_command(["/g/Game"]) == "/g/Game"


def test_in_a_full_command_the_first_exe_decides():
    command = ["/proton/proton", "waitforexitandrun", "/g/Game/bin/Game.exe", "/g/Game/Other.exe", "-dx12"]

    assert launch_target.game_dir_from_command(command) == "/g/Game/bin"
    assert launch_target.game_dir_from_command(["/proton/proton", "run"]) is None


@pytest.mark.parametrize(
    ("exe", "expected_dir"),
    [
        ("/c/Cyberpunk 2077/REDprelauncher.exe", "/c/Cyberpunk 2077/bin/x64"),
        ("/c/The Witcher 3/REDprelauncher.exe", "/c/The Witcher 3/bin/x64_dx12"),
        ("/c/Baldurs Gate 3/Launcher/LariLauncher.exe", "/c/Baldurs Gate 3/bin"),
        ("/c/HITMAN 3/Launcher.exe", "/c/HITMAN 3/Retail"),
        ("/c/Satisfactory/FactoryGameSteam.exe", "/c/Satisfactory/Engine/Binaries/Win64"),
        ("/c/Unrelated/Launcher.exe", "/c/Unrelated"),
    ],
)
def test_known_launchers_are_remapped_to_the_game_binary(exe, expected_dir):
    assert launch_target.game_dir_from_command(["/proton", exe]) == expected_dir
    assert launch_target.game_dir_from_command([exe]) == expected_dir  # the wrapper run on the .exe alone


def test_lutris_game_and_variant_must_match_exactly():
    command = ["/usr/bin/lutris", "lutris:rungameid/42/High%20quality"]
    assert lutris.launch(command) == lutris.Launch(False, "42", "High quality")
    assert lutris.launch(["env", command[1]]) is None
    assert lutris.launch([*command, "extra"]) is None
    alternate = {"name": "High quality", "exe": "Alt.exe"}
    main = {"exe": "Game.exe", "preferred_launch_config_name": "High quality"}
    assert lutris.variants(main, [alternate], "") == {"": main}
    assert lutris.variants({}, [alternate], "High quality") == {"High quality": alternate}
    for options in ([], [alternate, alternate]):
        with pytest.raises(ValueError):
            lutris.variants({}, options, "High quality")


def test_discovery_deduplicates_only_identical_routes():
    first = launch_target.Discovery(issues=("missing",), read_instances=("a",))
    second = launch_target.Discovery(issues=("missing",), read_instances=("b",))
    assert launch_target.Discovery.combine(first, first, second) == launch_target.Discovery(
        issues=("missing",), read_instances=("a", "b")
    )


@pytest.mark.parametrize("command", [
    ["lutris", "lutris:rungameid/8"], ["lutris", "lutris:rungameid/7/missing"],
    ["lutris", "lutris:rungameid/7/custom"], ["lutris", "lutris:rungameid/7/store"],
    ["lutris", "lutris:rungameid/7/empty"],
    ["sh", "-c", "lutris lutris:rungameid/7"], ["heroic", "heroic://launch/Quail"],
    ["/virtual/Heroic-2.22.AppImage", "--no-gui"],
    ["proton", "run", "/Games/EpicGamesLauncher.EXE"], ["wine", "com.epicgames.launcher://apps/X"],
])
def test_unknown_launchers_and_store_commands_never_use_steam_fallback(command, fake_lutris, home):
    assert launch_target.launcher_command(command)
    with pytest.raises(WrapperError):
        LaunchWrapper(home, {"STEAM_COMPAT_INSTALL_PATH": str(fake_lutris)}).locate(command)


@pytest.mark.parametrize("invalid", [
    "  exe: Game.exe\n  exe: Other.exe", "  exe: *alias", "  exe: !!tag Game.exe",
    "  exe: |\n    Game.exe", "  exe: Game.exe\ngame:\n  exe: Other.exe",
])
def test_unsupported_lutris_yaml_never_selects_the_first_exe(invalid):
    with pytest.raises(ValueError):
        lutris_config.parse("game:\n" + invalid)


# ── integration: lookups on disk ─────────────────────────────────────────────


def test_unreal_binaries_dir_finds_the_project_binary_outside_engine(tmp_path):
    root = tmp_path / "Game"
    write(root / "Engine" / "Binaries" / "Win64" / "CrashReportClient.exe", b"")
    write(root / "MyGame" / "Binaries" / "Win64" / "MyGame-Win64-Shipping.exe", b"")

    assert game_locator.unreal_binaries_dir(root) == root / "MyGame" / "Binaries" / "Win64"


def test_unreal_binaries_dir_is_none_without_a_project_binary(tmp_path):
    root = tmp_path / "Game"
    write(root / "Engine" / "Binaries" / "Win64" / "CrashReportClient.exe", b"")

    assert game_locator.unreal_binaries_dir(root) is None


def lutris_database(data, rows):
    data.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(data / "pga.db")
    with db:
        db.execute("CREATE TABLE games (id INTEGER, name, directory, configpath, runner, installed)")
        db.executemany("INSERT INTO games VALUES (?, ?, ?, ?, ?, ?)", rows)
    db.close()


def lutris_library(data, config, game):
    lutris_database(data, [
        (7, "Hades", str(game), "hades-2", "wine", 1),
        (8, "Native", str(game), "hades-2", "linux", 1),
    ])
    make_game_dir(game / "x64")
    write(game / "alt/Alt Game.exe", b"")
    write(game / "store/EpicGamesLauncher.exe", b"")
    write(config / "games/hades-1.yml", b"game:\n  exe: alt/Alt Game.exe\n")
    write(config / "games/hades-2.yml", b"""game:
  exe: x64/Game.exe
  prefix: ~/pfx
  launch_configs:
  - name: High quality
    exe: 'alt/Alt Game.exe'
  - name: store
    exe: store/EpicGamesLauncher.exe
  - name: custom
    command: sh
    exe: x64/Game.exe
  - name: empty
    command: ''
    exe: x64/Game.exe
wine:
  version: system
""")


@pytest.fixture
def fake_lutris(home):
    game = home / "Hades"
    lutris_library(home / ".local/share/lutris", home / ".config/lutris", game)
    return game / "x64"


def test_flatpak_shortcut_selects_its_own_lutris_database_and_launch_variant(fake_lutris, home):
    root = home / ".var/app/net.lutris.Lutris/data/lutris"
    lutris_library(root, root, home / "Flatpak")
    options = "LC_ALL=C.UTF-8 %command% run net.lutris.Lutris 'lutris:rungameid/7/High%20quality'"
    entry = {"appid": 42, "Exe": '"/usr/bin/flatpak"', "LaunchOptions": options}
    write(home / ".local/share/Steam/userdata/1/config/shortcuts.vdf", encode({"shortcuts": {"0": entry}}))
    found, = game_locator.discovery(home, appid="42").candidates
    assert found.flatpak and found.variant == "High quality"
    assert found.exe == str((home / "Flatpak/alt/Alt Game.exe").resolve())
    assert len(game_locator.discovery(home).candidates) == 4
    (root / "games/hades-2.yml").unlink()
    assert not game_locator.discovery(home, appid="42").candidates
    (root / "pga.db").write_bytes(b"broken")
    assert game_locator.discovery(home, appid="42").issues


# ── integration: the wrapper service ─────────────────────────────────────────


def test_locate_uses_only_the_exact_lutris_game_or_the_normal_steam_install(fake_lutris, home, tmp_path):
    steam_dir = make_game_dir(tmp_path / "steam" / "Game")
    wrapper = LaunchWrapper(home, {"STEAM_COMPAT_INSTALL_PATH": str(steam_dir)})

    assert wrapper.locate(["lutris", "lutris:rungameid/7"]) == fake_lutris.resolve()
    assert wrapper.locate(["/proton/proton", "run"]) == steam_dir
    write(steam_dir / "EpicGamesLauncher.exe", b"")
    with pytest.raises(WrapperError):
        wrapper.locate(["/proton/proton", "run"])


def test_locate_follows_unreal_layouts_and_rejects_missing_directories(home, tmp_path):
    root = make_game_dir(tmp_path / "Game")
    write(root / "Engine" / "Content" / "x.pak", b"")
    write(root / "MyGame" / "Binaries" / "Win64" / "MyGame-Win64-Shipping.exe", b"")
    wrapper = LaunchWrapper(home, {})

    assert wrapper.locate([str(root / "Game.exe")]) == root / "MyGame" / "Binaries" / "Win64"
    with pytest.raises(WrapperError, match="Could not resolve game directory!"):
        wrapper.locate([str(tmp_path / "missing" / "Game.exe")])


def test_unpatch_refuses_to_touch_the_bundle_itself(plugin_home, home):
    with pytest.raises(WrapperError, match="DeckyScaler's own folder"):
        LaunchWrapper(home, {}).unpatch([str(plugin_home)])

    assert (plugin_home / "library" / "versions").is_dir()


# ── integration: the CLI the wrappers run ────────────────────────────────────


def run_cli(home: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "deckyscaler", *args],
        env={**os.environ, "HOME": str(home), "PYTHONPATH": str(REPO_ROOT / "py_modules")},
        capture_output=True,
        text=True,
    )


def test_cli_patches_and_unpatches_the_game_a_command_starts(plugin_home, home, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Cli Game", {"libxess.dll": game_file("libxess.dll")})

    patched = run_cli(home, "patch", "--dll", "winmm.dll", "--", "/proton", str(game / "Game.exe"), "-dx12")
    assert (patched.returncode, patched.stdout.strip()) == (0, str(game))
    assert (game / "winmm.dll").exists()

    unpatched = run_cli(home, "unpatch", "--", str(game / "Game.exe"))
    assert (unpatched.returncode, unpatched.stdout.strip()) == (0, str(game))
    assert sorted(p.name for p in game.iterdir()) == ["Game.exe", "libxess.dll"]


def test_cli_reports_failures_for_the_user_with_exit_code_1(plugin_home, home, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Cli Game")

    bad_dll = run_cli(home, "patch", "--dll", "d3d11.dll", "--", str(game / "Game.exe"))
    no_game = run_cli(home, "patch", "--", str(tmp_path / "nowhere" / "Game.exe"))
    no_command = run_cli(home, "unpatch")

    assert (bad_dll.returncode, bad_dll.stdout.strip()) == (1, "Invalid proxy DLL name: d3d11.dll")
    assert (no_game.returncode, no_game.stdout.strip()) == (1, "Could not resolve game directory!")
    assert no_command.returncode == 1


def test_cli_reset_ini_replaces_the_games_ini(plugin_home, home, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Cli Game", {"OptiScaler.ini": b"[Mine]\nKeep=1\n"})

    run_cli(home, "patch", "--version", STABLE, "--", str(game / "Game.exe"))
    kept = (game / "OptiScaler.ini").read_text()
    run_cli(home, "patch", "--reset-ini", "--", str(game / "Game.exe"))  # keeps the version the game is patched with

    assert kept == "[Mine]\nKeep=1\n"
    # The game's own ini is backed up, and the version's, with the global settings, takes its place.
    assert (game / "OptiScaler.ini.b").read_text().startswith("[Mine]\nKeep=1\n")
    assert "FGInput=nukems" in (game / "OptiScaler.ini").read_text()



def test_the_wrapper_applies_settings_from_environment_variables_on_every_patch(plugin_home, home, tmp_path):
    from deckyscaler.application.launch_wrapper import LaunchWrapper

    game = make_game_dir(tmp_path / "games" / "Env Game")
    (plugin_home / "library" / "versions" / STABLE / "files" / "OptiScaler.ini").write_bytes(
        b"[Upscalers]\r\nDx12Upscaler=auto\r\n"
    )

    LaunchWrapper(home, {"Dx12Upscaler": r"C:\Games\x", "PATH": "/usr/bin"}).patch([str(game / "Game.exe")], "dxgi.dll", STABLE)
    first = (game / "OptiScaler.ini").read_bytes()
    LaunchWrapper(home, {"Dx12Upscaler": "fsr31"}).patch([str(game / "Game.exe")], "dxgi.dll")

    assert first.startswith(b"[Upscalers]\r\nDx12Upscaler=C:\\Games\\x\r\n")  # verbatim, line endings kept
    assert first.count(b"\n") == first.count(b"\r\n")
    assert (game / "OptiScaler.ini").read_bytes().startswith(b"[Upscalers]\r\nDx12Upscaler=fsr31\r\n")


def test_wrapper_ignores_its_own_launch_chain_but_refuses_a_second_instance(plugin_home, home, steam_library, monkeypatch):
    from deckyscaler.infrastructure import processes

    game = steam_library.add_game("1234", "Wrapped")
    exe = str(game / "Game.exe")
    wrapper = LaunchWrapper(home, {"SteamAppId": "1234"})
    lines = [f"{os.getpid()} 51 python -m deckyscaler patch -- {exe}", f"51 50 bash patch {exe}", f"50 1 steam {exe}"]
    monkeypatch.setattr(processes.subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, "\n".join(lines)))
    wrapper.patch([exe], "dxgi.dll")
    lines.append(f"75 51 wine {exe}")
    with pytest.raises(WrapperError, match="Close the game"):
        wrapper.unpatch([exe])
    lines.pop()
    wrapper.unpatch([exe])
    assert not (game / "DECKYSCALER_PATCH").exists()


def test_the_wrapper_leaves_a_game_already_patched_the_same_way_untouched(plugin_home, home, tmp_path):
    from deckyscaler.application.launch_wrapper import LaunchWrapper

    game = make_game_dir(tmp_path / "games" / "Again Game")
    command = [str(game / "Game.exe")]
    LaunchWrapper(home, {}).patch(command, "dxgi.dll", STABLE)
    marker_path = game / "DECKYSCALER_PATCH"
    first = (marker_path.stat().st_mtime_ns, marker_path.read_text(), os.readlink(game / "dxgi.dll"))

    LaunchWrapper(home, {}).patch(command, "dxgi.dll")

    assert (marker_path.stat().st_mtime_ns, marker_path.read_text(), os.readlink(game / "dxgi.dll")) == first


def test_the_wrapper_brings_in_a_file_its_version_got_back_after_the_game_was_patched(plugin_home, home, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Mended Game")
    command = [str(game / "Game.exe")]
    kept = plugin_home / "library" / "versions" / STABLE / "files" / "libxess.dll"
    aside = tmp_path / "libxess.dll"
    kept.replace(aside)  # the version lost a file it doesn't need to patch
    LaunchWrapper(home, {}).patch(command, "dxgi.dll", STABLE)
    assert not (game / "libxess.dll").exists()

    aside.replace(kept)  # Download again brought it back
    LaunchWrapper(home, {}).patch(command, "dxgi.dll")

    assert os.readlink(game / "libxess.dll") == str(kept)


def test_the_wrapper_patches_again_when_anything_differs(plugin_home, home, tmp_path):
    from deckyscaler.application.launch_wrapper import LaunchWrapper

    game = make_game_dir(tmp_path / "games" / "Changed Game")
    command = [str(game / "Game.exe")]
    wrapper = LaunchWrapper(home, {})
    wrapper.patch(command, "dxgi.dll", STABLE)

    wrapper.patch(command, "winmm.dll")  # another proxy name
    assert (game / "winmm.dll").is_symlink() and not (game / "dxgi.dll").exists()

    wrapper.patch(command, "winmm.dll", NIGHTLY)  # another version
    assert json.loads((game / "DECKYSCALER_PATCH").read_text())["optiscaler_version"] == NIGHTLY

    (game / "winmm.dll").unlink()  # a placed file went missing
    wrapper.patch(command, "winmm.dll")
    assert (game / "winmm.dll").is_symlink()

    (game / "OptiScaler.ini").write_text("[Mine]\n")
    wrapper.patch(command, "winmm.dll", reset_ini=True)  # asked to reset the ini
    assert (game / "OptiScaler.ini").read_text() != "[Mine]\n"
