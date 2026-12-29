import { callable } from "@decky/api";

export type LaunchRoute = {
  id: string;
  source: "heroic" | "lutris" | "epic" | "lutris_epic";
  instance: string;
  flatpak: boolean;
  profile: string;
  appid: string;
  gameId: string;
  name: string;
  variant: string;
  prefix: string;
  exe: string;
};

export type LauncherGame = LaunchRoute & { root: string; directory: string };
export type LauncherSearch = { prefix: string; appid: string };
type Version = { dllName: string; versionId: string };
type Target = { directory: string };

export type LauncherRequest =
  | (LauncherSearch & { id: string; exe: string } & ({ action: "bind" } | ({ action: "patch" } & Version)))
  | (Target & (
      | ({ action: "patch" } & Version)
      | { action: "unbind"; id: string }
      | { action: "relink"; previous: string }
      | { action: "unpatch" | "cleanup" | "forget" | "recover" }
    ));

type PatchFiles = Target & Version & {
  routes: LaunchRoute[];
  filesPath: string;
  override: string;
};

export type LauncherPatch = PatchFiles & {
  state: "ready" | "unlisted" | "unavailable" | "conflict" | "leftovers" | "damaged" | "untracked" | "moved";
  actions: Exclude<LauncherRequest["action"], "bind">[];
  reason: string;
  previous: string;
};

type Failure = { ok: false; error: string };
export type LauncherResult = { ok: true } | Failure;
export type LauncherList = Failure | {
  ok: true;
  games: LauncherGame[];
  patches: LauncherPatch[];
  issues: string[];
};
export type LauncherPreview = Failure | (PatchFiles & {
  ok: true;
  token: string;
  exe: string;
  files: string[];
  warnings: string[];
});

export const listLauncherGames = callable<[prefix: string, appid: string], LauncherList>("list_launcher_games");
export const previewLauncherAction = callable<[LauncherRequest], LauncherPreview>("preview_launcher_action");
export const confirmLauncherAction = callable<[LauncherRequest, token: string], LauncherResult>("confirm_launcher_action");
