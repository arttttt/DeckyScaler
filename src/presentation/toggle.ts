/** A toggle for a setting the backend saves. While a change is being saved the toggle shows it and can't be tapped;
 *  after that, and after a failed save, it shows the saved value again. Steam's toggle keeps its own state and follows
 *  `checked` only when that changes, so this is what turns it back after a cancel or a failure. */
export const savedToggle = (saved: boolean, pending: boolean | null): { on: boolean; enabled: boolean } => ({
  on: pending ?? saved,
  enabled: pending === null,
});
