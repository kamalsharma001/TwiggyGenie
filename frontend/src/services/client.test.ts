import { expect, it } from "vitest";
import { ApiError, isUncertain } from "./client";

it("treats lost, server-side and still-running requests as unconfirmed", () => {
  expect(isUncertain(new TypeError("Failed to fetch"))).toBe(true);
  expect(isUncertain(new ApiError("x", 503))).toBe(true);
  expect(isUncertain(new ApiError("x", 409, "REQUEST_IN_PROGRESS"))).toBe(true);
});
it("treats a definite refusal as final", () => {
  expect(isUncertain(new ApiError("x", 409, "BUDGET_EXCEEDED"))).toBe(false);
  expect(isUncertain(new ApiError("x", 422))).toBe(false);
});
