import { describe, expect, it } from "vitest";
import type { InstalledLibrary } from "../api";
import { GameStatus, fsr4Line, gameToShow, toneColor, gamePageKind, gamePageTitle, gamePickerView, gameVersionLine, quickPatchWith, libraryReady, patchButton, patchChoice, steamGameView } from "./patching";

const LIBRARY: InstalledLibrary = {
  damaged: [],
  installed_bytes: 500_000_000,
  versions: [
    {
      id: "nightly-20261023",
      version: "10.0.0-pre1",
      channel: "nightly",
      date: "20261023",
      size: 300_000_000,
      libraries: true,
      incomplete: false,
    },
    {
      id: "stable-0.9.4",
      version: "0.9.4",
      channel: "stable",
      date: "20260718",
      size: 200_000_000,
      libraries: false,
      incomplete: false,
    },
  ],
};

describe("patch button", () => {
  it("patches with an installed OptiScaler and says why not without one", () => {
    expect(patchButton(true, "Patch with dxgi.dll")).toEqual({ label: "Patch with dxgi.dll", enabled: true });
    expect(patchButton(false, "Patch with dxgi.dll")).toEqual({
      label: "Patch: no OptiScaler version installed",
      enabled: false,
    });
  });
});

describe("library readiness", () => {
  it("is unknown until the library answers, then whether any version is installed", () => {
    expect(libraryReady(null)).toBeNull();
    expect(libraryReady({ versions: [], damaged: [], installed_bytes: 0 })).toBe(false);
    expect(libraryReady(LIBRARY)).toBe(true);
  });
});

describe("patch choice", () => {
  it("starts on the newest version", () => {
    const view = patchChoice(LIBRARY, null);

    expect(view.versionId).toBe("nightly-20261023");
    expect(view.versionOptions).toEqual([
      { data: "nightly-20261023", label: "10.0.0-pre1 · 2026-10-23 (nightly)" },
      { data: "stable-0.9.4", label: "0.9.4 · 2026-07-18 (stable)" },
    ]);
    expect(view.ready).toBe(true);
    expect(view.versionHint).toBeNull();
    expect(view.patchWith).toBe("nightly-20261023");
  });

  it("keeps a picked version while it is installed", () => {
    expect(patchChoice(LIBRARY, "stable-0.9.4").patchWith).toBe("stable-0.9.4");
    const incomplete = { ...LIBRARY, versions: [{ ...LIBRARY.versions[0], incomplete: true }] };
    expect(patchChoice(incomplete, null).versionOptions[0].label).toBe("10.0.0-pre1 · 2026-10-23 (nightly, incomplete)");
  });

  it("says whether the version a patch uses takes the user's libraries", () => {
    expect(patchChoice(LIBRARY, null).takesLibraries).toBe(true);
    expect(patchChoice(LIBRARY, "stable-0.9.4").takesLibraries).toBe(false);
    expect(patchChoice(null, null).takesLibraries).toBe(false);
  });

  it("falls back to the newest when the picked version is gone", () => {
    expect(patchChoice(LIBRARY, "nightly-20250101").versionId).toBe("nightly-20261023");
  });

  it("offers nothing and says where to get a version when the library is empty", () => {
    for (const library of [null, { versions: [], damaged: [], installed_bytes: 0 }]) {
      const view = patchChoice(library, "stable-0.9.4");
      expect(view).toMatchObject({ versionId: null, ready: false, versionOptions: [], patchWith: "" });
      expect(view.versionHint).toMatch(/Open DeckyScaler → OptiScaler/);
    }
  });
});

