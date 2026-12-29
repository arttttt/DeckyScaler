import { ConfirmModal, showModal } from "@decky/ui";
import { useEffect } from "react";
import type { ConfirmationView } from "../presentation/confirmation";

/** Shows the confirmation while there is one; renders nothing in the page itself. */
export function Confirmation({
  confirmation,
  onConfirm,
  onCancel,
}: {
  confirmation: ConfirmationView | null;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  useEffect(() => {
    if (!confirmation) return;
    const modal = showModal(
      <ConfirmModal
        strTitle={confirmation.title}
        strDescription={
          <>
            {confirmation.lines.map((line, index) => (
              <div key={index} style={{ overflowWrap: "anywhere", whiteSpace: "pre-line" }}>{line}</div>
            ))}
          </>
        }
        strOKButtonText={confirmation.okLabel}
        strCancelButtonText={confirmation.cancelLabel}
        bAlertDialog={confirmation.alert}
        onOK={onConfirm}
        onCancel={onCancel}
      />
    );
    return () => modal.Close();
  }, [confirmation]);
  return null;
}
