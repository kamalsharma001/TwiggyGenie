export function inr(paise: number): string {
  const rupees = Math.floor(paise / 100);
  const rest = paise % 100;
  const base = rupees.toLocaleString("en-IN");
  return rest === 0 ? `₹${base}` : `₹${base}.${String(rest).padStart(2, "0")}`;
}

export type Phase = "IDLE" | "CART_READY" | "AWAITING_CONFIRMATION" | "AWAITING_SECOND_CONFIRMATION" | "PLACED";

/** Text the buttons send. They are ordinary user messages; the server decides whether they confirm anything. */
export const CONFIRM_TEXT: Partial<Record<Phase, string>> = {
  AWAITING_CONFIRMATION: "Yes, place the order",
  AWAITING_SECOND_CONFIRMATION: "Yes, I approve",
};
/** 1 to 4 rupee signs; empty when the source has no price band. */
export const priceBand = (band: number | null | undefined) => (band ? "₹".repeat(band) : "");
