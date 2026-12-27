import type { Profile } from "../../services/types";
import { useCities } from "./useCities";
export function Fields({ p }: { p?: Profile }) {
  const cities = useCities();
  return (<>
    <label>Name<input name="name" defaultValue={p?.name} required /></label>
    <label>City<select key={cities.length} name="city" defaultValue={p?.city ?? ""} required><option value="" disabled>Select a city</option>{[...new Set([...(p ? [p.city] : []), ...cities])].map((c) => <option key={c} value={c}>{c}</option>)}</select></label>
    <label>Diet<select name="diet" defaultValue={p?.diet ?? "veg"}><option value="veg">Vegetarian</option><option value="jain">Jain</option><option value="eggetarian">Eggetarian</option><option value="nonveg">Non-vegetarian</option></select></label>
    <label>Allergens, comma separated<input name="allergens" defaultValue={p?.allergens.join(", ")} /></label>
    <label>Delivery address <small>(optional, needed at checkout)</small><input name="address_line" defaultValue={p?.address_line ?? ""} /></label>
    <label>Budget (₹)<input name="budget" type="number" min={1} defaultValue={p?.budget ?? 500} required /></label>
  </>);
}
