import { BASE } from "../api";
import { clearAll, load, save } from "./store";
let token: string | undefined = load<string>("token");
export const setToken = (t?: string) => { token = t; if (t) save("token", t); else clearAll(); };
export const sessionToken = () => token;

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string) { super(message); }
}
/** No answer, a server failure or a request still running: the operation may or may not have happened. */
export const isUncertain = (e: unknown) =>
  !(e instanceof ApiError) || e.status >= 500 || e.code === "REQUEST_IN_PROGRESS";

const FRIENDLY: Record<string, string> = {
  REQUEST_IN_PROGRESS: "Still working on that. Try again in a few seconds.",
  BUDGET_EXCEEDED: "That would go over your budget. You can change it in Preferences.",
  RESTAURANT_CONFLICT: "Your cart has dishes from another restaurant.",
  ADDRESS_REQUIRED: "Add a delivery address in Preferences first.",
};
const sentence = (code: string) => { const s = code.replaceAll("_", " ").toLowerCase(); return s.charAt(0).toUpperCase() + s.slice(1) + "."; };

export async function request<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const res = await fetch(BASE + path, { method, body: body === undefined ? undefined : JSON.stringify(body),
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) } });
  if (res.status === 401 && token) { window.dispatchEvent(new Event("tg:expired")); throw new ApiError("Please sign in again.", 401); }
  if (!res.ok) {
    const e = await res.json().catch(() => null);
    const d: unknown = e?.detail ?? e?.error?.code ?? e?.code;
    if (Array.isArray(d)) {  // FastAPI validation errors
      const fields = (d as { loc: (string | number)[]; msg: string }[]).map((x) => `${x.loc.at(-1)}: ${x.msg}`);
      throw new ApiError(fields.join("; "), res.status, "VALIDATION");
    }
    const code = typeof d === "string" ? d : undefined;
    throw new ApiError(code ? FRIENDLY[code] ?? sentence(code) : `Request failed (${res.status}).`, res.status, code);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}
