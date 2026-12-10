import type { DeveloperModeAnswer, PluginBuild } from "../api";
import {
  DeveloperModeChange,
  confirmedDeveloperModeChange,
  developerModeChange,
  developerModeNoAnswer,
} from "../presentation/updates";
import { keepAnswer } from "./keepAnswer";
import { pendingSave } from "./pendingSave";

export type DeveloperModeSaveEffects = {
  /** Asks the backend to save Developer mode; undefined when it didn't answer. */
  save: (on: boolean) => Promise<DeveloperModeAnswer | undefined>;
  /** Keeps the mode the backend answered with as the running build's. */
  keep: (developerMode: boolean) => void;
  /** Reads the running build again; null when that got no answer either. */
  readBuild: () => Promise<PluginBuild | null>;
};

/** Saving Developer mode through keepAnswer: the failure to show, or null once the backend has it. Without an answer
 *  the build is read again, and the line says whether the mode is what was asked all the same. */
export const saveDeveloperMode = (on: boolean, { save, keep, readBuild }: DeveloperModeSaveEffects): Promise<string | null> =>
  keepAnswer({
    save: () => save(on),
    keep: (answer) => keep(answer.developer_mode),
    readAgain: readBuild,
    noAnswer: (build) => developerModeNoAnswer(on, build),
  });

export type DeveloperModeEffects = {
  /** Holds the change being asked for or saved; null when there is none. */
  setChange: (change: DeveloperModeChange | null) => void;
  /** Saves Developer mode; the failure to show, or null once the backend has it. */
  save: (on: boolean) => Promise<string | null>;
  notify: (message: string) => void;
};

/** The Developer mode toggle's steps. A turn-on waits for the confirmation; a confirmed turn-on and a turn-off are
 *  saved through pendingSave. */
export const developerModeFlow = ({ setChange, save, notify }: DeveloperModeEffects) => {
  const saveChange = (saving: DeveloperModeChange): Promise<void> =>
    pendingSave(saving, { hold: setChange, save: () => save(saving.on), notify });

  return {
    onToggle: (on: boolean): Promise<void> => {
      const next = developerModeChange(on);
      if (next.stage === "saving") return saveChange(next);
      setChange(next);
      return Promise.resolve();
    },
    /** `asked` is the change the confirmation was shown for. */
    onConfirm: (asked: DeveloperModeChange | null): Promise<void> =>
      asked ? saveChange(confirmedDeveloperModeChange(asked)) : Promise.resolve(),
    onCancel: (): void => setChange(null),
  };
};
