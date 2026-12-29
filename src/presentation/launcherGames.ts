import type { LauncherGame, LauncherList, LauncherPatch, LauncherRequest, LauncherSearch } from "../api/launchers";
import { ACTION, patchDetails, routeDetails, routeName } from "./launcherPatch";
import { lines } from "./lines";
import { patchButton, type PatchWith } from "./patching";

export type LauncherPage = "games" | "advanced" | "shortcut";

type Entry = { data: string; label: string; game?: LauncherGame; patch?: LauncherPatch };

const MANUAL = "For an unsupported launch or missing EXE, use Advanced → Select directory and choose the folder containing the Windows game EXE.";

export const launcherView = (page: LauncherPage, list: LauncherList | null, selection: string, exe: string) => {
  const games = page !== "games" && list?.ok ? list.games : [];
  const patches = list?.ok ? list.patches : [];
  const options: Entry[] = games.map((game) => ({
    data: game.id, label: `${routeName(game)} · ${game.exe || game.root}`, game,
  }));
  if (page !== "advanced") {
    for (const patch of patches) {
      options.push({
        data: patch.directory, patch,
        label: `Patch · ${patch.routes.map((route) => route.name).join(", ")} · ${patch.directory}`,
      });
    }
  }
  const selected = !selection && options.length === 1 ? options[0] : options.find((option) => option.data === selection);
  const game = selected?.game && exe ? { ...selected.game, exe } : selected?.game;
  const patch = selected?.patch;
  const existing = game && !exe ? patches.find((p) => p.directory === game.directory) : null;
  const details = lines([
    game && routeDetails(game),
    game && `Installation folder  ${game.root}`,
    existing && patchDetails(existing),
    patch && patchDetails(patch),
  ]);
  const issues = list?.ok ? list.issues : [];
  const empty = page === "games" ? "No saved launcher patches." : "No matching games found.";
  const message = !list ? "Checking launcher games…" : lines([
    ...issues,
    !list.ok ? list.error : !issues.length && !options.length ? empty : null,
    page === "shortcut" && patches.length ? `Saved patch folders  ${patches.map((p) => p.directory).join(", ")}` : null,
    page !== "games" ? MANUAL : null,
  ]);
  return {
    message, details, options, game, patch, selected: selected?.data ?? "",
    label: page === "games" ? "Saved launcher patch" : "Launcher game",
    pickPrefix: page !== "games",
    recover: page === "games",
    customExe: Boolean(exe),
    bind: Boolean(existing || exe),
    configure: Boolean((game && !existing) || patch?.actions.includes("patch")),
  };
};

type Button = { label: string; request: LauncherRequest; enabled: boolean; description?: string };

export const launcherActions = (
  view: ReturnType<typeof launcherView>, search: LauncherSearch, picked: PatchWith, busy: boolean,
): Button[] => {
  const { game, patch } = view;
  const buttons: Button[] = [];
  const version = { dllName: picked.dllName, versionId: picked.versionId };
  const button = (request: LauncherRequest, description?: string) => {
    const label = `Review · ${ACTION[request.action]}`;
    const control = request.action === "patch" ? patchButton(picked.ready, label) : { label, enabled: true };
    buttons.push({ label: control.label, enabled: !busy && control.enabled, request, description });
  };
  if (game?.exe) {
    const target = { ...search, id: game.id, exe: game.exe };
    if (view.configure) button({ action: "patch", ...target, ...version });
    if (view.bind) button({ action: "bind", ...target });
  }
  if (patch) {
    const { directory, previous } = patch;
    for (const action of patch.actions) {
      if (action === "unbind") {
        for (const route of patch.routes) button({ action, directory, id: route.id }, routeDetails(route));
      } else if (action === "patch") button({ action, directory, ...version });
      else if (action === "relink") button({ action, directory, previous });
      else button({ action, directory });
    }
  }
  return buttons;
};
