/** A question asked before an action. An alert has only OK. */
export type ConfirmationView = { title: string; lines: string[]; okLabel: string; cancelLabel?: string; alert?: boolean };

export type PreviewStep =
  | { kind: "refused"; message: string }
  | { kind: "now"; token: string }
  | ({ kind: "confirm"; token: string } & ConfirmationView);
