/**
 * Central reusable dish & restaurant image registry.
 *
 * All images are local, optimized 640x427 WebP assets under /images/dishes/.
 * No official restaurant/dish IDs or dataset files are modified.
 *
 * Identical dish names (ignoring capitalization, extra whitespace, and size/combo
 * suffixes such as "(Regular)", "(Large)", "(Combo)", "(Special)") always resolve
 * to the exact same image URL.
 */

const VARIANT_SUFFIX = /\s*\((regular|large|combo|special)\)\s*$/i;

export function normalizeDishName(name: string): string {
  return name
    .trim()
    .replace(/\s+/g, " ")
    .replace(VARIANT_SUFFIX, "")
    .trim()
    .toLowerCase();
}

export function normalizeCuisine(cuisine?: string | null): string {
  return (cuisine ?? "").trim().replace(/\s+/g, " ").toLowerCase();
}

const IMG = (slug: string) => `/images/dishes/${slug}.webp`;

/** Exact normalized dish name -> dedicated local food photograph. */
export const DISH_IMAGE_MAP: Readonly<Record<string, string>> = {
  "hyderabadi chicken biryani": IMG("hyderabadi-chicken-biryani"),
  "veg biryani": IMG("veg-biryani"),
  "vegetable biryani": IMG("veg-biryani"),
  "paneer tikka": IMG("paneer-tikka"),
  "veg thali": IMG("veg-thali"),
  "vegetarian thali": IMG("veg-thali"),
  "masala dosa": IMG("masala-dosa"),
  "mysore masala dosa": IMG("masala-dosa"),
  "paneer butter masala": IMG("paneer-butter-masala"),
  "veg hakka noodles": IMG("veg-hakka-noodles"),
  "pav bhaji": IMG("pav-bhaji"),
  "grilled chicken bowl": IMG("grilled-chicken-bowl"),
  "prawn curry": IMG("prawn-curry"),
  "gulab jamun": IMG("gulab-jamun"),
  "chole bhature": IMG("chole-bhature"),
  "chocolate brownie": IMG("chocolate-brownie"),
};

/** Cuisine category -> cohesive fallback photograph for that cuisine. */
export const CATEGORY_IMAGE_MAP: Readonly<Record<string, string>> = {
  biryani: IMG("hyderabadi-chicken-biryani"),
  chinese: IMG("veg-hakka-noodles"),
  desserts: IMG("gulab-jamun"),
  healthy: IMG("grilled-chicken-bowl"),
  "north indian": IMG("paneer-butter-masala"),
  seafood: IMG("prawn-curry"),
  "south indian": IMG("masala-dosa"),
  "street food": IMG("pav-bhaji"),
};

/**
 * Narrow keyword fallbacks when an exact dish image is not present.
 * Ordered from most specific to broader dish-family match.
 */
const KEYWORD_FALLBACKS: readonly (readonly [RegExp, string])[] = [
  [/\b(brownie|chocolate|cake)\b/, IMG("chocolate-brownie")],
  [/\b(gulab|rasmalai|custard|chikki|sweet|dessert)\b/, IMG("gulab-jamun")],
  [/\b(chole|bhature)\b/, IMG("chole-bhature")],
  [/\b(biryani|pulao)\b/, IMG("hyderabadi-chicken-biryani")],
  [/\b(dosa|idli|vada|upma)\b/, IMG("masala-dosa")],
  [/\b(noodle|hakka|manchurian|fried rice|schezwan|kung pao)\b/, IMG("veg-hakka-noodles")],
  [/\b(pav bhaji|vada pav|dabeli|pani puri|bhel|kathi roll)\b/, IMG("pav-bhaji")],
  [/\b(prawn|crab|fish|coastal)\b/, IMG("prawn-curry")],
  [/\b(salad|quinoa|sprouts|khichdi|bowl)\b/, IMG("grilled-chicken-bowl")],
  [/\b(paneer|dal|butter chicken|rogan josh|paratha|jeera rice|naan|korma|curry)\b/, IMG("paneer-butter-masala")],
];

export function resolveDishImage(name: string, cuisine?: string | null): string | null {
  const normalized = normalizeDishName(name);
  if (normalized) {
    const exact = DISH_IMAGE_MAP[normalized];
    if (exact) return exact;
    for (const [pattern, url] of KEYWORD_FALLBACKS) {
      if (pattern.test(normalized)) return url;
    }
  }
  const cat = normalizeCuisine(cuisine);
  return CATEGORY_IMAGE_MAP[cat] ?? null;
}

export function resolveRestaurantImage(_name: string, cuisine?: string | null): string | null {
  const cat = normalizeCuisine(cuisine);
  return CATEGORY_IMAGE_MAP[cat] ?? null;
}
