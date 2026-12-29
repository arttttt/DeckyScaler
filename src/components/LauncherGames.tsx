import { ButtonItem, DropdownItem, Field, PanelSection, PanelSectionRow } from "@decky/ui";
import { useLauncherGames } from "../hooks/useLauncherGames";
import type { LauncherPage } from "../presentation/launcherGames";
import { Confirmation } from "./Confirmation";
import { multiline } from "./MultilineText";
import { PatchPickers } from "./PatchPickers";

type Props = { page: "shortcut"; appid: string } | { page: "advanced" | "games"; appid?: never };

/** A new shortcut owns a fresh selection, file picker and preview. */
export function LauncherGames({ page, appid = "" }: Props) {
  return <LauncherSection key={appid || page} page={page} appid={appid} />;
}

function LauncherSection({ page, appid }: { page: LauncherPage; appid: string }) {
  const games = useLauncherGames(page, appid);
  const { view, busy, review } = games;
  return (
    <PanelSection title="Launcher games">
      {view.message && <PanelSectionRow><Field description={multiline(view.message)} /></PanelSectionRow>}
      {view.pickPrefix && (
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={() => void games.onPick("prefix")} description={multiline(games.prefix)}>
            Choose Epic Games Launcher prefix
          </ButtonItem>
        </PanelSectionRow>
      )}
      {games.prefix && (
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={games.onClearPrefix}>Clear prefix</ButtonItem>
        </PanelSectionRow>
      )}
      {view.recover && (
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={() => void games.onPick("recover")}>
            Find a patch by folder
          </ButtonItem>
        </PanelSectionRow>
      )}
      <PanelSectionRow>
        <ButtonItem layout="below" disabled={busy} onClick={games.onRefresh}>Refresh launcher games</ButtonItem>
      </PanelSectionRow>
      {view.options.length > 0 && (
        <PanelSectionRow>
          <DropdownItem
            layout="below"
            label={view.label}
            menuLabel={view.label}
            strDefaultLabel="Choose an installation"
            disabled={busy}
            selectedOption={view.selected}
            rgOptions={view.options}
            onChange={(option) => games.onSelect(String(option.data))}
          />
        </PanelSectionRow>
      )}
      {view.details && <PanelSectionRow><Field description={multiline(view.details)} /></PanelSectionRow>}
      {view.game && (
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={() => void games.onPick("exe")}>
            Choose game EXE
          </ButtonItem>
        </PanelSectionRow>
      )}
      {view.customExe && (
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={games.onResetExe}>Use detected EXE</ButtonItem>
        </PanelSectionRow>
      )}
      {view.configure && <PatchPickers pickers={games.pickers} picked={games.picked} disabled={busy} />}
      {games.actions.map((action) => (
        <PanelSectionRow key={JSON.stringify(action.request)}>
          <ButtonItem
            layout="below"
            description={multiline(action.description)}
            disabled={!action.enabled}
            onClick={() => games.onReview(action.request)}
          >
            {action.label}
          </ButtonItem>
        </PanelSectionRow>
      ))}
      <Confirmation confirmation={review.confirmation} onConfirm={review.onConfirm} onCancel={review.onCancel} />
      {games.message && <PanelSectionRow><Field label="Result" description={multiline(games.message)} /></PanelSectionRow>}
    </PanelSection>
  );
}
