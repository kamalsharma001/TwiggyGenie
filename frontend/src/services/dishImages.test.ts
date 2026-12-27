import { describe, expect, it } from "vitest";
import { normalizeDishName, resolveDishImage, resolveRestaurantImage } from "./dishImages";

describe("dishImages", () => {
  it("normalizes capitalization, whitespace, and variant suffixes", () => {
    expect(normalizeDishName("  Masala Dosa  ")).toBe("masala dosa");
    expect(normalizeDishName("MASALA DOSA (Large)")).toBe("masala dosa");
    expect(normalizeDishName("Masala   Dosa (Combo)")).toBe("masala dosa");
    expect(normalizeDishName("Masala Dosa (Special)")).toBe("masala dosa");
    expect(normalizeDishName("Masala Dosa (Regular)")).toBe("masala dosa");
  });

  it("maps identical dish names consistently across variants", () => {
    const base = resolveDishImage("Hyderabadi Chicken Biryani", "Biryani");
    expect(base).toBe("/images/dishes/hyderabadi-chicken-biryani.webp");
    expect(resolveDishImage("  hyderabadi   chicken biryani (Large) ", "Biryani")).toBe(base);
    expect(resolveDishImage("HYDERABADI CHICKEN BIRYANI (COMBO)")).toBe(base);
  });

  it("falls back to cuisine category when exact dish name is unlisted", () => {
    expect(resolveDishImage("Chef Surprise", "Seafood")).toBe("/images/dishes/prawn-curry.webp");
    expect(resolveRestaurantImage("Biryani Express 31", "Desserts")).toBe("/images/dishes/gulab-jamun.webp");
  });

  it("returns null when neither dish nor cuisine is recognized", () => {
    expect(resolveDishImage("Mystery Special", "Unknown Cuisine")).toBeNull();
    expect(resolveRestaurantImage("Mystery Place", null)).toBeNull();
  });
});
