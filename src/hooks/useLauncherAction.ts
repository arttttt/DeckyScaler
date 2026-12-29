import { confirmLauncherAction, LauncherRequest, previewLauncherAction } from "../api/launchers";
import { launcherOutcome, launcherStep } from "../presentation/launcherPatch";
import { safeAsyncOperation } from "../utils";
import { usePreview } from "./usePreview";

/** Hold the request the user reviewed alongside its token, including for interrupted directory patches. */
export const useLauncherAction = (
  target: string, refused: (reason: string) => void, refresh: (result: string) => void,
) => {
  const { start, ...review } = usePreview(target);
  const onReview = (request: LauncherRequest) => void start(
    async () => launcherStep(request, await previewLauncherAction(request)),
    refused,
    async (token, _, current) => {
      const result = await safeAsyncOperation(() => confirmLauncherAction(request, token), "Confirm patch changes");
      if (current()) refresh(launcherOutcome(result));
    },
  );
  return { review, onReview };
};