describe("game version line", () => {
  it("names what a patched game runs and a newer build of its channel", () => {
    const patched = { patched: true, optiscaler_version: "nightly-20261023" };

    expect(gameVersionLine(patched)).toBe("nightly-20261023");
    expect(gameVersionLine({ ...patched, newer_version: "nightly-20261101" })).toBe(
      "nightly-20261023. nightly-20261101 is in the library; choose it and patch again to update.",
    );
    expect(gameVersionLine({ ...patched, lacks_version_files: true })).toBe(
      "nightly-20261023. This version has files the patch lacks; patch again to add them.",
    );
    expect(gameVersionLine({ ...patched, newer_version: "nightly-20261101", lacks_version_files: true })).toBe(
      "nightly-20261023. nightly-20261101 is in the library; choose it and patch again to update. " +
        "This version has files the patch lacks; patch again to add them.",
    );
    expect(gameVersionLine({ ...patched, version_incomplete: true })).toBe(
      "nightly-20261023. This version is missing files; download it again from the OptiScaler page.",
    );
    expect(gameVersionLine({ patched: true })).toBe("Unknown version");
    expect(gameVersionLine({ patched: false })).toBeNull();
    expect(gameVersionLine(null)).toBeNull();
  });
});

describe("steam game view", () => {
  it("uses launcher discovery only after Steam reports an unknown game", () => {
    expect(gamePageKind(null)).toBe("loading");
    expect(gamePageKind({ status: "error", install_found: false })).toBe("steam");
    expect(gamePageKind({ status: "success", name: "Away", install_found: false })).toBe("steam");
    expect(gamePageKind({ status: "success", install_found: false })).toBe("shortcut");
  });

  const base = { gameSelected: true, statusLoading: false, busy: null, dllName: "dxgi.dll", ready: true };
  const patched: GameStatus = {
    status: "success", install_found: true, patched: true, dll_name: "dxgi.dll",
    optiscaler_version: "stable-0.9.4",
  };

  it("warns when a shared version changed even though the game still has its proxy", () => {
    const view = steamGameView({ ...base, status: { ...patched, version_changed: true } });
    expect(view.status.tone).toBe("warning");
    expect(view.versionLine).toContain("Download again");
  });

  it("offers patching an unpatched game and reinstalling or switching a patched one", () => {
    const unpatched = steamGameView({ ...base, status: { status: "success", install_found: true, patched: false } });
    expect(unpatched).toMatchObject({
      status: { text: "Not patched", tone: "neutral" }, versionLine: null,
      patch: { label: "Patch with dxgi.dll", enabled: true }, unpatchVisible: false,
    });

    expect(steamGameView({ ...base, status: patched })).toMatchObject({
      status: { text: "Patched (dxgi.dll)", tone: "good" }, versionLine: "stable-0.9.4",
      patch: { label: "Reinstall (dxgi.dll)", enabled: true }, unpatchVisible: true,
      unpatch: { label: "Unpatch this game", enabled: true },
    });

    expect(steamGameView({ ...base, dllName: "winmm.dll", status: patched })).toMatchObject({
      status: { text: "Patched (dxgi.dll) — switch available", tone: "warning" },
      patch: { label: "Switch to winmm.dll" },
    });
  });

  it("asks to patch again a game an earlier DeckyScaler set up for AMD's FSR 4 driver DLL, and says why", () => {
    const earlier: GameStatus = { ...patched, earlier_fsr4: true };

    expect(steamGameView({ ...base, status: earlier })).toMatchObject({
      status: { text: "Patched (dxgi.dll) — patch it again", tone: "warning" },
      versionLine:
        "stable-0.9.4. Patched by an earlier DeckyScaler, set up for AMD's FSR 4 driver DLL through Proton: patch it again " +
        "to take that out. OptiScaler brings FSR 4 itself.",
      patch: { label: "Reinstall (dxgi.dll)", enabled: true },
    });
    expect(steamGameView({ ...base, dllName: "winmm.dll", status: earlier }).status.text).toBe(
      "Patched (dxgi.dll) — patch it again",
    );
  });

  it("offers repairing a damaged record, and no unpatch until then", () => {
    const damaged: GameStatus = { status: "success", install_found: true, patched: true, dll_name: null, record: "damaged" };
    expect(steamGameView({ ...base, status: damaged })).toMatchObject({
      status: { text: "Patched, but its record is damaged: repair it", tone: "warning" },
      patch: { label: "Repair (dxgi.dll)", enabled: true },
      unpatchVisible: false,
    });
    expect(steamGameView({ ...base, dllName: "winmm.dll", status: damaged }).patch.label).toBe("Repair (winmm.dll)");
  });

  it("says an older Decky Framegen patched a game, which Unpatch resets", () => {
    const upstream: GameStatus = { status: "success", install_found: true, patched: true, dll_name: null, record: "upstream" };
    expect(steamGameView({ ...base, status: upstream })).toMatchObject({
      status: { text: "Patched by Decky Framegen", tone: "warning" },
      unpatchVisible: true,
    });
  });

  it("tells a game the launch wrapper patches at each launch", () => {
    expect(steamGameView({ ...base, status: { ...patched, by_wrapper: true } }).versionLine).toBe(
      "stable-0.9.4. Patched at each launch by the launch wrapper.",
    );
    expect(steamGameView({ ...base, status: patched }).versionLine).toBe("stable-0.9.4");
  });

  it("tells to verify the game before unpatching when a backup is gone", () => {
    expect(steamGameView({ ...base, status: { ...patched, lost_backups: ["dxgi.dll", "libxess.dll"] } }).versionLine).toBe(
      "stable-0.9.4. The backup of dxgi.dll, libxess.dll is gone: Unpatch can't put the game's own back. Verify the game's files in Steam first.",
    );
  });

  it("tells the game's own proxy is back, after a verify", () => {
    expect(steamGameView({ ...base, status: { ...patched, proxy_taken_back: true } }).versionLine).toBe(
      "stable-0.9.4. The game's own dxgi.dll is back, after a verify or an update: patch it again.",
    );
  });

  it("tells files of the patch gone or changed since", () => {
    expect(steamGameView({ ...base, status: { ...patched, changed_files: ["OptiScaler/libxess.dll"] } }).versionLine).toBe(
      "stable-0.9.4. Some of its files are gone or changed since the patch; patch again to put them back.",
    );
  });

  it("names the user's libraries a patched game has", () => {
    const withLibraries: GameStatus = { ...patched, libraries: [{ slot: "frame-generation", id: "anr", label: "ANR V.B19" }] };

    expect(steamGameView({ ...base, status: withLibraries }).librariesLine).toBe("Frame generation: ANR V.B19");
    expect(steamGameView({ ...base, status: patched }).librariesLine).toBeNull();
    expect(steamGameView({ ...base, status: { ...withLibraries, patched: false } }).librariesLine).toBeNull();
    expect(steamGameView({ ...base, statusLoading: true, status: withLibraries }).librariesLine).toBeNull();
  });

  it("holds patching without an install, a game, a library version, or while busy", () => {
    expect(steamGameView({ ...base, status: { status: "success", install_found: false } })).toMatchObject({
      status: { text: "Install not found", tone: "warning" }, patch: { label: "Install not found", enabled: false },
    });
    expect(steamGameView({ ...base, gameSelected: false, status: null })).toMatchObject({
      status: { text: "—" }, patch: { label: "Patch this game", enabled: false }, unpatchVisible: false,
    });
    expect(steamGameView({ ...base, ready: false, status: patched }).patch).toEqual({
      label: "Patch: no OptiScaler version installed", enabled: false,
    });
    expect(steamGameView({ ...base, busy: "patch", status: patched })).toMatchObject({
      patch: { label: "Patching...", enabled: false }, unpatch: { enabled: false },
    });
    expect(steamGameView({ ...base, busy: "unpatch", status: patched }).unpatch).toEqual({
      label: "Unpatching...", enabled: false,
    });
  });

  it("shows loading and errors in the status line and no version while loading", () => {
    expect(steamGameView({ ...base, statusLoading: true, status: patched })).toMatchObject({
      status: { text: "Loading..." }, versionLine: null,
    });
    expect(steamGameView({ ...base, status: { status: "error", message: "Steam is gone" } }).status.text).toBe("Steam is gone");
  });
});

