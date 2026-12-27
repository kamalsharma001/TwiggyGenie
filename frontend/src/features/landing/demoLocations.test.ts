import { describe, expect, it } from "vitest";
import {
  DEMO_LOCATIONS,
  answerGeneralFoodQuestion,
  demoCartTotals,
  findDemoLocation,
  parseGuestFilters,
} from "./demoLocations";

describe("demoLocations helpers", () => {
  it("provides all six official cities without assuming a default when unset", () => {
    expect(DEMO_LOCATIONS.map((l) => l.city)).toEqual([
      "Bengaluru",
      "Mumbai",
      "Delhi",
      "Hyderabad",
      "Chennai",
      "Pune",
    ]);
    expect(findDemoLocation("mumbai")?.area).toBe("Andheri West");
    expect(findDemoLocation(null)).toBeNull();
    expect(findDemoLocation("unknown-city")).toBeNull();
  });

  it("answers general city-independent questions honestly without invented data", () => {
    const cuisines = answerGeneralFoodQuestion("Compare popular Indian cuisines.");
    expect(cuisines).toContain("South Indian");
    expect(cuisines).toContain("North Indian");
    const protein = answerGeneralFoodQuestion("Suggest something for a high-protein diet.");
    expect(protein).toContain("does not include verified macro");
    expect(answerGeneralFoodQuestion("Find spicy vegetarian dishes under ₹300.")).toBeNull();
  });

  it("computes demo cart totals matching backend fee/tax formula", () => {
    expect(demoCartTotals([])).toEqual({
      subtotal_paise: 0,
      delivery_fee_paise: 0,
      packaging_fee_paise: 0,
      tax_paise: 0,
      total_paise: 0,
    });
    expect(demoCartTotals([{ price_paise: 10010, quantity: 1 }])).toEqual({
      subtotal_paise: 10010,
      delivery_fee_paise: 3000,
      packaging_fee_paise: 1000,
      tax_paise: 501,
      total_paise: 14511,
    });
  });

  it("extracts filter cues for guest live-catalogue search", () => {
    expect(parseGuestFilters("Recommend spicy vegetarian dishes under ₹300.")).toEqual({
      query: undefined,
      cuisine: undefined,
      vegetarian_only: true,
      max_price_paise: 30000,
      min_spice: 3,
      max_eta_minutes: undefined,
      sort: "rating",
    });
    expect(parseGuestFilters("Find budget-friendly meals.")).toMatchObject({ sort: "price" });
    expect(parseGuestFilters("Find restaurants delivering within 30 minutes.")).toMatchObject({
      max_eta_minutes: 30,
      sort: "eta",
    });
  });
});
