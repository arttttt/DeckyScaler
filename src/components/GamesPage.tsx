import { ButtonItem, Field, PanelSection, PanelSectionRow } from "@decky/ui";
import { openGamePage } from "../api/pages";
import { useLauncherAction } from "../hooks/useLauncherAction";
import { usePatchedGames } from "../hooks/usePatchedGames";
import { useUnpatch } from "../hooks/useUnpatch";
import type { GameRowView } from "../presentation/games";
import { lines } from "../presentation/lines";
import { notify } from "../utils/notify";
import { Confirmation } from "./Confirmation";
import { LauncherGames } from "./LauncherGames";
import { multiline } from "./MultilineText";

/** A Steam game: its page patches, unpatches and sets it up. */
function SteamGameRow({ row, appid }: { row: GameRowView; appid: string }) {
  return (
    <PanelSectionRow>
      <ButtonItem label={row.title} description={multiline(lines(row.lines))} onClick={() => openGamePage(appid)}>
        {row.action.label}
      </ButtonItem>
    </PanelSectionRow>
  );
}

/** A directory patched by path: it has no game page, so it is unpatched from its row. */
function DirectoryRow({ row, directory, onChanged }: { row: GameRowView; directory: string; onChanged: () => void }) {
  const unpatch = useUnpatch({ kind: "directory", path: directory }, onChanged);
  return (
    <PanelSectionRow>
      <ButtonItem label={row.title} description={multiline(lines(row.lines))} disabled={unpatch.busy} onClick={unpatch.onUnpatch}>
        {row.action.label}
      </ButtonItem>
      <Confirmation confirmation={unpatch.confirmation} onConfirm={unpatch.onConfirm} onCancel={unpatch.onCancel} />
    </PanelSectionRow>
  );
}

function AwayRow({ row, action, onChanged }: {
  row: GameRowView; action: Extract<GameRowView["action"], { kind: "review" }>; onChanged: () => void;
}) {
  const { review, onReview } = useLauncherAction(JSON.stringify(action.request), notify, (result) => {
    notify(result);
    onChanged();
  });
  return (
    <PanelSectionRow>
      <ButtonItem label={row.title} description={multiline(lines(row.lines))} disabled={review.busy} onClick={() => onReview(action.request)}>
        {action.label}
      </ButtonItem>
      <Confirmation confirmation={review.confirmation} onConfirm={review.onConfirm} onCancel={review.onCancel} />
    </PanelSectionRow>
  );
}

const GameRow = ({ row, onChanged }: { row: GameRowView; onChanged: () => void }) => {
  switch (row.action.kind) {
    case "open":
      return <SteamGameRow row={row} appid={row.action.appid} />;
    case "unpatch":
      return <DirectoryRow row={row} directory={row.action.directory} onChanged={onChanged} />;
    case "review":
      return <AwayRow row={row} action={row.action} onChanged={onChanged} />;
    case "blocked":
      return <PanelSectionRow><Field label={row.title} description={multiline(lines(row.lines))} /></PanelSectionRow>;
  }
};

export function GamesPage() {
  const { view, reload } = usePatchedGames();
  return (
    <>
      <LauncherGames page="games" />
      <PanelSection title="Steam and manual patches">
        {view.kind === "message" ? (
          <PanelSectionRow>
            <Field label={view.message} />
          </PanelSectionRow>
        ) : (
          view.rows.map((row) => <GameRow key={row.key} row={row} onChanged={() => void reload()} />)
        )}
      </PanelSection>
    </>
  );
}
