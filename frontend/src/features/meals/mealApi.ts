import { request } from "../../services/client";
import type { Cart, Money } from "../../services/types";

export interface MealItem {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price_paise: number;
  line_total_paise: number;
  diet: string | null;
  jain_friendly: boolean | null;
  allergens: string[] | null;
  prep_minutes: number | null;
  role: string;
  cuisine: string | null;
  serving_info: "unverified";
}

export interface MealProposal {
  restaurant_id: string;
  restaurant_name: string;
  city: string;
  cuisine: string | null;
  rating: string | null;
  price_band: number | null;
  is_open: boolean;
  items: MealItem[];
  pricing: Money;
  roles: string[];
  people: number;
  serving_info: "unverified";
  quantity_note: string;
  requires_high_value_approval: boolean;
}

export interface MealConstraints {
  city: string;
  people: number;
  meal_type: string | null;
  diet: string;
  vegan: boolean;
  allergens: string[];
  exclusions: string[];
  cuisine: string | null;
  budget_paise: number | null;
}

export interface ComposeReply {
  status: "PROPOSED" | "NEEDS_CLARIFICATION" | "NO_MATCH";
  proposal: MealProposal | null;
  alternatives: MealProposal[];
  constraints: MealConstraints;
  missing_fields: string[];
  clarification: string | null;
  reasons: string[];
  explanation: string;
}

export interface ComposePayload {
  message: string;
  current_proposal?: MealProposal | null;
}

export const composeMeal = (body: ComposePayload) =>
  request<ComposeReply>("/api/genie/meals/compose", "POST", body);

export const addMealToCart = (
  request_id: string,
  items: { dish_id: string; quantity: number }[],
  replace_cart = true,
  max_total_paise?: number | null,
) =>
  request<Cart>("/api/genie/meals/add-to-cart", "POST", {
    request_id,
    items,
    replace_cart,
    ...(max_total_paise != null ? { max_total_paise } : {}),
  });
