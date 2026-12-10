import { describe, expect, it, vi } from "vitest";
import { pendingSave } from "./pendingSave";

describe("saving a setting behind its toggle", () => {
  it("holds the value until the backend answered, then lets it go", async () => {
    const held: (boolean | null)[] = [];
    let answer: (failure: string | null) => void = () => undefined;
    const notify = vi.fn();
    const saving = pendingSave(true, {
      hold: (value) => held.push(value),
      save: () => new Promise<string | null>((resolve) => (answer = resolve)),
      notify,
    });
    expect(held).toEqual([true]);
    answer(null);
    await saving;
    expect(held).toEqual([true, null]);
    expect(notify).not.toHaveBeenCalled();
  });

  it("lets the value go, then says why the save failed", async () => {
    const steps: string[] = [];
    await pendingSave(false, {
      hold: (value) => steps.push(`hold ${value}`),
      save: async () => "Couldn't save: disk full",
      notify: (message) => steps.push(`notify ${message}`),
    });
    expect(steps).toEqual(["hold false", "hold null", "notify Couldn't save: disk full"]);
  });

  it("lets the value go when the save throws, so the toggle isn't left locked", async () => {
    const held: (boolean | null)[] = [];
    const notify = vi.fn();
    const saving = pendingSave(true, { hold: (value) => held.push(value), save: async () => Promise.reject(new Error("gone")), notify });
    await expect(saving).rejects.toThrow("gone");
    expect(held).toEqual([true, null]);
    expect(notify).not.toHaveBeenCalled();
  });
});
