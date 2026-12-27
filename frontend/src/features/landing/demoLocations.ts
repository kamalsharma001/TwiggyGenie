export interface DemoLocation {
  city: string;
  area: string;
  label: string;
  latitude: number;
  longitude: number;
}

/** Predefined demo delivery locations for the 6 official cities.
 *  Coordinates match config/cities.official.json so backend ETAs stay authoritative. */
export const DEMO_LOCATIONS: DemoLocation[] = [
  { city: "Bengaluru", area: "Indiranagar", label: "Bengaluru · Indiranagar", latitude: 12.97, longitude: 77.59 },
  { city: "Mumbai", area: "Andheri West", label: "Mumbai · Andheri West", latitude: 19.08, longitude: 72.88 },
  { city: "Delhi", area: "Connaught Place", label: "Delhi · Connaught Place", latitude: 28.61, longitude: 77.21 },
  { city: "Hyderabad", area: "Madhapur", label: "Hyderabad · Madhapur", latitude: 17.39, longitude: 78.49 },
  { city: "Chennai", area: "Anna Nagar", label: "Chennai · Anna Nagar", latitude: 13.08, longitude: 80.27 },
  { city: "Pune", area: "Viman Nagar", label: "Pune · Viman Nagar", latitude: 18.52, longitude: 73.86 },
];

export const DEFAULT_DEMO_LOCATION = DEMO_LOCATIONS[0];

const STORAGE_KEY = "tg:demo_city";
const HANDOFF_KEY = "tg:guest_handoff";

export interface DemoCartItem {
  dish_id: string;
  name: string;
  restaurant_id: string;
  restaurant_name: string;
  price_paise: number;
  quantity: number;
}

export interface GuestHandoff {
  city: string | null;
  lastPrompt: string;
  demoCart: DemoCartItem[];
  savedAt: string;
}

export function findDemoLocation(city: string | null | undefined): DemoLocation | null {
  if (!city) return null;
  return DEMO_LOCATIONS.find((l) => l.city.toLowerCase() === city.trim().toLowerCase()) ?? null;
}

/** Returns null when the visitor has not picked a city yet (never assumes Bengaluru). */
export function loadDemoCity(): DemoLocation | null {
  try {
    return findDemoLocation(window.sessionStorage.getItem(STORAGE_KEY));
  } catch {
    return null;
  }
}

export function saveDemoCity(city: string | null): void {
  try {
    if (city) window.sessionStorage.setItem(STORAGE_KEY, city);
    else window.sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // ignore storage errors
  }
}

export function saveGuestHandoff(handoff: Omit<GuestHandoff, "savedAt">): void {
  try {
    window.sessionStorage.setItem(
      HANDOFF_KEY,
      JSON.stringify({ ...handoff, savedAt: new Date().toISOString() }),
    );
  } catch {
    // ignore storage errors
  }
}

