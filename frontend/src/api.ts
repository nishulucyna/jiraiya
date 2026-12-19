// Bridge to the local Python backend. The Tauri shell starts it and tells us its port and
// one-time token; every request carries that token. Nothing here is persisted.
import { invoke } from "@tauri-apps/api/core";

type Info = { port: number; token: string };
let info: Info | null = null;

export class ApiError extends Error {
  kind: string;
  action: string;
  extra: Record<string, any>;
  constructor(message: string, payload: Record<string, any> = {}) {
    super(message);
    this.kind = payload.kind || "error";
    this.action = payload.action || "";
    this.extra = payload;
  }
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export async function connectBackend(): Promise<void> {
  for (let i = 0; i < 150; i++) {
    const r = await invoke<Info | null>("backend_info");
    if (r) {
      info = r;
      return;
    }
    await sleep(200);
  }
  throw new Error("The story backend did not start within 30 seconds.");
}

export async function api<T = any>(path: string, body: Record<string, any> = {}, signal?: AbortSignal): Promise<T> {
  if (!info) throw new ApiError("Backend not connected.");
  let res: Response;
  try {
    res = await fetch(`http://127.0.0.1:${info.port}/api/${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Jiraiya-Token": info.token },
      body: JSON.stringify(body),
      signal,
    });
  } catch (e: any) {
    if (e?.name === "AbortError") throw e;
    throw new ApiError("Lost contact with the story backend.", { kind: "backend" });
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = data?.error || {};
    throw new ApiError(err.message || `Request failed (HTTP ${res.status}).`, err);
  }
  return data as T;
}
