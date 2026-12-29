import { expect, it, vi } from "vitest";
import { previewFlow, Review } from "./previewFlow";
import { BACKEND_DID_NOT_ANSWER } from "../presentation/words";

const question = (token: string) => ({ kind: "confirm" as const, token, title: token, lines: [], okLabel: "Apply" });

it("releases the controls after a rejected read or write and ignores errors for the last game", async () => {
  const show = vi.fn();
  const flow = previewFlow(show);
  const fail = async () => { throw new Error("offline"); };
  const refused = vi.fn();
  const run = () => flow.start(async () => ({ kind: "now", token: "A" }), refused, fail);
  await flow.start(fail, refused, fail);
  expect(show).toHaveBeenLastCalledWith(null);
  await run();
  expect(show).toHaveBeenLastCalledWith(null);
  const late = flow.start(fail, refused, fail);
  flow.clear();
  await late;
  expect(refused.mock.calls).toEqual([[BACKEND_DID_NOT_ANSWER], [BACKEND_DID_NOT_ANSWER]]);
});

it("only applies the reviewed request once, even with callbacks from a cancelled or closed dialog", async () => {
  const dialogs: Review[] = [];
  const flow = previewFlow((state) => { if (state && state !== "busy") dialogs.push(state); });
  const apply = vi.fn(async () => {});
  const start = (token: string) => flow.start(async () => question(token), vi.fn(), apply);
  await start("cancelled");
  dialogs[0].cancel();
  await start("closed");
  flow.clear();
  await start("current");
  await dialogs[0].confirm();
  dialogs[1].cancel();
  await dialogs[1].confirm();
  expect(apply).not.toHaveBeenCalled();
  await Promise.all([dialogs[2].confirm(), dialogs[2].confirm()]);
  expect(apply).toHaveBeenCalledTimes(1);
  expect(apply).toHaveBeenCalledWith("current", true, expect.any(Function));
});

it("discards a late unpatch preview after navigation and keeps a refusal visible", async () => {
  const flow = previewFlow(vi.fn());
  const apply = vi.fn(async () => {});
  const refused = vi.fn();
  const first = flow.start(async () => ({ kind: "now", token: "A" }), refused, apply);
  flow.clear();
  const next = flow.start(async () => ({ kind: "refused", message: "Files changed" }), refused, apply);
  await Promise.all([first, next]);
  expect(apply).not.toHaveBeenCalled();
  expect(refused).toHaveBeenCalledWith("Files changed");
  await flow.start(async () => ({ kind: "now", token: "B" }), refused, apply);
  expect(apply).toHaveBeenCalledWith("B", false, expect.any(Function));
});
