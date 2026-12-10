import { PLUGIN_TITLE } from "./plugin";
import { GAME_PAGE_BUTTON_LABEL } from "./steamGamePage";
import { savedToggle } from "./toggle";

export type PluginSettingsView = {
  gamePagesTitle: string;
  gamePageButton: { visible: boolean; label: string; description: string; on: boolean; enabled: boolean };
};

/** The plugin's own settings: the button on Steam's game pages, shown once its preference is read. */
export const pluginSettingsView = (shown: boolean | null, pending: boolean | null): PluginSettingsView => ({
  gamePagesTitle: "Steam game pages",
  gamePageButton: {
    visible: shown !== null,
    label: `${GAME_PAGE_BUTTON_LABEL} button`,
    description: `On each game's page in Steam, it opens the game's page in ${PLUGIN_TITLE}. Open game page in the Quick Access panel does the same.`,
    ...savedToggle(shown === true, pending),
  },
});
