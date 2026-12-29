// After an app update: the engine is fetched on its own, the person is told, and a running job is never cut off.
import { test, expect, vi, beforeEach } from "vitest";
const invoke = vi.fn();
vi.mock("@tauri-apps/api/core", () => ({ invoke: (...a) => invoke(...a) }));
let progress = null;   // the listener while an engine is being fetched
vi.mock("@tauri-apps/api/event", () => ({ listen: async (_, f) => ((progress = f), () => (progress = null)) }));
import { mount, unmount, flushSync } from "svelte";
import { catchUp } from "../src/lib/engineUpdate.js";
import Settings from "../src/views/Settings.svelte";
import { app } from "../src/lib/store.svelte.js";

let answer;
beforeEach(() => {
  app.toasts = [];
  app.jobs = [];
  app.engineNew = null;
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
  expect(app.engineNew).toBe(null);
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

test("Settings shows the download, then a button that switches to the new engine", async () => {
  app.engine = { url: "http://old", token: "t", version: "0.1.14", source: "installed" };
  let finish;
  answer = () => new Promise((r) => (finish = r));
  const view = mount(Settings, { target: document.body });
  const about = () => (flushSync(), document.getElementById("about"));
  try {
    expect(about().textContent).not.toContain("new engine");
    const done = catchUp();
    await vi.waitFor(() => expect(finish).toBeTruthy());
    progress({ payload: { stage: "downloading", done: 50, total: 200 } });
    expect(about().textContent).toContain("Downloading the new engine, 25%");
    finish("0.1.15");
    await done;
    expect(progress).toBe(null);
    app.toasts = [];   // the message is gone; Settings still says so
    expect(about().textContent).toContain("0.1.15 is ready, restart to use it");
    const button = () => [...about().querySelectorAll("button")].find((b) => b.textContent === "Restart engine");
    button().click();
    await vi.waitFor(() => expect(app.engineNew).toBe(null));
    expect(started()).toBe(1);
    expect(about().textContent).not.toContain("is ready");
    expect(button()).toBe(undefined);
  } finally {
    await unmount(view);
  }
});
