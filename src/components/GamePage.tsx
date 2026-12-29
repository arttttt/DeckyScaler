import { ButtonItem, DialogBody, PanelSection, PanelSectionRow, useParams } from "@decky/ui";
import { openSettingsPage } from "../api/pages";
import { useGameLibraries } from "../hooks/useGameLibraries";
import { GamePatch, useGamePatch } from "../hooks/useGamePatch";
import { useInstalledLibrary } from "../hooks/useInstalledLibrary";
import { PatchPickers as Pickers, usePatchPickers } from "../hooks/usePatchPickers";
import { gamePageKind, gamePageTitle } from "../presentation/patching";
import { Confirmation } from "./Confirmation";
import { GamePatchCard } from "./GamePatchCard";
import { LauncherGames } from "./LauncherGames";
import { LibraryPickers } from "./LibraryPickers";
import { PatchPickers } from "./PatchPickers";

/** A route change must discard the previous game's status, pickers and pending confirmations. */
export function GamePage() {
  const { appid } = useParams<{ appid: string }>();
  return <GameContent key={appid} appid={appid} />;
}

function GameContent({ appid }: { appid: string }) {
  const { library } = useInstalledLibrary();
  const pickers = usePatchPickers(library);
  const patch = useGamePatch(appid, (status) => pickers.forGame(status).patchWith);
  switch (gamePageKind(patch.status)) {
    case "loading":
      return <DialogBody><PanelSection title={gamePageTitle(null)} /></DialogBody>;
    case "shortcut":
      return <DialogBody><LauncherGames page="shortcut" appid={appid} /></DialogBody>;
    case "steam":
      return <SteamGame appid={appid} patch={patch} pickers={pickers} />;
  }
}

function SteamGame({ appid, patch, pickers }: { appid: string; patch: GamePatch; pickers: Pickers }) {
  const picked = pickers.forGame(patch.status);
  const libraries = useGameLibraries(
    appid, patch.status?.name ?? "the game", picked.choice.takesLibraries, patch.status, () => void patch.onPatch(),
  );

  return (
    <DialogBody>
      <PanelSection title={gamePageTitle(patch.status)}>
        <PatchPickers pickers={pickers} picked={picked} />
        <LibraryPickers view={libraries.view} onChoose={libraries.onChoose} />
        <Confirmation confirmation={libraries.confirmation} onConfirm={libraries.onConfirm} onCancel={libraries.onCancel} />
        <GamePatchCard patch={patch} />
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => openSettingsPage(appid)}>
            OptiScaler settings
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>
    </DialogBody>
  );
}
