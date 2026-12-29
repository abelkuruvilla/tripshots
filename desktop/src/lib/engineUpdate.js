// Updating the app leaves its engine as it was, so after an app update the matching engine is fetched in the
// background (engine_catch_up decides whether one is needed). The old one keeps running until the app restarts it.
import { invoke } from "@tauri-apps/api/core";
import { app, startEngine, toast } from "./store.svelte.js";

export async function catchUp(restarted = () => {}) {
  let version;
  try {
    version = await invoke("engine_catch_up");
  } catch {
    return;   // offline, or being downloaded from Settings: the next start tries again
  }
  if (!version) return;
  toast(`Engine ${version} is ready. It starts with the app's next launch`, "ok", {
    label: "Use it now",
    run: async () => {
      if (app.jobs.some((j) => j.state === "running")) return toast("A job is still running. The new engine starts with the app's next launch", "info");
      const st = await startEngine(true);
      if (st.status !== "ready") return toast(st.error || "The new engine didn't start", "error");
      restarted();
    },
  });
}