export function loadGuestHandoff(): GuestHandoff | null {
  try {
    const raw = window.sessionStorage.getItem(HANDOFF_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<GuestHandoff>;
    if (!parsed || (!parsed.lastPrompt && !(parsed.demoCart && parsed.demoCart.length))) {
      return null;
    }
    return {
      city: typeof parsed.city === "string" ? parsed.city : null,
      lastPrompt: typeof parsed.lastPrompt === "string" ? parsed.lastPrompt : "",
      demoCart: Array.isArray(parsed.demoCart) ? parsed.demoCart : [],
      savedAt: typeof parsed.savedAt === "string" ? parsed.savedAt : "",
    };
  } catch {
    return null;
  }
}

export function clearGuestHandoff(): void {
  try {
    window.sessionStorage.removeItem(HANDOFF_KEY);
  } catch {
    // ignore storage errors
  }
}

/** Development pricing constants mirroring backend/app/core/config.py for guest demo previews. */
export const DEMO_DELIVERY_FEE_PAISE = 3000;
export const DEMO_PACKAGING_FEE_PAISE = 1000;
export const DEMO_TAX_PERCENT = 5;

export function demoCartTotals(items: { price_paise: number; quantity: number }[]) {
  const subtotal_paise = items.reduce((sum, i) => sum + i.price_paise * i.quantity, 0);
  if (subtotal_paise === 0) {
    return { subtotal_paise: 0, delivery_fee_paise: 0, packaging_fee_paise: 0, tax_paise: 0, total_paise: 0 };
  }
  const tax_paise = Math.floor((subtotal_paise * DEMO_TAX_PERCENT + 50) / 100);
  const total_paise = subtotal_paise + DEMO_DELIVERY_FEE_PAISE + DEMO_PACKAGING_FEE_PAISE + tax_paise;
  return {
    subtotal_paise,
    delivery_fee_paise: DEMO_DELIVERY_FEE_PAISE,
    packaging_fee_paise: DEMO_PACKAGING_FEE_PAISE,
    tax_paise,
    total_paise,
  };
}

/** Honest city-independent answers for general food questions asked before picking a city.
 *  Never invents restaurant names, prices, ratings, availability, or nutritional claims. */
export function answerGeneralFoodQuestion(text: string): string | null {
  const lower = text.toLowerCase();
  if (lower.includes("compare") && (lower.includes("cuisine") || lower.includes("indian"))) {
    return (
      "Here is a quick comparison of popular Indian cuisines on Twiggy Genie:\n" +
      "• South Indian: crisp dosas, idlis, and lighter fermented rice-lentil plates.\n" +
      "• North Indian: rich curries, paneer dishes, dals, and warm breads like naan.\n" +
      "• Biryani: aromatic layered rice cooked with spices, vegetables, or meat.\n" +
      "• Street Food: bold, tangy small plates like pav bhaji, chole bhature, and chaat.\n" +
      "• Chinese (Indo-Chinese): stir-fried noodles, fried rice, and savory sauces.\n" +
      "Pick a city above when you want live restaurants and menu prices."
    );
  }
  if (lower.includes("high-protein") || lower.includes("high protein") || lower.includes("protein")) {
    return (
      "The official catalogue does not include verified macro or nutrition counts, so I won't invent protein numbers. " +
      "For generally protein-forward choices, diners often look for grilled chicken bowls, egg dishes, paneer curries, or lentil dals. " +
      "Choose a city to browse live menus, or sign in to filter strictly by your diet and allergens."
    );
  }
  if (lower.includes("choose between two") || (lower.includes("choose between") && lower.includes("dish"))) {
    return (
      "Happy to help you compare. Tell me the two dishes you are weighing (and your priority, such as budget, spice level, or delivery speed). " +
      "Pick a city first if you want me to check live availability, prices, and ETAs."
    );
  }
  return null;
}

/** Parse lightweight filter cues for unauthenticated public catalogue exploration.
 *  Authenticated chat always routes directly to POST /api/genie/chat. */
export function parseGuestFilters(text: string): {
  query?: string;
  cuisine?: string;
  vegetarian_only?: boolean;
  max_price_paise?: number;
  min_spice?: number;
  max_eta_minutes?: number;
  sort: "rating" | "price" | "eta";
} {
  const lower = text.toLowerCase();
  const cuisines = ["south indian", "north indian", "biryani", "chinese", "street food", "healthy", "seafood", "desserts"];
  const cuisine = cuisines.find((c) => lower.includes(c));
  const vegetarian_only = /\b(veg|vegetarian|paneer|dosa|idli|jain)\b/.test(lower) && !/\bnon[- ]?veg\b/.test(lower);
  const min_spice = /\b(spicy|hot|teekha|tikha)\b/.test(lower) ? 3 : undefined;
  const priceMatch = lower.match(/(?:under|below|less than|<=|max)\s*₹?\s*(\d{2,4})/);
  const max_price_paise = priceMatch ? Number(priceMatch[1]) * 100 : undefined;
  const etaMatch = lower.match(/(?:within|in|under)\s*(\d{1,3})\s*(?:min|mins|minutes)/);
  const max_eta_minutes = etaMatch ? Number(etaMatch[1]) : undefined;
  const sort: "rating" | "price" | "eta" = max_eta_minutes
    ? "eta"
    : /\b(cheap|cheaper|low price|budget|budget-friendly|affordable)\b/.test(lower)
      ? "price"
      : "rating";

  let query: string | undefined;
  for (const dishWord of ["biryani", "dosa", "paneer", "noodles", "pav bhaji", "prawn", "gulab jamun", "brownie", "chole", "chicken"]) {
    if (lower.includes(dishWord)) {
      query = dishWord;
      break;
    }
  }
  return { query, cuisine, vegetarian_only: vegetarian_only || undefined, max_price_paise, min_spice, max_eta_minutes, sort };
}
