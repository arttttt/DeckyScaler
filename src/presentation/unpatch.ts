import type { UnpatchPreview, UnpatchResult } from "../api";
import type { PreviewStep } from "./confirmation";
import { BACKEND_DID_NOT_ANSWER } from "./words";

const EVIDENCE: Record<"marker" | "backups" | "leftovers", string> = {
  marker: "Decky Framegen patched this game.",
  backups: "Found backups Decky Framegen made.",
  leftovers: "Found files only early versions of Decky Framegen left behind.",
};

const listed = (label: string, names: string[]): string[] => (names.length ? [`${label}: ${names.join(", ")}`] : []);

export const unpatchStep = (preview: UnpatchPreview, subject: string): PreviewStep => {
  if (preview.status !== "success") return { kind: "refused", message: preview.message };
  if (!preview.confirmation) return { kind: "refused", message: "Missing unpatch preview. Try again." };
  if (preview.mode === "record") return { kind: "now", token: preview.confirmation };
  return {
    kind: "confirm",
    token: preview.confirmation,
    title: `Unpatch ${subject}?`,
    lines: [
      EVIDENCE[preview.evidence],
      `In ${preview.target_dir}:`,
      ...listed("Restore from backup", preview.restore),
      ...listed("Remove", preview.remove),
      ...(preview.unrecoverable.length
        ? [
            `No backup exists for ${preview.unrecoverable.join(", ")}. If the game shipped them, ` +
              `restore them with Steam's "Verify integrity of game files".`,
          ]
        : []),
      ...(preview.launch_options === null
        ? []
        : [
            preview.launch_options
              ? `Launch options become: ${preview.launch_options}`
              : "The plugin's launch options are cleared.",
          ]),
    ],
    okLabel: "Unpatch",
  };
};

/** How the confirmation names what is unpatched: the game's name, or the directory. */
export const unpatchSubject = (target: { kind: "game"; name: string } | { kind: "directory"; path: string }): string =>
  target.kind === "game" ? target.name : target.path;

export const unpatchOutcome = (result: UnpatchResult | undefined): string => {
  if (!result) return BACKEND_DID_NOT_ANSWER;
  return result.message ?? (result.status === "success" ? "Unpatched." : "Unpatch failed.");
};
