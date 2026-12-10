export type PendingSaveEffects<T> = {
  /** Holds the value being saved; null when there is none. */
  hold: (pending: T | null) => void;
  /** Saves it: the failure to show, or null once the backend has it. */
  save: () => Promise<string | null>;
  notify: (message: string) => void;
};

/** Saves a setting while its toggle holds the asked-for value. The value is let go only after the backend answered,
 *  so the toggle never falls back to the old one mid-save; a failure is said once it's let go. A save that throws
 *  lets it go too, so the toggle is never left locked. */
export const pendingSave = async <T,>(pending: T, { hold, save, notify }: PendingSaveEffects<T>): Promise<void> => {
  hold(pending);
  let failure: string | null;
  try {
    failure = await save();
  } finally {
    hold(null);
  }
  if (failure) notify(failure);
};
