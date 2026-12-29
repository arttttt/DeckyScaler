"""Characterization tests for the launch-option wrappers in ~/deckyscaler.

`patch` (defaults/assets/patch.sh) patches the game on every launch and then
starts it; `unpatch` unpatches and starts it. Both are bash for
SteamOS-like Linux (bash 5, GNU coreutils), so these tests run on Linux only —
CI runs them on every PR.

Each scenario runs the real scripts against the fake ~/deckyscaler (which carries
the plugin's Python core, as an install does) with stubs for zenity, logger and
python on PATH. In launch mode the "game" is a recorder that
writes the environment and arguments the wrapper started it with. Results are
compared with golden files, like the Python patch scenarios.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO_ROOT, game_file, install_tools, make_game_dir, run, write
from golden import assert_golden, describe_tree, normalize_result

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="the wrappers target Linux (bash 5, GNU sed)")

RECORDER = """#!/usr/bin/env bash
{
  echo "WINEDLLOVERRIDES=${WINEDLLOVERRIDES-<unset>}"
  echo "SteamDeck=${SteamDeck-<unset>}"
  printf 'arg=%s\\n' "$@"
} > "$RECORD_FILE"
"""


@pytest.fixture
def tools(tmp_path) -> Path:
    """Stand-ins for zenity, logger and tee, and one python for both `python` and `python3`.

    The tee stand-in sends the scripts' log (meant for /tmp) into the test's own directory.
    """
    return install_tools(tmp_path / "tools", {
        "tee": f'#!/usr/bin/env bash\nexec "{shutil.which("tee")}" -a "{tmp_path / "wrapper.log"}"\n',
        "zenity": "#!/usr/bin/env bash\nexit 0\n",
        "logger": "#!/usr/bin/env bash\nexit 0\n",
        "python": f'#!/usr/bin/env bash\nexec "{sys.executable}" "$@"\n',
        "python3": f'#!/usr/bin/env bash\nexec "{sys.executable}" "$@"\n',
        "launch-recorder": RECORDER,
    })


@pytest.fixture
def wrapper_home(plugin_home) -> Path:
    """~/deckyscaler with the real launch scripts in it, as installing a library version leaves it."""
    for installed, source in (
        ("patch", "patch.sh"),
        ("unpatch", "unpatch.sh"),
    ):
        shutil.copy2(REPO_ROOT / "defaults" / "assets" / source, plugin_home / installed)
        (plugin_home / installed).chmod(0o755)
    return plugin_home


class Wrapper:
    def __init__(self, home: Path, plugin_home: Path, tools: Path, tmp_path: Path):
        self.home, self.plugin_home, self.tools, self.tmp_path = home, plugin_home, tools, tmp_path
        self.record_file = tmp_path / "launch-record.txt"

    def run(self, script: str, *args: str, env: dict[str, str] | None = None) -> dict:
        """Run a wrapper script; returns its exit code and, in launch mode, what the game received."""
        self.record_file.unlink(missing_ok=True)
        result = subprocess.run(
            ["bash", str(self.plugin_home / script), *args],
            env={
                "HOME": str(self.home),
                "PATH": f"{self.tools}:/usr/local/bin:/usr/bin:/bin",
                "RECORD_FILE": str(self.record_file),
                **(env or {}),
            },
            capture_output=True,
            text=True,
            timeout=60,
        )
        observed: dict = {"exit_code": result.returncode}
        if self.record_file.exists():
            observed["game_launched_with"] = self.record_file.read_text().splitlines()
        return normalize_result(observed, self.tmp_path)

    def launch(self, script: str, game_exe: Path, env: dict[str, str] | None = None) -> dict:
        """Steam launch mode: `<wrapper> %command%`, with the recorder standing in for the game."""
        return self.run(script, str(self.tools / "launch-recorder"), str(game_exe), "-dx12", env=env)


@pytest.fixture
def wrapper(home, wrapper_home, tools, tmp_path) -> Wrapper:
    return Wrapper(home, wrapper_home, tools, tmp_path)


def scenario(name: str, game: Path, steps: list[tuple[str, dict]]) -> None:
    assert_golden(name, [{"step": step, **observed} for step, observed in steps] + [{"final_tree": describe_tree(game)}])


# ── plugin_home (patch on launch) ──────────────────────────────────────────────────


def test_patch_standalone_then_uninstall(wrapper, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Clean Game")
    patched = wrapper.run("patch", str(game / "Game.exe"))
    after_patch = describe_tree(game)
    unpatched = wrapper.run("unpatch", str(game / "Game.exe"))

    scenario(
        "wrapper_standalone_patch_then_uninstall",
        game,
        [("patch", {**patched, "tree": after_patch}), ("uninstall", unpatched)],
    )


def test_launch_mode_patches_then_starts_the_game_with_overrides(wrapper, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Launch Game")

    launched = wrapper.launch("patch", game / "Game.exe", env={"DLL": "winmm.dll", "WINEDLLOVERRIDES": "d3d11=n"})

    scenario("wrapper_launch_mode", game, [("launch", launched)])


def test_store_arguments_reach_the_game_without_being_logged(wrapper, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Store Game")
    argument = "-AUTH_PASSWORD=example-exchange-code"
    for script in ("patch", "unpatch"):
        result = wrapper.run(script, str(wrapper.tools / "launch-recorder"), str(game / "Game.exe"), argument)
        assert result["exit_code"] == 0
        assert f"arg={argument}" in result["game_launched_with"]
        assert "example-exchange-code" not in (tmp_path / "wrapper.log").read_text()


def test_game_shipped_files_across_patch_and_uninstall(wrapper, tmp_path):
    shipped = {
        name: game_file(name)
        for name in ("version.dll", "libxess.dll", "amd_fidelityfx_dx12.dll", "amdxcffx64.dll", "d3dcompiler_47.dll")
    }
    game = make_game_dir(tmp_path / "games" / "Shipping Game", {**shipped, "plugins/OtherMod.asi": game_file("OtherMod.asi")})

    patched = wrapper.run("patch", str(game / "Game.exe"), env={"DLL": "version.dll"})
    after_patch = describe_tree(game)
    unpatched = wrapper.run("unpatch", str(game / "Game.exe"))

    scenario(
        "wrapper_game_shipped_files",
        game,
        [("patch", {**patched, "tree": after_patch}), ("uninstall", unpatched)],
    )


def test_version_from_env_and_repatch_on_every_launch(wrapper, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Version Game")

    first = wrapper.run("patch", str(game / "Game.exe"), env={"DECKYSCALER_VERSION": "nightly-20261023"})
    after_nightly = describe_tree(game)
    second = wrapper.run("patch", str(game / "Game.exe"))  # no version: stays on the one the game is patched with

    scenario(
        "wrapper_version_and_repatch",
        game,
        [("patch nightly", {**first, "tree": after_nightly}), ("patch again without a version", second)],
    )


def test_a_version_missing_from_the_library_is_an_error_not_a_fallback(wrapper, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Missing Version Game")

    result = wrapper.run("patch", str(game / "Game.exe"), env={"DECKYSCALER_VERSION": "nightly-20260101"})

    assert result == {"exit_code": 1}
    assert "OptiScaler nightly-20260101 is not in the library." in (tmp_path / "wrapper.log").read_text()
    assert sorted(p.name for p in game.iterdir()) == ["Game.exe"]


def test_environment_overrides_leave_the_games_own_ini_untouched(wrapper, tmp_path):
    ini = b"[Upscalers]\nDx12Upscaler=auto\n\n[FrameGen]\nFGType=nukems\n\n[Menu]\nUseHQFont=auto\n"
    game = make_game_dir(tmp_path / "games" / "Ini Game", {"OptiScaler.ini": ini})

    patched = wrapper.run("patch", str(game / "Game.exe"), env={"Dx12Upscaler": "fsr31", "OptiScaler_Menu_UseHQFont": "true"})

    scenario("wrapper_existing_ini", game, [("patch", patched)])


def test_unreal_engine_layout_patches_the_binaries_directory(wrapper, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Unreal Game")
    write(game / "Engine" / "Binaries" / "ThirdParty" / "x.dll", game_file("x.dll"))
    write(game / "UnrealGame" / "Binaries" / "Win64" / "UnrealGame-Win64-Shipping.exe", game_file("shipping.exe"))

    patched = wrapper.run("patch", str(game / "Game.exe"))

    scenario("wrapper_unreal_layout", game, [("patch", patched)])


def test_a_launcher_command_patches_the_game_binarys_directory(wrapper, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Cyberpunk 2077")
    write(game / "REDprelauncher.exe", game_file("REDprelauncher.exe"))
    write(game / "bin" / "x64" / "Cyberpunk2077.exe", game_file("Cyberpunk2077.exe"))

    launched = wrapper.launch("patch", game / "REDprelauncher.exe")

    scenario("wrapper_launcher_remap", game, [("launch", launched)])


def test_a_directory_argument_and_a_reset_ini(wrapper, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Dir Game", {"OptiScaler.ini": b"[Menu]\nUseHQFont=auto\nMine=1\n"})

    kept = wrapper.run("patch", str(game))
    kept_ini = (game / "OptiScaler.ini").read_text()
    reset = wrapper.run("patch", str(game), env={"PRESERVE_INI": "false"})

    scenario("wrapper_directory_argument_and_reset_ini", game, [("patch", {**kept, "ini": kept_ini}), ("reset ini", reset)])


def test_steams_install_path_is_the_fallback_and_separators_are_dropped(wrapper, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Fallback Game")

    launched = wrapper.run(
        "patch", "--", str(wrapper.tools / "launch-recorder"), "run", env={"STEAM_COMPAT_INSTALL_PATH": str(game)}
    )

    scenario("wrapper_steam_install_path_fallback", game, [("launch", launched)])


def test_a_game_proxy_identical_to_ours(wrapper, plugin_home, tmp_path):
    ours = (plugin_home / "library" / "versions" / "stable-0.9.4" / "files" / "OptiScaler.dll").read_bytes()
    game = make_game_dir(tmp_path / "games" / "Proxy Game", {"dxgi.dll": ours})

    patched = wrapper.run("patch", str(game / "Game.exe"))

    scenario("wrapper_identical_proxy", game, [("patch", patched)])


def test_usage_errors(wrapper):
    assert wrapper.run("patch")["exit_code"] == 1
    assert wrapper.run("unpatch")["exit_code"] == 1


def test_missing_game_directory_is_an_error(wrapper, tmp_path):
    result = wrapper.run("patch", str(tmp_path / "nowhere" / "Game.exe"))

    assert result["exit_code"] == 1


# ── unpatch ──────────────────────────────────────────────────────────────────


def test_uninstaller_follows_unreal_layouts(wrapper, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Unreal Uninstall")
    write(game / "Engine" / "Binaries" / "ThirdParty" / "x.dll", game_file("x.dll"))
    write(game / "UnrealGame" / "Binaries" / "Win64" / "UnrealGame-Win64-Shipping.exe", game_file("shipping.exe"))
    wrapper.run("patch", str(game / "Game.exe"))

    unpatched = wrapper.run("unpatch", str(game / "Game.exe"))

    scenario("wrapper_uninstaller_unreal_layout", game, [("uninstall", unpatched)])


def test_uninstaller_refuses_to_run_on_the_bundle_itself(wrapper):
    result = wrapper.run("unpatch", str(wrapper.plugin_home / "Game.exe"))

    assert result["exit_code"] == 1
    assert (wrapper.plugin_home / "library" / "versions").is_dir()


def test_uninstaller_launch_mode_starts_the_game(wrapper, tmp_path):
    game = make_game_dir(tmp_path / "games" / "Uninstall Game")
    wrapper.run("patch", str(game / "Game.exe"), env={"DLL": "version.dll"})

    launched = wrapper.launch("unpatch", game / "Game.exe")

    scenario("wrapper_uninstaller_launch_mode", game, [("launch", launched)])


# ── one implementation behind both entry points ──────────────────────────────


def test_the_wrapper_and_the_plugin_patch_a_game_identically(wrapper, plugin, tmp_path):
    shipped = {"version.dll": game_file("version.dll"), "libxess.dll": game_file("libxess.dll")}
    by_wrapper = make_game_dir(tmp_path / "games" / "A" / "Game", shipped)
    by_plugin = make_game_dir(tmp_path / "games" / "B" / "Game", shipped)

    env = {"DLL": "winmm.dll", "DECKYSCALER_VERSION": "nightly-20261023"}
    wrapper.run("patch", str(by_wrapper / "Game.exe"), env=env)
    run(plugin.manual_patch_directory(str(by_plugin), "winmm.dll", "nightly-20261023"))

    wrapper_tree, plugin_tree = describe_tree(by_wrapper), describe_tree(by_plugin)
    # The one difference, by design: the wrapper's patch records that it patches the game at each start.
    assert wrapper_tree["DECKYSCALER_PATCH"].pop("through") == "wrapper"
    assert wrapper_tree == plugin_tree


def test_a_missing_python_is_reported_instead_of_guessed_around(wrapper, tmp_path):
    # Only bash, tee and the zenity/logger stubs: no python anywhere on PATH.
    bare = tmp_path / "bare-bin"
    bare.mkdir()
    (bare / "bash").symlink_to(shutil.which("bash"))
    for stub in ("tee", "zenity", "logger"):
        (bare / stub).symlink_to(wrapper.tools / stub)
    game = make_game_dir(tmp_path / "games" / "No Python Game")

    result = subprocess.run(
        [shutil.which("bash"), str(wrapper.plugin_home / "patch"), str(game / "Game.exe")],
        env={"HOME": str(wrapper.home), "PATH": str(bare)},
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 1
    assert "Python 3 is required" in result.stdout
    assert sorted(p.name for p in game.iterdir()) == ["Game.exe"]
