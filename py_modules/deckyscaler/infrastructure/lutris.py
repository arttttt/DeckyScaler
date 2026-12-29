"""Read exact Lutris database entries and the corresponding game configurations."""

from __future__ import annotations

import configparser
import shlex
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from deckyscaler.domain import lutris
from deckyscaler.domain.launch_target import Candidate, Discovery
from deckyscaler.infrastructure import epic as epic_library
from deckyscaler.infrastructure import lutris_config
from deckyscaler.infrastructure.launcher_files import verified_exe


def _database(data: Path, config: Path) -> Path:
    settings = configparser.ConfigParser(interpolation=None)
    try:
        settings.read_string((config / "lutris.conf").read_text(encoding="utf-8"))
    except FileNotFoundError:
        pass
    path = settings.get("lutris", "pga_path", fallback="")
    db = Path(path) if path else data / "pga.db"
    if not db.is_absolute() or not db.is_file():
        raise ValueError("Missing Lutris database")
    return db.resolve(strict=True)


def _entries(db: Path, game_id: str) -> list:
    import sqlite3

    # Never create journal files or ignore pending changes in a live database.
    if any(Path(f"{db}-{suffix}").exists() for suffix in ("wal", "journal")):
        raise ValueError("Busy Lutris database")
    try:
        with closing(sqlite3.connect(f"{db.as_uri()}?mode=ro&immutable=1", uri=True)) as connection:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(games)")}
            service = "CASE WHEN service = 'egs' THEN service_id END" if {"service", "service_id"} <= columns else "NULL"
            return connection.execute(
                f"SELECT id, name, directory, configpath, {service} FROM games WHERE installed = 1 AND runner = 'wine' "
                "AND (? = '' OR id = ?) ORDER BY id", (game_id, game_id)
            ).fetchall()
    except sqlite3.Error as exc:
        raise ValueError("Invalid Lutris database") from exc


def _expanded(path: str, home: Path) -> str:
    return str(home / path[2:]) if path.startswith("~/") else path


def _game(home: Path, config: Path, db: Path, row: tuple, selected: str | None) -> Discovery:
    game_id, name, directory, key, epic_id = row
    if not isinstance(game_id, int) or not isinstance(name, str) or not isinstance(directory, str):
        raise ValueError("Invalid Lutris entry")
    if not isinstance(key, str) or not key or Path(key).name != key or key == "..":
        raise ValueError("Invalid configpath")
    path = config / "games" / f"{key}.yml"
    game, configs = lutris_config.parse(path.read_text(encoding="utf-8"))
    directory = _expanded(directory, home)
    prefix = _expanded(game.get("prefix", ""), home)
    candidates, issues = [], []
    for variant, launch in lutris.variants(game, configs, selected).items():
        exe = _expanded(launch.get("exe", ""), home)
        source = lutris.source(exe, launch)
        if source == "lutris_epic":
            client = Path(directory) / exe.replace("\\", "/")
            if not client.is_absolute() or not client.is_file() or not Path(prefix).is_absolute():
                issues.append(f"Check the Epic client and Wine prefix for Lutris game {game_id}.")
                continue
            result = epic_library.shortcut(home, "", prefix, client, shlex.split(launch.get("args", "")), epic_id)
            route = f"{game_id}/{variant}" if variant else str(game_id)
            candidates.extend(
                replace(candidate, source=source, instance=str(db), variant=route) for candidate in result.candidates
            )
            issues.extend(result.issues)
            continue
        target = verified_exe(directory, exe) if source else None
        if not target:
            issues.append(f"Choose the game executable manually for Lutris game {game_id}.")
            continue
        candidates.append(Candidate(
            source, str(db), str(game_id), name, str(Path(directory).resolve(strict=True)), str(target),
            prefix, variant,
        ))
    return Discovery(tuple(candidates), tuple(issues))


def games(home: Path, launch: lutris.Launch | None = None) -> Discovery:
    candidates, issues, read = [], [], []
    sandbox = home / ".var" / "app" / lutris.FLATPAK
    for flatpak, data, config in (
        (False, home / ".local/share/lutris", home / ".config/lutris"),
        (True, sandbox / "data/lutris", sandbox / "config/lutris"),
    ):
        if launch and launch.flatpak != flatpak:
            continue
        if not launch and not data.exists() and not config.exists():
            continue
        try:
            if not config.is_dir():
                config = data
            db = _database(data, config)
            rows = _entries(db, launch.game_id if launch else "")
        except (OSError, RuntimeError, ValueError, ImportError, configparser.Error):
            issues.append(f"Could not read the Lutris database for {config}. Choose a game folder manually.")
            continue
        read.append(str(db))
        if launch and not rows:
            issues.append("The shortcut does not identify an installed Lutris Wine game.")
        for row in rows:
            try:
                result = _game(home, config, db, row, launch.variant if launch else None)
            except (OSError, RuntimeError, ValueError):
                issues.append(f"Could not read the launch configuration for Lutris game {row[0]}.")
                continue
            candidates.extend(result.candidates)
            issues.extend(result.issues)
    return Discovery(tuple(candidates), tuple(issues), tuple(read))
