/** What saving a setting answers: what the backend now has, or why it couldn't. */
export type SettingAnswer = { status: "success" } | { status: "error"; message: string };

export type KeepAnswerEffects<A extends SettingAnswer, R> = {
  /** Asks the backend to save; undefined when it didn't answer. */
  save: () => Promise<A | undefined>;
  /** Keeps what the backend answered it now has. */
  keep: (answer: Extract<A, { status: "success" }>) => void;
  /** Reads the setting again; used only when the save got no answer. */
  readAgain: () => Promise<R>;
  /** What to say when the save got no answer, given what the read again found. */
  noAnswer: (readAgain: R) => string;
};

/** Saving a setting and keeping what the backend made of it: the failure to show, or null. An answer is kept as it
 *  is, with no second read; a refusal says why; only a save without an answer reads the setting again, to learn
 *  whether it happened. */
export const keepAnswer = async <A extends SettingAnswer, R>({
  save,
  keep,
  readAgain,
  noAnswer,
}: KeepAnswerEffects<A, R>): Promise<string | null> => {
  const answer = await save();
  if (!answer) return noAnswer(await readAgain());
  if (answer.status === "error") return (answer as Extract<SettingAnswer, { status: "error" }>).message;
  keep(answer as Extract<A, { status: "success" }>);
  return null;
};
