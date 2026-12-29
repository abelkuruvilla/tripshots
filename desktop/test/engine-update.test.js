// After an app update: the engine is fetched on its own, the person is told, and a running job is never cut off.
import { test, expect, vi, beforeEach } from "vitest";
const invoke = vi.fn();
vi.mock("@tauri-apps/api/core", () => ({ invoke: (...a) => invoke(...a) }));
import { catchUp } from "../src/lib/engineUpdate.js";
import { app } from "../src/lib/store.svelte.js";

let answer;
beforeEach(() => {
  app.toasts = [];
  app.jobs = [];
  invoke.mockReset();
  invoke.mockImplementation(async (cmd) => {
    if (cmd === "engine_catch_up") return answer();
    return { status: "ready", info: { url: "http://new", token: "t", version: "0.1.15" } };
  });
  vi.stubGlobal("fetch", async () => ({ ok: true, json: async () => ({}) }));
});
const started = () => invoke.mock.calls.filter(([c]) => c === "engine_start").length;

test("nothing is said when the engine is current or there is no connection", async () => {
  answer = () => null;
  await catchUp();
  answer = () => { throw "no connection"; };
  await catchUp();
  expect(app.toasts.length).toBe(0);
});

test("the new engine waits for the next launch, or starts when asked", async () => {
  answer = () => "0.1.15";
  const restarted = vi.fn();
  await catchUp(restarted);
  expect(app.toasts[0].text).toContain("0.1.15");
  expect(started()).toBe(0);
  await app.toasts[0].action.run();
  expect(started()).toBe(1);
  expect(app.engine.url).toBe("http://new");
  expect(restarted).toHaveBeenCalled();
});

test("a running job keeps its engine", async () => {
  answer = () => "0.1.15";
  await catchUp();
  app.jobs = [{ id: "a", state: "running" }];
  await app.toasts[0].action.run();
  expect(started()).toBe(0);
});
