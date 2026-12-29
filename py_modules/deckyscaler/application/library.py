"""The OptiScaler library: list, install, remove and choose OptiScaler versions on the device."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from deckyscaler.domain import library
from deckyscaler.infrastructure import archive, processes
from deckyscaler.infrastructure.files import files_under, mutation, sha256
from deckyscaler.infrastructure.github_releases import Download, ListReleases, ReleasesUnavailable, Report
from deckyscaler.infrastructure.library_store import LibraryStore

log = logging.getLogger(__name__)



BUSY = "Another download into the OptiScaler library is still running: try again once it's done."
UNPACKER_GRACE = 30.0
"""How long the library waits, as the plugin loads, for an unpacker its last stop left running to end."""


def _error(message: str) -> dict:
    return {"status": "error", "message": message}


class Library:
    def __init__(
        self,
        plugin_home: Path,
        seven_zip: Path,
        list_releases: ListReleases,
        download: Download,
        report: Report,
        refresh_core: Callable[[], None],
        games_using: Callable[[str], library.Users] = lambda _version_id: library.Users(),
    ):
        self.plugin_home = plugin_home
        self.store = LibraryStore(plugin_home / "library")
        self.seven_zip = seven_zip
        self.list_releases = list_releases
        self.download = download
        self.report = report
        self.refresh_core = refresh_core
        """Puts the plugin's core and launch scripts into ~/deckyscaler; every install does it until the patching mechanism settles."""
        self.games_using = games_using
        """The games keeping a version; it can't be removed while there are any."""

    def _published(self, channel: str) -> list[library.Available]:
        return library.available(channel, self.list_releases(library.CHANNELS[channel].repository))

    def clear_interrupted(self) -> None:
        """Remove what an install the plugin's stop cut short left in the library, and settle a replace it cut
        short: the old copy comes back when no new one took its place. An unpacker that outlived the plugin's stop
        is given a while to end first, or it would write on after the clear; an install going on is left alone."""
        processes.wait_while_running(str(self.store.partial_dir), UNPACKER_GRACE)
        with mutation(self.plugin_home):
            self.store.clear_when_idle()

    def keep_file_lists(self) -> None:
        """Give each version installed before the library kept file lists the list of what it holds now."""
        with mutation(self.plugin_home):
            for entry in self.store.installed():
                if library.lacks_file_list(entry):
                    self.store.rewrite_entry(library.with_file_list(entry, self.store.files_of(entry.id)))

    def installed(self) -> dict:
        """The versions games can be patched with, newest first; what is left of the damaged ones, to remove; and
        what all of it takes on disk."""
        entries = library.newest_first(self.store.installed())
        sizes = {entry.id: self.store.size(entry.id) for entry in entries}
        damaged = [library.damaged_json(name, self.store.size(name)) for name, _ in self.store.damaged()]
        return {
            "versions": [
                library.choice_json(entry, sizes[entry.id], self.store.incomplete(entry))
                for entry in entries
            ],
            "damaged": damaged,
            "installed_bytes": sum(sizes.values()) + sum(item["size"] for item in damaged),
        }

    def versions(self, channel: str) -> dict:
        """A channel's versions: installed ones (also those upstream no longer lists), then the rest."""
        if channel not in library.CHANNELS:
            return _error(f"Unknown channel: {channel}")
        installed = self.store.installed()
        sizes = {entry.id: self.store.size(entry.id) for entry in installed}
        try:
            published = self._published(channel)
            listing_error = None
        except ReleasesUnavailable as exc:
            log.error(f"Listing OptiScaler {channel} releases failed: {exc}")
            published, listing_error = [], str(exc)
        rows = library.catalog([entry for entry in installed if entry.channel == channel], published, sizes)
        return {
            "status": "success",
            "versions": [row.__dict__ for row in rows],
            "listing_error": listing_error,
        }

    def install(self, channel: str, version_id: str) -> dict:
        """Download, verify, unpack and check a version, then add it to the library in one step.

        Anything that goes wrong leaves the library as it was.
        """
        if channel not in library.CHANNELS:
            return _error(f"Unknown channel: {channel}")
        if any(entry.id == version_id for entry in self.store.installed()):
            return _error(f"{version_id} is already in the library.")
        return self._fetch(channel, version_id, replacing=False)

    def reinstall(self, version_id: str) -> dict:
        """Download a version in the library again and swap it in, for a copy that went bad.

        Anything that goes wrong keeps the copy the library has.
        """
        entry = next((e for e in self.store.installed() if e.id == version_id), None)
        if entry is None:
            return _error(f"{version_id} is not in the library.")
        return self._fetch(entry.channel, version_id, replacing=True)

    def _fetch(self, channel: str, version_id: str, replacing: bool) -> dict:
        try:
            version = next((v for v in self._published(channel) if v.id == version_id), None)
        except ReleasesUnavailable as exc:
            return _error(str(exc))
        if version is None:
            return _error(f"{version_id} is no longer published. Check again.")
        if version.unsupported:
            return _error(f"{version_id} can't be downloaded now. Check again.")
        if self.store.free_bytes() < library.space_needed(version.size):
            needed = library.space_needed(version.size) // 1_000_000
            return _error(f"Not enough free space: installing {version_id} needs about {needed} MB.")

        with self.store.assembling() as free:
            if not free:
                return _error(BUSY)
            try:
                stage = self.store.staging(version_id)
                archive_path = stage.parent / f"{version_id}.7z"
                self.download(version.url, archive_path, lambda got, total: self.report(version_id, got, total))
                if sha256(archive_path) != version.sha256:
                    return _error(f"The {version_id} download did not match its checksum. Try again.")
                files = stage / library.FILES_DIRNAME
                archive.extract_7z(self.seven_zip, archive_path, files)
                family = library.family_of(version.version)
                unpacked = files_under(files)
                missing = library.missing_files(family, unpacked) if family else {"a known layout"}
                if missing:
                    return _error(f"The {version_id} archive lacks {', '.join(sorted(missing))}; not added.")
                installed = library.entry(version, datetime.now(timezone.utc).isoformat(), unpacked)
                installed = self.store.verified_entry(stage, installed)
                with mutation(self.plugin_home):
                    if replacing and version_id not in self.store.listed():
                        return _error(f"{version_id} was removed while it downloaded again: download it to add it back.")
                    (self.store.replace if replacing else self.store.commit)(stage, installed)
            except (ReleasesUnavailable, RuntimeError, OSError) as exc:
                log.error(f"Installing {version_id} failed: {exc}")
                return _error(f"Installing {version_id} failed: {exc}")
        log.info(f"{'Reinstalled' if replacing else 'Installed'} OptiScaler {version_id}")
        message = f"OptiScaler {version.version} is {'downloaded again' if replacing else 'installed'}."
        try:
            self.refresh_core()
        except OSError as exc:
            # The version is in the library either way; only the launch scripts may be stale.
            log.warning(f"Refreshing the core in ~/deckyscaler after installing {version_id} failed: {exc}")
            message += f" Updating the launch scripts in ~/deckyscaler failed: {exc}"
        return {"status": "success", "id": version_id, "message": message}

    def _removal_refused(self, version_id: str) -> str | None:
        return library.removal_refused(version_id, self.store.listed(), self.games_using(version_id))

    def removal(self, version_id: str) -> dict:
        """Why a version, or what is left of a damaged one, can't be removed (None when it can), asked before the
        user confirms removing it."""
        return {"status": "success", "refused": self._removal_refused(version_id)}

    def remove(self, version_id: str) -> dict:
        try:
            with mutation(self.plugin_home):
                refused = self._removal_refused(version_id)
                if refused:
                    return _error(refused)
                self.store.remove(version_id)
        except OSError as exc:
            return _error(f"Removing {version_id} failed: {exc}")
        return {"status": "success", "message": f"{version_id} is removed."}
