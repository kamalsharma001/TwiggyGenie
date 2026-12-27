import { expect, test } from "vitest";
import { CONFIRM_TEXT, inr } from "./format";

test("formats paise as rupees", () => {
  expect(inr(24900)).toBe("₹249");
  expect(inr(150050)).toBe("₹1,500.50");
  expect(inr(0)).toBe("₹0");
});

test("confirmation buttons only exist for the two waiting phases", () => {
  expect(Object.keys(CONFIRM_TEXT).sort()).toEqual(["AWAITING_CONFIRMATION", "AWAITING_SECOND_CONFIRMATION"]);
});
