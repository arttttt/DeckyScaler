import { useState, useSyncExternalStore } from "react";
import { gamePageButton } from "../patches/gamePageButton";
import { pluginSettingsView } from "../presentation/pluginSettings";
import { notify } from "../utils/notify";
import { pendingSave } from "./pendingSave";

/** The plugin's own settings: turning the button on Steam's game pages on or off. */
export const usePluginSettings = () => {
  const shown = useSyncExternalStore(gamePageButton.subscribe, gamePageButton.current);
  const [pending, setPending] = useState<boolean | null>(null);
  return {
    view: pluginSettingsView(shown, pending),
    onGamePageButton: (on: boolean) => void pendingSave(on, { hold: setPending, save: () => gamePageButton.set(on), notify }),
  };
};
