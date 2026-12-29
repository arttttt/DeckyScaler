"""Read-only checks shared by launcher discovery and explicit EXE selection."""

from __future__ import annotations

import json
import os
from pathlib import Path

from deckyscaler.domain import epic
from deckyscaler.domain.launch_target import game_executable, store_path


def read_object(path: Path) -> dict:
    """Keep an absent or damaged library distinct from a successfully read empty one."""
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    return data


def store_directory(directory: Path) -> bool:
    return store_path(str(directory)) or any(child.name.lower() == epic.CLIENT for child in directory.iterdir())


def verified_exe(install: str, exe: str) -> Path | None:
    if not isinstance(install, str) or not isinstance(exe, str) or not Path(install).is_absolute():
        return None
    try:
        root = Path(install)
        path = root / exe.replace("\\", "/")
        if not game_executable(root, path):
            return None
        real = path.resolve(strict=True)
        if (game_executable(root.resolve(strict=True), real) and real.is_file() and os.access(real, os.R_OK)
                and not store_directory(real.parent)):
            return real
    except (OSError, RuntimeError, ValueError):
        pass
    return None
