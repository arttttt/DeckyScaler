import { notify } from "../utils/notify";
import {
  UnpatchPreview,
  UnpatchResult,
  previewUnpatchDirectory,
  previewUnpatchGame,
  runManualUnpatch,
  unpatchGame,
} from "../api";
import { getAppLaunchOptions, setAppLaunchOptions } from "../api/steamClient";
import { unpatchOutcome, unpatchStep, unpatchSubject } from "../presentation/unpatch";
import { safeAsyncOperation } from "../utils";
import { usePreview } from "./usePreview";

/** One game the user picked: a Steam game, or a directory patched by path or through the launch wrapper. */
export type UnpatchTarget = { kind: "game"; appid: string; name: string } | { kind: "directory"; path: string };

/** What Steam holds for the game; unknown, not empty, when it doesn't answer: the backend then leaves them. */
const currentLaunchOptions = async (appid: string): Promise<string | null> => {
  try {
    return await getAppLaunchOptions(Number(appid));
  } catch {
    return null;
  }
};

/** Unpatch: by the patch record at once, or a reset only after the user confirms what it changes. */
export const useUnpatch = (target: UnpatchTarget | null, onDone: () => void) => {
  const { start, ...review } = usePreview(target?.kind === "game" ? target.appid : target?.path ?? null);
  const onUnpatch = () => {
    if (!target) return;
    void start(
      async () => {
        const preview = await safeAsyncOperation<UnpatchPreview>(
          async () => target.kind === "game"
            ? previewUnpatchGame(target.appid, await currentLaunchOptions(target.appid))
            : previewUnpatchDirectory(target.path),
          "Unpatch -> preview"
        );
        return preview
          ? unpatchStep(preview, unpatchSubject(target))
          : { kind: "refused", message: unpatchOutcome(undefined) };
      },
      notify,
      async (token, confirmedReset, current) => {
        const options = target.kind === "game" ? await currentLaunchOptions(target.appid) : null;
        if (!current()) return;
        const result = await safeAsyncOperation<UnpatchResult>(
          () => target.kind === "game"
            ? unpatchGame(target.appid, options, confirmedReset, token)
            : runManualUnpatch(target.path, confirmedReset, token),
          "Unpatch -> unpatch"
        );
        if (target.kind === "game" && result?.status === "success" && typeof result.launch_options === "string") {
          setAppLaunchOptions(Number(target.appid), result.launch_options);
        }
        if (!current()) return;
        notify(unpatchOutcome(result));
        onDone();
      },
    );
  };

  return { ...review, onUnpatch };
};
