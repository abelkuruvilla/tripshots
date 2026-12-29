// App state and the engine client. The engine (`tripshots serve`) runs on 127.0.0.1 with a random token the
// Rust side chose; every call carries it. Media (<video>, <img>) use ?t= because they can't set headers.
import { invoke } from "@tauri-apps/api/core";
import { kindName } from "./steps.js";
import { track } from "./telemetry.js";

export const app = $state({
  engine: null, // { url, token, version, path, source }
  engineState: null, // what the Rust side reports: status, error, installed_version, platform, app_version
  engineNew: null, // a newer engine on its way: { ready, percent } then { ready: true, version } (engineUpdate.js)
  status: null, // /api/status
  ai: null, // /api/ai: which AI is ready
  focus: null, // a section a view should scroll to when it opens
  view: "reels",
  reel: null, // plan path of the open reel
  reels: [],
  jobs: [],
  toasts: [],
  prefill: null, // fields another view hands to Make (a style picked in Styles)
  makeJob: null, // the job Make is showing, so it is still there when you come back
});

export async function startEngine(restart = false) {
  const st = await invoke("engine_start", { restart });
  app.engineState = st;
  app.engine = st.info || null;
  if (app.engine) await refreshStatus();
  return st;
}

export async function api(path, body) {
  if (!app.engine) throw new Error("the engine isn't running");
  const res = await fetch(app.engine.url + path, {
    method: body === undefined ? "GET" : "POST",
    headers: { Authorization: `Bearer ${app.engine.token}`, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || `${res.status} ${res.statusText}`);
    err.fromEngine = true;   // the engine already noted its own crashes (telemetry.js skips these)
    throw err;
  }
  if (path === "/api/edit") for (const e of body.edits || []) if (e && e.op) track("edit", { op: String(e.op) });
  return data;
}

export function media(path, bust) {
  if (!path || !app.engine) return "";
  const v = bust ? `&v=${bust}` : "";
  return `${app.engine.url}/api/file?t=${app.engine.token}&path=${encodeURIComponent(path)}${v}`;
}

export async function refreshStatus() {
  app.status = await api("/api/status");
}

export async function refreshAi() {
  app.ai = await api("/api/ai").catch(() => app.ai);
}

export async function refreshReels() {
  app.reels = await api("/api/reels");
}

export function toast(text, kind = "info", action = null) {
  const id = Math.random().toString(36).slice(2);
  app.toasts.push({ id, text, kind, action });
  setTimeout(() => dismiss(id), kind === "error" ? 10000 : action ? 9000 : 5000);
  return id;
}

export function dismiss(id) {
  app.toasts = app.toasts.filter((t) => t.id !== id);
}

export function openReel(plan) {
  app.reel = plan;
  app.view = "reel";
}

export async function startJob(kind, fields, label) {
  const st = await api("/api/jobs", { kind, ...fields });
  if (!["make", "ask", "caption"].includes(kind)) toast(`${label || kind}: started`, "info");  // those show their own progress
  await pollJobs();
  return st;
}

// ---------------------------------------------------------------- job watching
const finished = new Set();
let timer = null;

export async function pollJobs() {
  if (!app.engine) return;
  let list;
  try {
    list = await api("/api/jobs?n=20");
  } catch {
    return;
  }
  const before = new Map(app.jobs.map((j) => [j.id, j.state]));
  app.jobs = list;
  for (const j of list) {
    if (before.get(j.id) === "running" && j.state !== "running" && !finished.has(j.id)) {
      finished.add(j.id);
      onFinished(j.id);
    }
  }
}

async function onFinished(id) {
  const st = await api(`/api/jobs/${id}`).catch(() => null);
  if (!st) return;
  const what = st.label || kindName[st.kind] || st.kind;
  if (st.state === "failed") {
    toast(`${what} failed: ${st.error || "see Activity"}`, "error", { label: "Details", run: () => (app.view = "jobs") });
    return;
  }
  const res = st.result || {};
  const plan = res.plan || (res.variants && res.variants[0] && res.variants[0].plan);
  if (["make", "render", "ask"].includes(st.kind)) {
    await refreshReels().catch(() => {});
    if (res.question) toast(`${what}: one question for you`, "info", { label: "Answer", run: () => (app.view = "make") });
    else toast(plan ? (st.kind === "render" ? `${what} rendered` : "Your reel is ready") : `${what}: done`, "ok",
               plan && app.reel !== plan ? { label: "Open", run: () => openReel(plan) } : null);
  } else if (st.kind === "capcut") {
    toast(`“${res.project}” is in CapCut`, "ok");
  } else if (st.kind !== "caption") {
    toast(`${what}: done`, "ok");
  }
  if (st.kind === "learn") refreshStatus().catch(() => {});
}

export function watchJobs() {
  if (timer) return;
  const tick = async () => {
    await pollJobs();
    const busy = app.jobs.some((j) => j.state === "running");
    timer = setTimeout(tick, busy ? 1500 : 6000);
  };
  tick();
}

// ---------------------------------------------------------------- little helpers
// Timecode, the one format for media time everywhere: 0:13.9, 1:02.4
export function tc(s) {
  if (s == null || isNaN(s)) return "";
  const t = Math.max(0, Math.round(+s * 10) / 10);
  const m = Math.floor(t / 60);
  return `${m}:${(t - m * 60).toFixed(1).padStart(4, "0")}`;
}

// Clock time a job has been running: 0:25, 3:10
export function clock(s) {
  if (s == null) return "";
  const m = Math.floor(s / 60);
  return `${m}:${String(Math.round(s % 60)).padStart(2, "0")}`;
}

export function ago(ts) {
  const d = Date.now() / 1000 - ts;
  if (d < 90) return "just now";
  if (d < 3600) return `${Math.round(d / 60)} min ago`;
  if (d < 86400) return `${Math.round(d / 3600)} h ago`;
  return new Date(ts * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
