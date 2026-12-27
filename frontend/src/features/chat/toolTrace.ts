import type { ToolTraceEntry } from "../../api";

const TOOL_LABELS: Record<string, string> = {
  search_restaurants: "Search restaurants",
  get_menu: "Get menu",
  add_to_cart: "Add to cart",
  view_cart: "View cart",
  preview_order: "Preview order",
  place_order: "Place order",
  track_order: "Track order",
  cancel_order: "Cancel order",
  unknown_tool: "Unknown tool",
};

const SAFE_CODE = /^[A-Z][A-Z0-9_]{0,48}$/;

export function toolLabel(name: string | null): string {
  if (!name) return "Round limit";
  return TOOL_LABELS[name] ?? "Unknown tool";
}

export function safeErrorCode(code: string | null): string | null {
  if (!code) return null;
  return SAFE_CODE.test(code) ? code : "ERROR";
}

export function summarizeTrace(entries: ToolTraceEntry[]): {
  count: number;
  totalMs: number;
  hasMs: boolean;
  issues: number;
} {
  let totalMs = 0;
  let hasMs = false;
  let issues = 0;
  for (const entry of entries) {
    if (typeof entry.ms === "number" && Number.isFinite(entry.ms) && entry.ms >= 0) {
      totalMs += entry.ms;
      hasMs = true;
    }
    if (!entry.ok) issues += 1;
  }
  return { count: entries.length, totalMs, hasMs, issues };
}
