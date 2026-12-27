import { describe, expect, it } from "vitest";
import { MOODS, getMoodMeta } from "./moodData";

describe("moodData", () => {
  it("defines all four extensible moods with distinct metadata", () => {
    expect(MOODS.map((m) => m.id)).toEqual(["comfort", "spicy", "sweet", "light"]);
    expect(new Set(MOODS.map((m) => m.sampleDish)).size).toBe(4);
  });

  it("returns matching mood metadata and falls back safely to comfort", () => {
    expect(getMoodMeta("spicy").label).toBe("Something Spicy");
    expect(getMoodMeta("sweet").label).toBe("Sweet Cravings");
    expect(getMoodMeta("light").label).toBe("Light & Healthy");
    expect(getMoodMeta("unknown").id).toBe("comfort");
  });
});
