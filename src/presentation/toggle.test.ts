import { describe, expect, it } from "vitest";
import { savedToggle } from "./toggle";

describe("a toggle for a saved setting", () => {
  it("shows the saved value, and can be tapped, when nothing is being saved", () => {
    expect(savedToggle(true, null)).toEqual({ on: true, enabled: true });
    expect(savedToggle(false, null)).toEqual({ on: false, enabled: true });
  });

  it("shows the value being saved, locked, until the backend has it", () => {
    expect(savedToggle(false, true)).toEqual({ on: true, enabled: false });
    expect(savedToggle(true, false)).toEqual({ on: false, enabled: false });
  });
});
