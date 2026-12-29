import { describe, expect, it } from "vitest";
import type { LauncherPatch, LauncherPreview, LauncherRequest, LaunchRoute } from "../api/launchers";
import { launcherStep, patchDetails } from "./launcherPatch";

const heroic: LaunchRoute = {
  source: "heroic", id: "route-h", name: "Game", gameId: "StoreId", profile: "alice", instance: "heroic-a",
  flatpak: true, prefix: "/wine", appid: "123", variant: "", exe: "/games/Game.exe",
};
const lutris: LaunchRoute = {
  ...heroic, source: "lutris", id: "route-l", variant: "Alternate", flatpak: false, exe: "/games/Alternate.exe",
};
const patch: LauncherPatch = {
  directory: "/games", versionId: "v1", filesPath: "/versions/v1/files", dllName: "dxgi.dll", override: "dxgi=n,b",
  routes: [heroic, lutris], state: "ready", previous: "", actions: ["unpatch", "unbind"], reason: "",
};
const preview: LauncherPreview = {
  ...patch, ok: true, token: "snapshot", exe: heroic.exe, files: ["Remove dxgi.dll"], warnings: ["Keep old.ini"],
};

const review = (request: LauncherRequest) => {
  const step = launcherStep(request, preview);
  if (step.kind !== "confirm") throw new Error("Missing confirmation");
  expect(step.token).toBe("snapshot");
  return step.lines.join("\n");
};

describe("shared launcher patch", () => {
  it("distinguishes launch guidance and Flatpak access from proof of loading", () => {
    const details = patchDetails(patch);
    expect(details).toContain("Patch files installed");
    expect(details).toContain("add dxgi=n,b to WINEDLLOVERRIDES");
    expect(details).toContain("Heroic can read the game and /versions/v1/files");
    expect(details).toContain("DLL overrides, set dxgi to n,b");
    expect(details).not.toContain("Lutris can read");
    expect(details).toContain("Launch unverified");
    const asi = patchDetails({ ...patch, override: "", dllName: "OptiScaler.asi" });
    expect(asi).toContain("ASI loader");
    expect(asi).not.toContain("WINEDLLOVERRIDES");
  });

  it.each(["epic", "lutris_epic"] as const)("warns about a shared %s client", (source) => {
    const details = patchDetails({ ...patch, routes: [{ ...lutris, source }] });
    expect(details).toContain("other games with the same EXE");
    expect(details).toContain("winecfg");
    expect(details).toContain("dxgi to Native then Builtin");
    expect(details).toContain("Proton");
    expect(details).not.toContain("Runner options");
  });

  it("keeps the path and refusal visible when launcher data is unavailable", () => {
    const details = patchDetails({ ...patch, state: "unlisted", reason: "Cannot read Heroic" });
    expect(details).toContain("Cannot read Heroic");
    expect(details).toContain(heroic.exe);
    expect(details).not.toContain("Patch files installed");
  });

  it("reviews both launches, actual files and the old rule when unpatching", () => {
    const details = review({ action: "unpatch", directory: patch.directory });
    for (const part of [heroic.exe, lutris.exe, "Alternate", "Remove dxgi.dll", "Keep old.ini", "old override dxgi=n,b", "wrapper"]) {
      expect(details).toContain(part);
    }
    expect(details).not.toContain("add dxgi");
    expect(review({ action: "unbind", directory: patch.directory, id: lutris.id })).toContain("Unlink only Game · Lutris");
  });

  it("distinguishes a move, leftover cleanup and giving up version protection", () => {
    const directory = patch.directory;
    expect(review({ action: "relink", directory, previous: "/old" })).toContain("/old");
    expect(review({ action: "cleanup", directory })).toContain("identified leftovers");
    expect(review({ action: "forget", directory })).toContain("break links");
  });

  it("never confirms a failed or incomplete preview", () => {
    const request = { action: "recover", directory: patch.directory } as const;
    expect(launcherStep(request, { ok: false, error: "Game running" })).toEqual({ kind: "refused", message: "Game running" });
    expect(launcherStep(request, { ...preview, token: "" }).kind).toBe("refused");
  });
});
