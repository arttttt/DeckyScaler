import type { ConfirmationView, PreviewStep } from "../presentation/confirmation";
import { BACKEND_DID_NOT_ANSWER } from "../presentation/words";

export type Review = {
  confirmation: ConfirmationView;
  confirm: () => Promise<void>;
  cancel: () => void;
};

/** One outstanding preview or write. A dialog can only consume its own preview, once.
 *  Leaving the target invalidates pending reads and callbacks retained by Steam. */
export const previewFlow = (show: (state: "busy" | Review | null) => void) => {
  let active: object | null = null;
  const clear = () => {
    active = null;
    show(null);
  };
  const start = async (
    preview: () => Promise<PreviewStep>,
    refused: (message: string) => void,
    apply: (token: string, confirmed: boolean, current: () => boolean) => Promise<void>,
  ) => {
    if (active) return;
    const request = {};
    active = request;
    show("busy");
    let step: PreviewStep;
    try {
      step = await preview();
    } catch {
      step = { kind: "refused", message: BACKEND_DID_NOT_ANSWER };
    }
    if (active !== request) return;
    if (step.kind === "refused") {
      clear();
      refused(step.message);
      return;
    }
    const confirm = async () => {
      if (active !== request) return;
      const write = {};
      active = write;
      show("busy");
      const current = () => active === write;
      try {
        await apply(step.token, step.kind === "confirm", current);
      } catch {
        if (current()) refused(BACKEND_DID_NOT_ANSWER);
      } finally {
        if (current()) clear();
      }
    };
    if (step.kind === "now") return confirm();
    show({ confirmation: step, confirm, cancel: () => { if (active === request) clear(); } });
  };
  return { start, clear };
};
