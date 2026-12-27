import { describe, expect, it } from "vitest";
import { safeErrorCode, summarizeTrace, toolLabel } from "./toolTrace";

describe("toolTrace helpers", () => {
  it("maps known MCP tool names and hides unexpected values", () => {
    expect(toolLabel("search_restaurants")).toBe("Search restaurants");
    expect(toolLabel("preview_order")).toBe("Preview order");
    expect(toolLabel("cancel_order")).toBe("Cancel order");
    expect(toolLabel(null)).toBe("Round limit");
    expect(toolLabel("Bearer secret-token")).toBe("Unknown tool");
  });

  it("only passes safe uppercase error codes", () => {
    expect(safeErrorCode("ALLERGEN_CONFLICT")).toBe("ALLERGEN_CONFLICT");
    expect(safeErrorCode("REJECTED_BY_POLICY")).toBe("REJECTED_BY_POLICY");
    expect(safeErrorCode(null)).toBeNull();
    expect(safeErrorCode("conf_id=abc123")).toBe("ERROR");
    expect(safeErrorCode("<script>alert(1)</script>")).toBe("ERROR");
  });

  it("summarizes count, duration, and failed/blocked entries", () => {
    expect(
      summarizeTrace([
        { tool: "search_restaurants", ok: true, status: "ok", ms: 24, error_code: null },
        { tool: "add_to_cart", ok: false, status: "rejected", ms: null, error_code: "REJECTED_BY_POLICY" },
        { tool: "get_menu", ok: true, status: "ok", ms: 16, error_code: null },
      ]),
    ).toEqual({ count: 3, totalMs: 40, hasMs: true, issues: 1 });
  });
});
