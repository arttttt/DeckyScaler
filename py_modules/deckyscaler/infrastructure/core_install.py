"""The plugin's own files in ~/deckyscaler: its Python core and the launch scripts Steam runs."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from deckyscaler.domain import bundle
from deckyscaler.infrastructure.files import mutation

CORE_SOURCE = Path(__file__).resolve().parents[1]
"""The deckyscaler package this plugin runs; ~/deckyscaler gets a copy so the launch scripts can run it."""


def refresh_core(plugin_home: Path, assets_dir: Path) -> None:
    """Stage the whole release before replacing any installed file. Keep backups if rollback fails."""
    try:
        with mutation(plugin_home):
            _refresh(plugin_home, assets_dir)
    except OSError as exc:
        raise OSError(f"The launch wrapper may be out of date. Reload DeckyScaler to retry. {exc}") from exc


def _refresh(plugin_home: Path, assets_dir: Path) -> None:
    stage = Path(tempfile.mkdtemp(dir=plugin_home, prefix=".core-"))
    old = stage / "old"
    published = []
    keep = False
    try:
        old.mkdir()
        shutil.copytree(CORE_SOURCE, stage / bundle.CORE_PACKAGE, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for name, source in bundle.LAUNCHER_SCRIPTS.items():
            shutil.copy2(assets_dir / source, stage / name)
            (stage / name).chmod(0o755)
        for name in (bundle.CORE_PACKAGE, *bundle.LAUNCHER_SCRIPTS):
            target = plugin_home / name
            if target.is_symlink() or target.exists():
                target.replace(old / name)
            published.append(name)
            (stage / name).replace(target)
    except BaseException:
        # A cancellation during publication needs the same rollback as an I/O failure.
        keep = True
        failed = False
        for name in reversed(published):
            target, backup = plugin_home / name, old / name
            try:
                if target.is_symlink() or target.exists():
                    target.replace(stage / name)
                if backup.is_symlink() or backup.exists():
                    backup.replace(target)
            except OSError:
                failed = True
        if failed:
            raise OSError(f"Could not restore every file. Check the previous installation in {old}.")
        keep = False
        raise
    finally:
        if not keep:
            shutil.rmtree(stage, ignore_errors=True)
