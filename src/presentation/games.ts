import type { AwayGame, InstalledLibrary, PatchedGame, PatchedGames } from "../api";
import { CHANGED_VERSION, EARLIER_FSR4, WRAPPER_ROUTE, lostBackups, proxyTakenBack } from "./patching";
import { versionLabel } from "./releases";
import { FORGET_WARNING } from "./launcherPatch";

export type GameRowView = {
  key: string;
  title: string;
  lines: string[];
  action:
    | { kind: "open"; appid: string; label: string }
    | { kind: "unpatch"; directory: string; label: string }
    | { kind: "review"; request: { action: "forget" | "recover"; directory: string }; label: string }
    | { kind: "blocked"; label?: never };
};

export type GamesPageView =
  | { kind: "message"; message: string }
  | { kind: "ready"; rows: GameRowView[] };

/** A version as the library names it, or its id once it has been removed from the library. */
const versionName = (library: InstalledLibrary | null, id: string | null): string => {
  const version = library?.versions.find((v) => v.id === id);
  return version ? versionLabel(version) : id ?? "an unknown version";
};

/** What is wrong with a patch, if anything, and what to do about it. */
const problem = (game: PatchedGame): string | null => {
  if (game.record === "damaged") return "Its patch record is damaged: patch it again to repair it.";
  if (game.record === "incomplete") return "The patch didn't finish: unpatch it, then patch again.";
  if (game.lost_backups.length) return lostBackups(game.lost_backups); // first: Unpatch would lose them for good
  if (game.version_changed) return CHANGED_VERSION;
  if (!game.dll_present) return `${game.dll_name} is missing: patch it again.`;
  if (game.proxy_taken_back) return proxyTakenBack(game.dll_name);
  if (game.changed_files.length) return "Some of its files are gone or changed since the patch: patch it again.";
  if (game.version_incomplete) return "Its OptiScaler version is missing files: download it again from the OptiScaler page.";
  if (game.lacks_version_files) return "Its OptiScaler version has files this patch lacks: patch it again.";
  return null;
};

const row = (game: PatchedGame, library: InstalledLibrary | null): GameRowView => {
  const patchedOn = game.patched_at ? `, patched ${game.patched_at.slice(0, 10)}` : "";
  const lines = [
    `OptiScaler ${versionName(library, game.version_id)} via ${game.dll_name}${patchedOn}`,
    ...(game.by_wrapper ? [WRAPPER_ROUTE] : []),
    ...(game.earlier_fsr4 ? [EARLIER_FSR4] : []),
    ...(game.newer_version ? [`${versionName(library, game.newer_version)} is in the library: patch again to update.`] : []),
    ...(game.own_settings ? ["Has settings of its own."] : []),
    ...[problem(game)].filter((line): line is string => line !== null),
  ];
  return {
    key: game.directory,
    title: game.name,
    lines,
    action: game.appid
      ? { kind: "open", appid: game.appid, label: "Open" }
      : { kind: "unpatch", directory: game.directory, label: "Unpatch" },
  };
};

const awayRow = (game: AwayGame): GameRowView => {
  const { directory, name, message, versions, can_finish, forgettable } = game;
  const lines = [directory, message, versions.length ? `OptiScaler ${versions.join(", ")}` : "Unknown OptiScaler version."];
  const row = { key: directory, title: name, lines };
  if (can_finish) {
    return { ...row, action: { kind: "review", request: { action: "recover", directory }, label: "Review interrupted patch" } };
  }
  if (forgettable) {
    lines.push(FORGET_WARNING);
    return { ...row, action: { kind: "review", request: { action: "forget", directory }, label: "Review removal from list" } };
  }
  return { ...row, action: { kind: "blocked" } };
};

/** Launcher patches have their own shared controls and must never get the manual unpatch action. */
export const gamesPageView = (answer: PatchedGames | null, library: InstalledLibrary | null): GamesPageView => {
  if (answer === null) return { kind: "message", message: "Loading…" };
  if (answer.status !== "success" || !answer.games) return { kind: "message", message: answer.message || "Couldn't list the patched games." };
  const games = answer.games.filter((game) => !game.launcher);
  const away = (answer.away ?? []).filter((game) => !game.launcher);
  if (!games.length && !away.length) return { kind: "message", message: "No Steam or manual patches yet." };
  return { kind: "ready", rows: [...games.map((game) => row(game, library)), ...away.map(awayRow)] };
};
