// The Settings page on a computer where nothing is set up: no AI, no folders, no tools (fresh-install.json is what
// the engine answers there: server.ai_status() and server.status() with an empty home).
import { test, expect, vi, beforeEach, afterEach } from "vitest";
import { mount, unmount, tick } from "svelte";
import fresh from "./fresh-install.json";
vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn(async () => ({})) }));
import AiSetup from "../src/views/AiSetup.svelte";
import Settings from "../src/views/Settings.svelte";
import { app } from "../src/lib/store.svelte.js";

const wait = async () => {
  for (let i = 0; i < 5; i++) {
    await tick();
    await new Promise((r) => setTimeout(r, 5));
  }
};
let view = null;
async function show(Component) {
  view = mount(Component, { target: document.body });
  await wait();
}

beforeEach(() => {
  Element.prototype.scrollIntoView = () => {};
  window.matchMedia ||= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  vi.stubGlobal("fetch", async (url) => {
    const u = String(url);
    const body = u.includes("/api/ai") ? fresh.ai : /\/api\/(status|settings)/.test(u) ? fresh.status : {};
    return { ok: true, json: async () => structuredClone(body) };
  });
  app.engine = { url: "http://engine", token: "t" };
  app.status = structuredClone(fresh.status);
});
afterEach(async () => {
  if (view) await unmount(view);
  view = null;
  document.body.innerHTML = "";
});

for (const [name, Component] of [["the AI section", AiSetup], ["the whole Settings page", Settings]])
  test(`${name} lists the AIs instead of spinning`, async () => {
    await show(Component);
    expect(document.querySelector("#ai .empty .spin")).toBeNull();
    expect(document.querySelectorAll("#ai .prov").length).toBe(fresh.ai.every.length);
  });

test("every AI's steps open", async () => {
  await show(AiSetup);
  const heads = [...document.querySelectorAll(".prov button.head")];
  expect(heads.length).toBe(fresh.ai.every.length);
  for (const head of heads) {
    if (head.getAttribute("aria-expanded") !== "true") head.click();
    await wait();
    expect(head.closest(".prov").querySelector(".body")).not.toBeNull();
  }
});

test("the Claude token can be typed and saved", async () => {
  await show(AiSetup);
  const input = document.querySelector('[aria-label="Claude token"]');
  const save = input.nextElementSibling;
  expect(save.disabled).toBe(true);
  input.value = "abc";
  input.dispatchEvent(new Event("input", { bubbles: true }));
  await wait();
  expect(save.disabled).toBe(false);
  save.click();
  await wait();
  expect(input.value).toBe("");
});
