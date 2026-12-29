// Updating the app leaves its engine as it was, so after an app update the matching engine is fetched in the
// background (engine_catch_up decides whether one is needed). The old one keeps running until the app restarts it.
// app.engineNew says how far that is; Settings > About shows it for as long as it's true.
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { app, startEngine, toast } from "./store.svelte.js";

let afterRestart = () => {};

export async function catchUp(restarted = () => {}) {
  afterRestart = restarted;
  let version = null;
  // progress only comes while an engine is being fetched, so nothing shows when there is nothing to do
  const un = await listen("engine-progress", ({ payload: p }) => {
    app.engineNew = { ready: false, percent: p.stage === "downloading" && p.total ? Math.round((p.done / p.total) * 100) : null };
  }).catch(() => () => {});
  try {
    version = await invoke("engine_catch_up");
  } catch {
    // offline, or being downloaded from Settings: the next start tries again
  } finally {
    un();
  }
  app.engineNew = version ? { ready: true, version } : null;
  if (version) toast(`Engine ${version} is ready. It starts with the app's next launch`, "ok", { label: "Use it now", run: useNewEngine });
}

/** Switch to the engine that is waiting, unless a job is using the old one. */
export async function useNewEngine() {
  if (app.jobs.some((j) => j.state === "running")) return toast("A job is still running. The new engine starts with the app's next launch", "info");
  const st = await startEngine(true);
  if (st.status !== "ready") return toast(st.error || "The new engine didn't start", "error");
  app.engineNew = null;
  afterRestart();
}
