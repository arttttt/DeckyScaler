import type { AwayGame, InstalledLibrary, PatchedGame, PatchedGames } from "../api";
import { CHANGED_VERSION, EARLIER_FSR4, WRAPPER_ROUTE, lostBackups, proxyTakenBack } from "./patching";
import { versionLabel } from "./releases";

export type GameRowView = {
  key: string;
  title: string;
  lines: string[];
  /** A Steam game opens its page, which patches and unpatches it; a directory patched by path is
   *  unpatched here, having no page; a game on a drive that isn't mounted can only be forgotten. */
  action:
    | { kind: "open"; appid: string; label: string }
    | { kind: "unpatch"; directory: string; label: string }
    | { kind: "forget"; directory: string; label: string };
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

const awayRow = (game: AwayGame): GameRowView => ({
  key: game.directory,
  title: game.name,
  lines: [
    "On a drive that isn't mounted: put it back in to see its patch.",
    "Forget it if the drive won't be back, so its OptiScaler version can be removed.",
  ],
  action: { kind: "forget", directory: game.directory, label: "Forget" },
});

/** The Games page: every game the plugin patched, those on a drive that isn't mounted last, or why there is nothing
 *  to list. */
export const gamesPageView = (answer: PatchedGames | null, library: InstalledLibrary | null): GamesPageView => {
  if (answer === null) return { kind: "message", message: "Loading…" };
  if (answer.status !== "success" || !answer.games) return { kind: "message", message: answer.message || "Couldn't list the patched games." };
  const away = answer.away ?? [];
  if (answer.games.length === 0 && away.length === 0) return { kind: "message", message: "No game is patched yet." };
  return { kind: "ready", rows: [...answer.games.map((game) => row(game, library)), ...away.map(awayRow)] };
};
