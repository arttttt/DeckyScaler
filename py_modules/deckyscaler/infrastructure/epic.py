"""Read classic Epic .item manifests from one Wine prefix at a time."""

from __future__ import annotations

from pathlib import Path

from deckyscaler.domain import epic
from deckyscaler.domain.launch_target import Candidate, Discovery
from deckyscaler.infrastructure import steam
from deckyscaler.infrastructure.launcher_files import read_object, verified_exe

_MANIFESTS = Path("drive_c/ProgramData/Epic/EpicGamesLauncher/Data/Manifests")
_PREVIEW = "drive_c/users/*/AppData/Local/com.epicgames.eglv2/installations.jsonl"


def _prefix(folder: Path) -> Path:
    if not folder.is_absolute():
        raise ValueError("Expected an absolute Wine prefix")
    if (folder / "pfx/drive_c").is_dir():
        if (folder / "drive_c").is_dir():
            raise ValueError("Ambiguous Wine prefix")
        folder /= "pfx"
    return folder.resolve(strict=True)


def _game(prefix: Path, item: dict) -> Candidate:
    location, executable = item.get("InstallLocation"), item.get("LaunchExecutable")
    if not isinstance(location, str) or not isinstance(executable, str):
        raise ValueError("Missing game location")
    drive, parts = epic.location(location)
    device = prefix / "dosdevices" / drive
    install = device.joinpath(*parts).resolve(strict=True)
    exe = verified_exe(str(install), executable)
    if exe is None:
        raise ValueError("Missing game EXE")
    title = item.get("DisplayName")
    name = title if isinstance(title, str) and title else item["AppName"]
    return Candidate("epic", str(prefix), item["AppName"], name, str(install), str(exe), str(prefix))


def games(folder: Path, args: list[str], expected_id: str | None = None) -> Discovery:
    try:
        selected = epic.launch_id(args)
        if expected_id and (not selected or selected[-1] != expected_id):
            return Discovery(issues=("The Lutris game and Epic launch ID disagree. Check the game configuration.",))
        prefix = _prefix(folder)
        if next(prefix.glob(_PREVIEW), None):
            return Discovery(issues=("Epic Games Launcher Preview needs manual game folder selection.",))
        paths = sorted((prefix / _MANIFESTS).iterdir())
    except (OSError, RuntimeError, ValueError):
        return Discovery(issues=("Check the classic Epic launch and choose its Wine or Proton prefix.",))
    candidates, issues = [], []
    for path in paths:
        if path.suffix.lower() != ".item":
            continue
        try:
            item = read_object(path)
            if epic.matches(item, selected) and epic.installed_game(item):
                candidates.append(_game(prefix, item))
        except (OSError, RuntimeError, ValueError):
            issues.append("Could not verify an Epic installation. Check the game files and drive mapping.")
    if selected and len(candidates) != 1:
        issues.append("The Epic shortcut does not identify a single installed game. Check the game and prefix.")
    if not candidates and not issues and any(path.suffix.lower() == ".item" for path in paths):
        issues.append("No completed base game could be verified in this Epic prefix.")
    return Discovery(tuple(candidates), tuple(dict.fromkeys(issues)), (str(prefix),))


def known_games(home: Path) -> Discovery:
    folders = [home / ".wine"]
    for library in steam.library_paths(home):
        folders.extend(sorted((library / "steamapps/compatdata").glob("*/pfx")))
    return Discovery.combine(*(games(path, []) for path in folders if (path / _MANIFESTS).is_dir()))


def shortcut(
    home: Path, appid: str, prefix: str, client: Path, args: list[str], expected_id: str | None = None,
) -> Discovery:
    """A shortcut may point inside the client prefix, specify it, or use Steam's compatdata."""
    try:
        folders = [Path(prefix)] if prefix else []
        for arg in args:
            if arg.startswith(("WINEPREFIX=", "STEAM_COMPAT_DATA_PATH=")):
                folders.append(Path(arg.partition("=")[2]))
        if client.is_absolute():
            folders.extend(parent.parent for parent in client.parents if parent.name == "drive_c")
        if not folders:
            folders = [library / "steamapps/compatdata" / appid / "pfx" for library in steam.library_paths(home)]
            folders = [path for path in folders if path.is_dir()]
        prefixes = {_prefix(path) for path in folders}
        if len(prefixes) == 1:
            return games(prefixes.pop(), args, expected_id)
    except (OSError, RuntimeError, ValueError):
        pass
    return Discovery(issues=("Choose the Wine or Proton prefix for this Epic shortcut.",))
