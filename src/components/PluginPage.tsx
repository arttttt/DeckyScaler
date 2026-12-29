import { ButtonItem, PanelSection, PanelSectionRow, SidebarNavigation } from "@decky/ui";
import { openSettingsPage } from "../api/pages";
import { useInstalledLibrary } from "../hooks/useInstalledLibrary";
import { usePluginUpdates } from "../hooks/usePluginUpdates";
import { usePatchPickers } from "../hooks/usePatchPickers";
import { ClipboardCommands } from "./ClipboardCommands";
import { ManualPatchControls } from "./CustomPathOverride";
import { DeveloperSection } from "./DeveloperSection";
import { GamesPage } from "./GamesPage";
import { LauncherGames } from "./LauncherGames";
import { LibrariesSection } from "./LibrariesSection";
import { LibrarySection } from "./LibrarySection";
import { OptiScalerWiki } from "./OptiScalerWiki";
import { PatchPickers } from "./PatchPickers";
import { PluginSettingsPage } from "./PluginSettingsPage";
import { ProtonPage } from "./ProtonPage";
import { UpdatesSection } from "./UpdatesSection";
import { offered } from "../presentation/developerSection";
import { PLUGIN_TITLE } from "../presentation/plugin";
import { GLOBAL_SCOPE } from "../presentation/settings";

/** Patching by hand: a directory, the wrapper's commands, launch options to paste, and the wiki. */
function AdvancedPage() {
  const { library } = useInstalledLibrary();
  const pickers = usePatchPickers(library);
  const picked = pickers.forGame(null);
  return (
    <>
      <LauncherGames page="advanced" />
      <PanelSection title="Manual patch">
        <PatchPickers pickers={pickers} picked={picked} />
        <ManualPatchControls
          ready={picked.patchWith.ready}
          dllName={picked.patchWith.dllName}
          patchWith={picked.patchWith.versionId}
        />
        <ClipboardCommands launch={picked.launch} />
        <OptiScalerWiki />
      </PanelSection>
    </>
  );
}

function OptiScalerPage() {
  const { library, reload } = useInstalledLibrary();
  return (
    <>
      <LibrarySection library={library} onChanged={reload} />
      <LibrariesSection />
      <PanelSection title="Settings">
        <PanelSectionRow>
          <ButtonItem layout="below" description="The OptiScaler settings every game gets, unless it has its own." onClick={() => openSettingsPage(GLOBAL_SCOPE)}>
            Global settings
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>
    </>
  );
}

/** The plugin's full-screen page, opened from the Quick Access panel. */
export function PluginPage() {
  const { check } = usePluginUpdates();
  return (
    <SidebarNavigation
      title={PLUGIN_TITLE}
      showTitle
      pages={[
        { title: "OptiScaler", identifier: "optiscaler", content: <OptiScalerPage /> },
        { title: "Games", identifier: "games", content: <GamesPage /> },
        { title: "Proton", identifier: "proton", content: <ProtonPage /> },
        { title: "Advanced", identifier: "advanced", content: <AdvancedPage /> },
        { title: "Settings", identifier: "settings", content: <PluginSettingsPage /> },
        { title: "Updates", identifier: "updates", content: <UpdatesSection /> },
        { title: "Developer", identifier: "developer", content: <DeveloperSection />, visible: offered(check.build) },
      ]}
    />
  );
}
