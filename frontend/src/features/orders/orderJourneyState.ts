/**
 * Pure state helpers for the OrderJourney animation layer.
 * Uses only real backend order statuses; never invents intermediate states.
 */

export const ORDER_FLOW = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"] as const;
export type OrderStatus = (typeof ORDER_FLOW)[number] | "CANCELLED";

const STORAGE_KEY = "tg:seen_order_states";

function readStore(): Record<string, true> {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? (parsed as Record<string, true>) : {};
  } catch {
    return {};
  }
}

function writeStore(map: Record<string, true>): void {
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(map));
  } catch {
    // Ignore storage quota/privacy failures; UI still renders calmly.
  }
}

export function statusKey(orderId: string, status: string): string {
  return `${orderId}:${status}`;
}

export function hasSeenStatus(orderId: string, status: string): boolean {
  return Boolean(readStore()[statusKey(orderId, status)]);
}

export function markStatusSeen(orderId: string, status: string): void {
  const next = readStore();
  next[statusKey(orderId, status)] = true;
  // Keep store bounded so long sessions never accumulate unbounded keys.
  const keys = Object.keys(next);
  if (keys.length > 200) {
    for (const old of keys.slice(0, keys.length - 200)) delete next[old];
  }
  writeStore(next);
}

export function journeyStepIndex(status: string): number {
  return ORDER_FLOW.indexOf(status as (typeof ORDER_FLOW)[number]);
}

export interface JourneyCopy {
  title: string;
  subtitle: string;
}

export function journeyCopy(status: string, restaurant: string): JourneyCopy {
  switch (status) {
    case "PLACED":
      return {
        title: "Order placed",
        subtitle: `Sent to ${restaurant}. Waiting for the kitchen to accept.`,
      };
    case "ACCEPTED":
      return {
        title: "Accepted by restaurant",
        subtitle: `${restaurant} has confirmed your order and is queuing preparation.`,
      };
    case "PREPARING":
      return {
        title: "Preparing your meal",
        subtitle: `The kitchen at ${restaurant} is cooking your order now.`,
      };
    case "OUT_FOR_DELIVERY":
      return {
        title: "Out for delivery",
        subtitle: `Your order from ${restaurant} is on its way.`,
      };
    case "DELIVERED":
      return {
        title: "Delivered",
        subtitle: `Completed by ${restaurant}. Enjoy your meal.`,
      };
    case "CANCELLED":
      return {
        title: "Order cancelled",
        subtitle: "This order was cancelled and will not be prepared or delivered.",
      };
    default:
      return {
        title: status.replaceAll("_", " ").toLowerCase(),
        subtitle: `Current backend status for ${restaurant}.`,
      };
  }
}
