import { useLayoutEffect, useState } from "react";
import { previewFlow, Review } from "./previewFlow";

export const usePreview = (target: string | null) => {
  const [state, show] = useState<"busy" | Review | null>(null);
  const [flow] = useState(() => previewFlow(show));
  useLayoutEffect(() => flow.clear, [flow, target]);
  const review = state === "busy" ? null : state;
  return {
    start: flow.start,
    busy: state !== null,
    confirmation: review?.confirmation ?? null,
    onConfirm: () => void review?.confirm(),
    onCancel: () => review?.cancel(),
  };
};
