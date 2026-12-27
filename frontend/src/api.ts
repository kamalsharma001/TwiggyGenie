import type { Phase } from "./format";
import { request } from "./services/client";

const rawBase = (import.meta.env.VITE_API_BASE_URL ?? "").trim().replace(/\/+$/, "");
if (import.meta.env.PROD && !rawBase) {
  throw new Error("VITE_API_BASE_URL must be configured for production builds.");
}
export const BASE = rawBase || "http://localhost:8000";

export interface Cards {
  restaurants?: { id: string; name: string; cuisine: string | null; rating: string | null; from_price_paise: number; eta_minutes: number | null }[];
  restaurant?: { id: string; name: string };
  dishes?: { id: string; name: string; price_paise: number; diet: string | null; spice_level: number | null; eligible: boolean; why_not: string | null; restaurant_id?: string; restaurant_name?: string; eta_minutes?: number | null }[];
  cart?: { items: { name: string; quantity: number; unit_price_paise: number }[]; total_paise: number };
  preview?: { restaurant: string; items: { name: string; quantity: number; unit_price_paise: number }[]; subtotal_paise: number; delivery_fee_paise: number; packaging_fee_paise: number; tax_paise: number; total_paise: number };
  order?: { order_id: string; status: string; total_paise: number };
}

export interface ToolTraceEntry {
  tool: string | null;
  ok: boolean;
  status: "ok" | "failed" | "rejected" | "stopped";
  ms: number | null;
  error_code: string | null;
}

export interface ChatReply {
  conversation_id: string;
  reply: string;
  phase: Phase;
  cards: Cards;
  tool_trace?: ToolTraceEntry[];
  error: string | null;
}
export type Action = { type: "menu"; restaurant_id: string } | { type: "add_to_cart"; dish_id: string; quantity?: number } | { type: "preview" };

const post = <T,>(path: string, body: unknown) => request<T>(path, "POST", body);

export const login = (email: string, password: string) =>
  post<{ access_token: string }>("/api/auth/login", { email, password });
export const signup = (body: Record<string, unknown>) => post<{ access_token: string }>("/api/auth/signup", body);
export const chat = (message: string, conversation_id?: string, action?: Action, request_id?: string, city?: string) =>
  post<ChatReply>("/api/genie/chat", { message, conversation_id, action, request_id, ...(city ? { city } : {}) });
