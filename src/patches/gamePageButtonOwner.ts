import type { GamePageButtonAnswer, PluginPreferences } from "../api";
import { keepAnswer } from "../hooks/keepAnswer";
import { BACKEND_DID_NOT_ANSWER } from "../presentation/words";

export type GamePageButtonEffects = {
  /** Puts the button on Steam's game pages; returns what takes it off. */
  patch: () => () => void;
  /** Reads the plugin's preferences; undefined when the backend didn't answer. */
  read: () => Promise<PluginPreferences | undefined>;
  /** Saves whether the button shows; undefined when the backend didn't answer. */
  save: (on: boolean) => Promise<GamePageButtonAnswer | undefined>;
};

/** The one owner of the DeckyScaler button on Steam's game pages: whether the user wants it, and the patch that puts
 *  it there. Decky applies a route patch and takes it off live, so a change shows the next time a game page
 *  renders, with no Steam restart. */
export const gamePageButtonOwner = ({ patch, read, save }: GamePageButtonEffects) => {
  let shown: boolean | null = null;
  let unpatch: (() => void) | null = null;
  let stopped = false;
  const listeners = new Set<() => void>();

  const show = (on: boolean): void => {
    if (stopped) return;
    if (on && !unpatch) unpatch = patch();
    if (!on && unpatch) {
      unpatch();
      unpatch = null;
    }
    shown = on;
    listeners.forEach((listener) => listener());
  };

  const readAgain = async (): Promise<PluginPreferences | undefined> => {
    const preferences = await read();
    if (preferences) show(preferences.game_page_button);
    return preferences;
  };

  return {
    /** As the plugin loads: the button shows as the preference says. If the backend doesn't answer, the button
     *  shows, as it always did before it could be turned off. */
    start: async (): Promise<void> => show((await read())?.game_page_button ?? true),
    /** As the plugin unloads: the button comes off, and nothing puts it back. */
    stop: (): void => {
      stopped = true;
      unpatch?.();
      unpatch = null;
    },
    /** Saves the user's choice and shows what the backend kept: the failure to show, or null. */
    set: (on: boolean): Promise<string | null> =>
      keepAnswer({
        save: () => save(on),
        keep: (answer) => show(answer.game_page_button),
        readAgain,
        noAnswer: () => BACKEND_DID_NOT_ANSWER,
      }),
    subscribe: (listener: () => void): (() => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    /** Whether the button shows; null until the preference is read. */
    current: (): boolean | null => shown,
  };
};
