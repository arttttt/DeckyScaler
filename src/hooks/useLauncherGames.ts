import { useLayoutEffect, useRef, useState } from "react";
import { FileSelectionType, pickPath } from "../api/filePicker";
import {
  confirmLauncherAction, LauncherList, LauncherRequest, listLauncherGames, previewLauncherAction,
} from "../api/launchers";
import { launcherActions, LauncherPage, launcherView } from "../presentation/launcherGames";
import { launcherOutcome, launcherStep } from "../presentation/launcherPatch";
import { BACKEND_DID_NOT_ANSWER } from "../presentation/words";
import { safeAsyncOperation } from "../utils";
import { useInstalledLibrary } from "./useInstalledLibrary";
import { usePatchPickers } from "./usePatchPickers";
import { usePathDefaults } from "./usePathDefaults";
import { usePreview } from "./usePreview";

export const useLauncherGames = (page: LauncherPage, appid: string) => {
  const [search, setSearch] = useState({ prefix: "", appid });
  const [list, setList] = useState<LauncherList | null>(null);
  const [selection, select] = useState("");
  const [exe, setExe] = useState("");
  const [message, setMessage] = useState("");
  const [picking, setPicking] = useState(false);
  const picker = useRef<object | null>(null);
  const defaults = usePathDefaults();
  const { library } = useInstalledLibrary();
  const pickers = usePatchPickers(library);
  const view = launcherView(page, list, selection, exe);
  const picked = pickers.forPatch(view.patch?.versionId, view.patch?.dllName);
  const { start, ...review } = usePreview(JSON.stringify([view.selected, exe, view.configure && picked.patchWith]));

  useLayoutEffect(() => {
    let current = true;
    void safeAsyncOperation(() => listLauncherGames(search.prefix, search.appid), "List launcher games").then((answer) => {
      if (current) setList(answer ?? { ok: false, error: BACKEND_DID_NOT_ANSWER });
    });
    return () => {
      current = false;
      picker.current = null;
    };
  }, [search]);

  const onSelect = (key: string) => {
    select(key);
    setExe("");
    setMessage("");
    pickers.onDll(null);
    pickers.onVersion(null);
  };
  const reload = (prefix = search.prefix, result = "") => {
    onSelect("");
    setList(null);
    setSearch({ appid, prefix });
    setMessage(result);
  };

  const onReview = (request: LauncherRequest) => {
    setMessage("");
    void start(
      async () => launcherStep(request, await previewLauncherAction(request)),
      setMessage,
      async (token, _, current) => {
        const result = await safeAsyncOperation(() => confirmLauncherAction(request, token), "Confirm launcher changes");
        if (current()) reload(search.prefix, launcherOutcome(result));
      },
    );
  };

  const onPick = async (kind: "exe" | "prefix" | "recover") => {
    if (picker.current || (kind === "exe" && !view.game)) return;
    const pending = {};
    picker.current = pending;
    setPicking(true);
    const choice = kind === "exe" && view.game
      ? await pickPath(FileSelectionType.FILE, view.game.root)
      : await pickPath(FileSelectionType.FOLDER, defaults?.home ?? "/");
    if (picker.current !== pending) return;
    picker.current = null;
    setPicking(false);
    setMessage(choice.error ?? "");
    if (!choice.path) return;
    if (kind === "prefix") reload(choice.path);
    else if (kind === "recover") onReview({ action: "recover", directory: choice.path });
    else setExe(choice.path);
  };

  const busy = picking || review.busy || !list;
  return {
    view, picked, pickers, review, message, prefix: search.prefix,
    busy, actions: launcherActions(view, search, picked.patchWith, busy),
    onSelect, onPick, onReview,
    onResetExe: () => onSelect(view.selected),
    onRefresh: () => reload(),
    onClearPrefix: () => reload(""),
  };
};
