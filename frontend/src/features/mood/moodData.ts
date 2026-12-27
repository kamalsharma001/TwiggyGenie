import { CakeSlice, Flame, Leaf, Soup } from "lucide-react";
import { request } from "../../services/client";

export type MoodId = "comfort" | "spicy" | "sweet" | "light";

export interface MoodMeta {
  id: MoodId;
  label: string;
  tagline: string;
  sampleDish: string;
  sampleCuisine: string;
  badge: string;
  accentClass: string;
  Icon: typeof Soup;
}

export const MOODS: readonly MoodMeta[] = [
  {
    id: "comfort",
    label: "Comfort Food",
    tagline: "Warm, homely and satisfying meals.",
    sampleDish: "Paneer Butter Masala",
    sampleCuisine: "North Indian",
    badge: "Warm & Homely",
    accentClass: "mood-comfort",
    Icon: Soup,
  },
  {
    id: "spicy",
    label: "Something Spicy",
    tagline: "Bold flavours and fiery spice levels.",
    sampleDish: "Hyderabadi Chicken Biryani",
    sampleCuisine: "Biryani",
    badge: "Bold & Fiery",
    accentClass: "mood-spicy",
    Icon: Flame,
  },
  {
    id: "sweet",
    label: "Sweet Cravings",
    tagline: "Desserts and classic sweet treats.",
    sampleDish: "Gulab Jamun",
    sampleCuisine: "Desserts",
    badge: "Sweet Treats",
    accentClass: "mood-sweet",
    Icon: CakeSlice,
  },
  {
    id: "light",
    label: "Light & Healthy",
    tagline: "Lighter picks by cuisine and dish style.",
    sampleDish: "Grilled Chicken Bowl",
    sampleCuisine: "Healthy",
    badge: "Lighter Style",
    accentClass: "mood-light",
    Icon: Leaf,
  },
] as const;

export interface MoodDish {
  id: string;
  restaurant_id: string;
  name: string;
  price_paise: number;
  diet: string | null;
  jain_friendly: boolean | null;
  allergens: string[] | null;
  spice_level: number | null;
  prep_minutes: number | null;
  available: boolean;
  eligible: boolean;
  block_reason: string | null;
  mood_reason: string;
  restaurant: {
    id: string;
    name: string;
    cuisine: string | null;
    city: string;
    rating: string | null;
    is_open: boolean;
  };
}

export interface MoodResponse {
  mood: { id: string; label: string; tagline: string };
  city: string;
  city_required: boolean;
  applied_filters: {
    cuisine: string | null;
    diet: string | null;
    allergens: string[];
    max_price_paise: number | null;
    max_spice: number | null;
    min_spice: number | null;
  };
  total: number;
  items: MoodDish[];
  summary: string;
  empty_reason: string | null;
}

export const getMoodMeta = (id?: string): MoodMeta =>
  MOODS.find((m) => m.id === id) ?? MOODS[0];

export const fetchPublicMood = (moodId: string, city: string, limit = 12) => {
  const q = new URLSearchParams({ limit: String(limit), ...(city ? { city } : {}) });
  return request<MoodResponse>(`/api/public/moods/${encodeURIComponent(moodId)}/dishes?${q}`);
};

export const queryGenieMood = (body: {
  mood: string;
  city?: string;
  message?: string;
  limit?: number;
}) => request<MoodResponse>("/api/genie/mood", "POST", body);
