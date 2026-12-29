import { expect, it } from "vitest";
import type { LauncherGame, LauncherList, LauncherPatch } from "../api/launchers";
import { launcherActions, launcherView } from "./launcherGames";

const game: LauncherGame = {
  source: "heroic", id: "A", name: "Game", gameId: "StoreId", profile: "alice", instance: "native",
  flatpak: false, prefix: "/wine", appid: "123", variant: "", root: "/game", directory: "/game/bin", exe: "/game/bin/Game.exe",
};
const patch: LauncherPatch = {
  directory: game.directory, versionId: "old", filesPath: "/versions/old/files", dllName: "dxgi.dll", override: "dxgi=n,b",
  routes: [game], state: "ready", previous: "", actions: ["patch", "unpatch"], reason: "",
};
const list: LauncherList = { ok: true, games: [game], patches: [], issues: [] };
const search = { appid: "123", prefix: "/selected" };
const version = { dllName: "winmm.dll", versionId: "new" };
const picked = { ...version, ready: true };

it("waits for a specific installation and sends its ID, original search and chosen EXE", () => {
  const other = { ...game, id: "B", profile: "bob", instance: "flatpak", flatpak: true, exe: "/copy/Game.exe" };
  const games = { ...list, games: [game, other] };
  const initial = launcherView("shortcut", games, "", "");
  expect(initial.options[1].label).toContain("bob");
  expect(initial.options[1].label).toContain(other.exe);
  expect(launcherActions(initial, search, picked, false)).toEqual([]);
  const exe = "/copy/Binaries/Real Game.exe";
  const chosen = launcherView("shortcut", games, other.id, exe);
  expect(chosen.details).toContain(exe);
  expect(chosen.details).not.toContain(other.exe);
  expect(launcherActions(chosen, search, picked, false).map((button) => button.request)).toEqual([
    { action: "patch", ...search, id: "B", exe, ...version },
    { action: "bind", ...search, id: "B", exe },
  ]);
  expect(launcherActions(chosen, search, picked, true).some((button) => button.enabled)).toBe(false);
});

it("keeps a previous folder visible next to a moved shortcut and refuses stale selections", () => {
  const games = { ...list, patches: [{ ...patch, directory: "/old" }] };
  const view = launcherView("shortcut", games, game.id, "");
  expect(view.message).toContain("/old");
  expect(view.details).toContain(game.exe);
  expect(launcherActions(launcherView("shortcut", list, "missing", ""), search, picked, false)).toEqual([]);
});

it("offers an existing shared patch without applying the picker defaults to it", () => {
  const view = launcherView("advanced", { ...list, patches: [patch] }, "", "");
  expect(view.configure).toBe(false);
  expect(view.details).toContain("dxgi.dll");
  expect(launcherActions(view, search, picked, false).map((button) => button.request)).toEqual([
    { action: "bind", ...search, id: game.id, exe: game.exe },
  ]);
});

it("keeps only server-offered actions after the shortcut is gone, including recovery without a library", () => {
  const saved: LauncherPatch = {
    ...patch, routes: [game, { ...game, id: "B" }], actions: ["patch", "unbind", "relink"], previous: "/old",
  };
  const view = launcherView("games", { ...list, games: [], patches: [saved] }, "", "");
  const actions = launcherActions(view, search, { ...picked, ready: false }, false);
  expect(actions.map((button) => button.enabled)).toEqual([false, true, true, true]);
  expect(actions.map((button) => button.request)).toEqual([
    { action: "patch", directory: game.directory, ...version },
    { action: "unbind", directory: game.directory, id: "A" },
    { action: "unbind", directory: game.directory, id: "B" },
    { action: "relink", directory: game.directory, previous: "/old" },
  ]);
});

it("explains unreadable launcher data separately from an empty list and keeps manual selection available", () => {
  const empty = { ...list, games: [] };
  const failed = launcherView("advanced", { ...empty, issues: ["Unreadable profile"] }, "", "");
  expect(failed.message).toContain("Unreadable profile");
  expect(failed.message).not.toContain("No matching games");
  expect(failed.message).toContain("Select directory");
  expect(launcherView("advanced", empty, "", "").message).toContain("No matching games");
});