describe("FSR 4 line", () => {
  const watermark =
    "To see FSR 4 render rather than FSR 3: turn on Fsr4EnableWatermark in OptiScaler settings before launching, or Watermark in OptiScaler's in-game menu, and FSR 4 shows its watermark in the game.";

  it("says which FSR 4 the game's OptiScaler carries, with which models, and how to see it render", () => {
    expect(fsr4Line({ version: "4.1.2.4555", models: ["fp8", "int8", "int8-rdna2", "int8-lite"] })).toBe(
      "FSR 4.1.2 comes with this game's OptiScaler, with the FP8, INT8, INT8 RDNA2 and INT8 Lite models: " +
        `OptiScaler picks the one for this GPU.\n${watermark}`,
    );
    expect(fsr4Line({ version: "4.1.1.2740", models: ["fp8", "int8"] })).toBe(
      `FSR 4.1.1 comes with this game's OptiScaler, with the FP8 and INT8 models: OptiScaler picks the one for this GPU.\n${watermark}`,
    );
    expect(fsr4Line({ version: null, models: ["fp8"] })).toBe(
      `FSR 4 comes with this game's OptiScaler, with the FP8 model: OptiScaler picks the one for this GPU.\n${watermark}`,
    );
  });

  it("says when the game's OptiScaler carries no FSR 4, with nothing to look for", () => {
    expect(fsr4Line({ version: "3.1.5.0", models: [] })).toBe("This game's OptiScaler has no FSR 4.");
  });

  it("says nothing off AMD or for a game not patched, and nothing while the status loads", () => {
    expect(fsr4Line(null)).toBeNull();
    expect(fsr4Line(undefined)).toBeNull();
    const fsr4 = { version: "4.1.2.4555", models: ["int8-lite" as const] };
    const base = { gameSelected: true, busy: null, dllName: "dxgi.dll", ready: true };
    const status = { status: "success" as const, install_found: true, patched: true, fsr4 };
    expect(steamGameView({ ...base, statusLoading: true, status }).fsr4Line).toBeNull();
    expect(steamGameView({ ...base, statusLoading: false, status }).fsr4Line).toMatch(/^FSR 4\.1\.2 comes with .* the INT8 Lite model:/);
  });
});

