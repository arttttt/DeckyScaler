import { describe, expect, it, vi } from "vitest";
import { keepAnswer } from "./keepAnswer";

type Answer = { status: "success"; on: boolean } | { status: "error"; message: string };

const effects = (answer: Answer | undefined, readAgain = "read again") => ({
  save: vi.fn(async () => answer),
  keep: vi.fn(),
  readAgain: vi.fn(async () => readAgain),
  noAnswer: vi.fn((found: string) => `no answer; ${found}`),
});

describe("saving a setting and keeping the backend's answer", () => {
  it("keeps the answer, and reads nothing again", async () => {
    const steps = effects({ status: "success", on: true });
    expect(await keepAnswer(steps)).toBeNull();
    expect(steps.keep).toHaveBeenCalledWith({ status: "success", on: true });
    expect(steps.readAgain).not.toHaveBeenCalled();
  });

  it("says why a refused save failed, and keeps nothing", async () => {
    const steps = effects({ status: "error", message: "disk full" });
    expect(await keepAnswer(steps)).toBe("disk full");
    expect(steps.keep).not.toHaveBeenCalled();
    expect(steps.readAgain).not.toHaveBeenCalled();
  });

  it("reads again after a save without an answer, and says what it found", async () => {
    const steps = effects(undefined, "it is on");
    expect(await keepAnswer(steps)).toBe("no answer; it is on");
    expect(steps.keep).not.toHaveBeenCalled();
  });
});
