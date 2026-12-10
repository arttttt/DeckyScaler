import { pluginPreferences, setGamePageButton } from "../api";
import { safeAsyncOperation } from "../utils";
import { gamePageButtonOwner } from "./gamePageButtonOwner";
import { patchSteamGamePage } from "./steamGamePage";

/** The plugin's button on Steam's game pages: the plugin starts and stops it, the Settings page turns it on or off. */
export const gamePageButton = gamePageButtonOwner({
  patch: patchSteamGamePage,
  read: () => safeAsyncOperation(pluginPreferences, "gamePageButton -> pluginPreferences"),
  save: (on) => safeAsyncOperation(() => setGamePageButton(on), "gamePageButton -> setGamePageButton"),
});
