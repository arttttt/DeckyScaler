import { PanelSection, PanelSectionRow, ToggleField } from "@decky/ui";
import { usePluginSettings } from "../hooks/usePluginSettings";

/** The plugin's own settings, apart from OptiScaler's. */
export function PluginSettingsPage() {
  const { view, onGamePageButton } = usePluginSettings();
  const button = view.gamePageButton;
  return (
    <PanelSection title={view.gamePagesTitle}>
      {button.visible && (
        <PanelSectionRow>
          <ToggleField
            label={button.label}
            description={button.description}
            checked={button.on}
            disabled={!button.enabled}
            onChange={onGamePageButton}
          />
        </PanelSectionRow>
      )}
    </PanelSection>
  );
}