describe("Quick Access panel", () => {
  const launch = { options: [], selected: "dxgi.dll", hint: null, launchOptions: null, wrapper: null };

  it("patches a patched game with its own proxy and version, and a new one with the default proxy and the newest", () => {
    const patched: GameStatus = { status: "success", patched: true, dll_name: "winmm.dll" };

    expect(quickPatchWith(patched, launch, true)).toEqual({ dllName: "winmm.dll", versionId: "", ready: true });
    expect(quickPatchWith({ status: "success", patched: false }, launch, true)).toEqual({ dllName: "dxgi.dll", versionId: "", ready: true });
    expect(quickPatchWith(null, launch, false).ready).toBe(false);
    expect(quickPatchWith(null, { ...launch, selected: null }, true)).toEqual({ dllName: "", versionId: "", ready: false });
  });

  it("offers the games, says when they load or there are none, and marks the ones not installed", () => {
    expect(gamePickerView([], true)).toEqual({ placeholder: "Loading games...", enabled: false, options: [] });
    expect(gamePickerView([], false)).toMatchObject({ placeholder: "No Steam games found", enabled: false });
    expect(gamePickerView([{ appid: "1", name: "A" }, { appid: "2", name: "B", install_found: false }], false)).toEqual({
      placeholder: "Choose a game",
      enabled: true,
      options: [{ data: "1", label: "A" }, { data: "2", label: "B (not installed)" }],
    });
  });

  it("titles a game page with the game's name once known", () => {
    expect(gamePageTitle(null)).toBe("Loading…");
    expect(gamePageTitle({ status: "success", name: "Cyberpunk 2077" })).toBe("Cyberpunk 2077");
  });
});

describe("status tone", () => {
  it("colours a warning yellow and a good state green, and leaves neutral plain", () => {
    expect(toneColor("warning")).toBe("#ffd866");
    expect(toneColor("good")).toBe("#3fb950");
    expect(toneColor("neutral")).toBeNull();
  });
});

describe("the game the panel shows", () => {
  const games = [{ appid: "1" }, { appid: "2" }];
  it("is the one picked last while it is installed, else the first, else none", () => {
    expect(gameToShow(games, "2")).toBe("2");
    expect(gameToShow(games, "9")).toBe("1");
    expect(gameToShow(games, "")).toBe("1");
    expect(gameToShow([], "2")).toBe("");
  });
});
