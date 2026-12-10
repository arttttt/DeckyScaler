import { describe, expect, it, vi } from "vitest";
import type { GamePageButtonAnswer, PluginPreferences } from "../api";
import { gamePageButtonOwner } from "./gamePageButtonOwner";

/** Steam's game pages as the owner sees them: how many times the button was put up, and whether it is up now. */
const world = (stored: PluginPreferences | undefined, answer?: GamePageButtonAnswer) => {
  const page = { patched: 0, up: false };
  const read = vi.fn(async () => stored);
  const save = vi.fn(async (_on: boolean) => answer);
  const owner = gamePageButtonOwner({
    patch: () => {
      page.patched += 1;
      page.up = true;
      return () => {
        page.up = false;
      };
    },
    read,
    save,
  });
  return { page, owner, read, save };
};

describe("the button on Steam's game pages", () => {
  it("shows as the plugin loads, unless the user turned it off", async () => {
    const on = world({ game_page_button: true });
    await on.owner.start();
    expect(on.page).toEqual({ patched: 1, up: true });
    expect(on.owner.current()).toBe(true);

    const off = world({ game_page_button: false });
    await off.owner.start();
    expect(off.page).toEqual({ patched: 0, up: false });
    expect(off.owner.current()).toBe(false);
  });

  it("shows as it always did when the backend doesn't answer as the plugin loads", async () => {
    const { page, owner } = world(undefined);
    await owner.start();
    expect(page.up).toBe(true);
    expect(owner.current()).toBe(true);
  });

  it("isn't known until the preference is read", () => {
    expect(world({ game_page_button: true }).owner.current()).toBeNull();
  });

  it("comes off and goes back up as the backend keeps the user's choice, telling who watches", async () => {
    const { page, owner, save } = world({ game_page_button: true }, { status: "success", game_page_button: false });
    await owner.start();
    const watcher = vi.fn();
    owner.subscribe(watcher);

    expect(await owner.set(false)).toBeNull();
    expect(save).toHaveBeenCalledWith(false);
    expect(page.up).toBe(false);
    expect(owner.current()).toBe(false);
    expect(watcher).toHaveBeenCalled();

    save.mockResolvedValueOnce({ status: "success", game_page_button: true });
    expect(await owner.set(true)).toBeNull();
    expect(page).toEqual({ patched: 2, up: true });
  });

  it("stays as it was when the backend refuses the change, and says why", async () => {
    const { page, owner } = world({ game_page_button: true }, { status: "error", message: "Couldn't save the game page button: read-only" });
    await owner.start();

    expect(await owner.set(false)).toBe("Couldn't save the game page button: read-only");
    expect(page.up).toBe(true);
    expect(owner.current()).toBe(true);
  });

  it("follows what a read again finds when the save got no answer", async () => {
    const { page, owner, read } = world({ game_page_button: true }, undefined);
    await owner.start();
    read.mockResolvedValueOnce({ game_page_button: false });

    expect(await owner.set(false)).toBe("The plugin backend did not answer.");
    expect(page.up).toBe(false);
    expect(owner.current()).toBe(false);
  });

  it("puts up no second button when a read again finds it still on, so the next turn-off takes it off", async () => {
    const { page, owner, read, save } = world({ game_page_button: true }, undefined);
    await owner.start();
    read.mockResolvedValueOnce({ game_page_button: true });

    expect(await owner.set(false)).toBe("The plugin backend did not answer.");
    expect(page).toEqual({ patched: 1, up: true });

    save.mockResolvedValueOnce({ status: "success", game_page_button: false });
    expect(await owner.set(false)).toBeNull();
    expect(page).toEqual({ patched: 1, up: false });
  });

  it("follows what the backend kept, not what was asked", async () => {
    const { page, owner } = world({ game_page_button: true }, { status: "success", game_page_button: true });
    await owner.start();

    expect(await owner.set(false)).toBeNull();
    expect(page).toEqual({ patched: 1, up: true });
    expect(owner.current()).toBe(true);
  });

  it("stops telling a watcher that unsubscribed", async () => {
    const { owner, save } = world({ game_page_button: true });
    await owner.start();
    const watcher = vi.fn();
    const unsubscribe = owner.subscribe(watcher);
    unsubscribe();
    save.mockResolvedValueOnce({ status: "success", game_page_button: false });

    await owner.set(false);
    expect(watcher).not.toHaveBeenCalled();
  });

  it("comes off as the plugin unloads, and nothing late puts it back", async () => {
    const { page, owner } = world({ game_page_button: true }, { status: "success", game_page_button: true });
    await owner.start();

    owner.stop();
    expect(page.up).toBe(false);
    await owner.set(true);
    expect(page).toEqual({ patched: 1, up: false });
  });
});
