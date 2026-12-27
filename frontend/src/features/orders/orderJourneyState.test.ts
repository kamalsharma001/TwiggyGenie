import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  ORDER_FLOW,
  hasSeenStatus,
  journeyCopy,
  journeyStepIndex,
  markStatusSeen,
} from "./orderJourneyState";

function createMemoryStorage(): Storage {
  const store = new Map<string, string>();
  return {
    get length() {
      return store.size;
    },
    clear: () => store.clear(),
    getItem: (key) => store.get(key) ?? null,
    key: (index) => Array.from(store.keys())[index] ?? null,
    removeItem: (key) => {
      store.delete(key);
    },
    setItem: (key, value) => {
      store.set(key, value);
    },
  };
}

describe("orderJourneyState", () => {
  beforeEach(() => {
    vi.stubGlobal("sessionStorage", createMemoryStorage());
  });

  it("maps only real backend statuses to lifecycle step indices", () => {
    expect(ORDER_FLOW).toEqual(["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]);
    expect(journeyStepIndex("PLACED")).toBe(0);
    expect(journeyStepIndex("PREPARING")).toBe(2);
    expect(journeyStepIndex("OUT_FOR_DELIVERY")).toBe(3);
    expect(journeyStepIndex("DELIVERED")).toBe(4);
    expect(journeyStepIndex("CANCELLED")).toBe(-1);
  });

  it("remembers seen statuses per order so celebrations do not replay on refresh", () => {
    expect(hasSeenStatus("ord-1", "PLACED")).toBe(false);
    markStatusSeen("ord-1", "PLACED");
    expect(hasSeenStatus("ord-1", "PLACED")).toBe(true);
    expect(hasSeenStatus("ord-1", "PREPARING")).toBe(false);
    expect(hasSeenStatus("ord-2", "PLACED")).toBe(false);
  });

  it("returns distinct honest copy for each lifecycle status", () => {
    expect(journeyCopy("PLACED", "Test Kitchen").title).toBe("Order placed");
    expect(journeyCopy("ACCEPTED", "Test Kitchen").title).toBe("Accepted by restaurant");
    expect(journeyCopy("PREPARING", "Test Kitchen").title).toBe("Preparing your meal");
    expect(journeyCopy("OUT_FOR_DELIVERY", "Test Kitchen").title).toBe("Out for delivery");
    expect(journeyCopy("DELIVERED", "Test Kitchen").title).toBe("Delivered");
    expect(journeyCopy("CANCELLED", "Test Kitchen").title).toBe("Order cancelled");
  });
});
