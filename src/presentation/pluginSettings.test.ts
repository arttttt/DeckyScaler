import { describe, expect, it } from "vitest";
import { pluginSettingsView } from "./pluginSettings";

describe("the plugin's own settings", () => {
  it("offers to turn the button on Steam's game pages off, once its preference is read", () => {
    expect(pluginSettingsView(null, null).gamePageButton.visible).toBe(false);
    expect(pluginSettingsView(true, null)).toEqual({
      gamePagesTitle: "Steam game pages",
      gamePageButton: {
        visible: true,
        label: "DeckyScaler button",
        description: "On each game's page in Steam, it opens the game's page in DeckyScaler. Open game page in the Quick Access panel does the same.",
        on: true,
        enabled: true,
      },
    });
  });

  it("keeps offering the switch to whoever turned the button off, so it can be turned back on", () => {
    expect(pluginSettingsView(false, null).gamePageButton).toEqual({
      visible: true,
      label: "DeckyScaler button",
      description: "On each game's page in Steam, it opens the game's page in DeckyScaler. Open game page in the Quick Access panel does the same.",
      on: false,
      enabled: true,
    });
  });

  it("shows the change being saved, locked, until the backend has it", () => {
    expect(pluginSettingsView(true, false).gamePageButton).toMatchObject({ on: false, enabled: false });
  });
});
