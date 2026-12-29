import type { LauncherPatch, LauncherPreview, LauncherRequest, LaunchRoute, LauncherResult } from "../api/launchers";
import type { PreviewStep } from "./confirmation";
import { lines } from "./lines";
import { BACKEND_DID_NOT_ANSWER } from "./words";

const SOURCE = { heroic: "Heroic", lutris: "Lutris", epic: "Epic Games Launcher", lutris_epic: "Epic via Lutris" };
const STATE: Record<LauncherPatch["state"], string> = {
  ready: "Patch files installed",
  unlisted: "Installation no longer listed or launcher data unavailable",
  unavailable: "Folder unavailable",
  conflict: "Files conflict with the patch record",
  leftovers: "Patch files remain after removal",
  damaged: "Missing or damaged patch record",
  untracked: "Patch found outside the saved list",
  moved: "Possible new location",
};

export const ACTION: Record<LauncherRequest["action"], string> = {
  patch: "Patch game",
  bind: "Use existing patch",
  unbind: "Unlink launch method",
  unpatch: "Unpatch",
  cleanup: "Clean up remaining files",
  forget: "Forget patch",
  recover: "Update patch record",
  relink: "Update patch location",
};

export const FORGET_WARNING =
  "Forgetting stops protecting the OptiScaler version. Removing it later may break links on the missing drive. Files stay in place.";

export const routeName = (route: LaunchRoute) =>
  [route.name || route.gameId, SOURCE[route.source], route.flatpak && "Flatpak", route.variant, route.profile, route.instance]
    .filter(Boolean).join(" · ");

export const routeDetails = (route: LaunchRoute) => lines([
  routeName(route),
  route.prefix && `Prefix  ${route.prefix}`,
  route.exe && `Game EXE  ${route.exe}`,
]);

const setup = (source: LaunchRoute["source"], rule: string): string => {
  if (!rule) return "This proxy needs an ASI loader in the game.";
  if (source === "heroic") {
    return `In this game's Heroic settings, add ${rule} to WINEDLLOVERRIDES under Environment Variables. Keep other entries and resolve conflicting rules for this DLL.`;
  }
  const [name, value] = rule.split("=");
  if (source === "lutris") {
    return `In Lutris → Runner options → DLL overrides, set ${name} to ${value}. Check other launches that share this profile.`;
  }
  return `Check Proton and launcher overrides first. In this prefix's winecfg, select the game EXE under Applications. Under Libraries set ${name} to Native then Builtin. This can affect other games with the same EXE name.`;
};

type Patch = LauncherPatch | Extract<LauncherPreview, { ok: true }>;
const patchFiles = (patch: Patch) => lines([
  patch.directory,
  [patch.versionId && `OptiScaler ${patch.versionId}`, patch.dllName].filter(Boolean).join(" · "),
]);

const guidance = (patch: Patch) => lines([
  ...patch.routes.map((route) => lines([
    routeDetails(route),
    patch.dllName && setup(route.source, patch.override),
    route.flatpak && patch.filesPath
      ? `Check that ${SOURCE[route.source]} can read the game and ${patch.filesPath}. Flatpak access applies to the whole app. Recheck after a version change.`
      : null,
  ])),
  "Launch unverified. Restart the launcher and check the loaded DLL path and OptiScaler in the game for each launch method.",
]);

export const patchDetails = (patch: LauncherPatch) => lines([
  STATE[patch.state],
  patch.reason,
  patch.previous && `Previous folder  ${patch.previous}`,
  patchFiles(patch),
  patch.state === "ready" ? guidance(patch) : lines(patch.routes.map(routeDetails)),
]);

const removal = (patch: Patch) => lines([
  "Check your launcher settings after removal. A patch wrapper can reinstall the patch at launch.",
  patch.override && `Review the old override ${patch.override}. Keep unrelated entries.`,
]);

export const launcherStep = (request: LauncherRequest, preview: LauncherPreview | undefined): PreviewStep => {
  if (!preview) return { kind: "refused", message: BACKEND_DID_NOT_ANSWER };
  if (!preview.ok) return { kind: "refused", message: preview.error };
  if (!preview.token) return { kind: "refused", message: "Missing preview. Refresh and try again." };
  const action = request.action;
  const unlink = action === "unbind" && preview.routes.find((route) => route.id === request.id);
  return {
    kind: "confirm",
    token: preview.token,
    title: `${ACTION[action]}?`,
    okLabel: ACTION[action],
    lines: [
      action === "relink" ? `Previous folder  ${request.previous}` : "",
      patchFiles(preview),
      preview.exe && !preview.routes.some((route) => route.exe === preview.exe) && `Game EXE  ${preview.exe}`,
      unlink && `Unlink only ${routeName(unlink)}. Keep the patch files.`,
      action === "forget" && FORGET_WARNING,
      action === "cleanup" && "Remove only identified leftovers. This does not restore the game.",
      preview.routes.length > 1 && "These games and launch methods share the same patch files and settings.",
      action === "patch" || action === "bind" ? guidance(preview) : lines(preview.routes.map(routeDetails)),
      preview.files.length && "Files affected",
      ...preview.files,
      ...preview.warnings,
      (action === "unpatch" || action === "cleanup") && removal(preview),
      "DeckyScaler leaves launcher settings and permissions unchanged.",
    ].filter((line): line is string => Boolean(line)),
  };
};

export const launcherOutcome = (result: LauncherResult | undefined): string => {
  if (!result) return BACKEND_DID_NOT_ANSWER;
  return result.ok ? "Changes applied. Check the updated patch details in Games." : result.error;
};
