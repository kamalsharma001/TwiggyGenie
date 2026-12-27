import {
  ArrowRight,
  Check,
  Flame,
  MapPin,
  Search,
  Sparkles,
  Star,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { FoodImage } from "../../components/ui/FoodImage";
import { Reveal } from "../../components/ui/Reveal";
import { CardGridSkeleton } from "../../components/ui/Skeleton";
import { inr } from "../../format";
import { ApiError, isUncertain, request } from "../../services/client";
import { load, save } from "../../services/store";
import type { Profile } from "../../services/types";
import { msg, useLoad } from "../../app/shared";
import { useCitiesState } from "../profile/useCities";
import {
  MOODS,
  fetchPublicMood,
  getMoodMeta,
  queryGenieMood,
  type MoodDish,
  type MoodResponse,
} from "./moodData";

const FOLLOW_UPS = [
  "Show me something less spicy",
  "Only vegetarian options",
  "Under ₹300",
  "Find something from North Indian cuisine",
] as const;

export default function FoodMoodPage({ publicView = false }: { publicView?: boolean }) {
  const { moodId } = useParams();
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const activeMood = getMoodMeta(moodId);
  const urlCity = (params.get("city") ?? "").trim();

  const [followUp, setFollowUp] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [addedId, setAddedId] = useState("");
  const [data, setData] = useState<MoodResponse | null>(null);
  const [conflict, setConflict] = useState<MoodDish | null>(null);

  const { cities, loading: citiesLoading } = useCitiesState();
  const me = useLoad(
    () => (publicView ? Promise.resolve(undefined) : request<Profile>("/api/me")),
    publicView ? "mood:me:pub" : "mood:me:auth",
  );
  const selectedCity = urlCity || (!publicView ? me.data?.city ?? "" : "");
  const cityOptions = [...new Set([...(!publicView && me.data ? [me.data.city] : []), ...cities])];

  const switchMood = (nextId: string) => {
    setAppliedQuery("");
    setFollowUp("");
    setNote("");
    setConflict(null);
    const qs = selectedCity ? `?city=${encodeURIComponent(selectedCity)}` : "";
    navigate(`/mood/${nextId}${qs}`);
  };

  const setCity = (nextCity: string) => {
    const next = new URLSearchParams(params);
    if (nextCity) next.set("city", nextCity); else next.delete("city");
    setParams(next, { replace: true });
  };

  useEffect(() => {
    let on = true;
    const run = async () => {
      if (!selectedCity) {
        setData(null);
        setError("");
        return;
      }
      setBusy(true);
      setError("");
      try {
        const res = publicView
          ? await fetchPublicMood(activeMood.id, selectedCity, 12)
          : await queryGenieMood({ mood: activeMood.id, city: selectedCity, message: appliedQuery, limit: 12 });
        if (on) setData(res);
      } catch (e) {
        if (on) setError(msg(e));
      }
      if (on) setBusy(false);
    };
    void run();
    return () => { on = false; };
  }, [activeMood.id, selectedCity, appliedQuery, publicView]);

  const addDish = async (d: MoodDish, replace_cart = false) => {
    const key = `${d.id}:${replace_cart}`;
    const pending = load<Record<string, string>>("adds") ?? {};
    const request_id = pending[key] ?? crypto.randomUUID();
    save("adds", { ...pending, [key]: request_id });
    const settle = () => { const rest = load<Record<string, string>>("adds") ?? {}; delete rest[key]; save("adds", rest); };
    setConflict(null);
    try {
      await request("/api/cart/items", "POST", { dish_id: d.id, quantity: 1, replace_cart, request_id });
      settle();
      setAddedId(d.id);
      setNote(`Added ${d.name} to cart.`);
      setTimeout(() => setAddedId((cur) => (cur === d.id ? "" : cur)), 2200);
    } catch (x) {
      if (isUncertain(x)) {
        setNote(`We couldn't confirm whether ${d.name} was added. Pressing Add again won't duplicate it.`);
        return;
      }
      settle();
      setNote(msg(x));
      if (x instanceof ApiError && x.code === "RESTAURANT_CONFLICT") setConflict(d);
    }
  };

  const Icon = activeMood.Icon;

  return (
    <div className={`mood-page ${activeMood.accentClass}`}>
      <div className="mood-switcher" role="tablist" aria-label="Choose your food mood">
        {MOODS.map((m) => {
          const MIcon = m.Icon;
          const active = m.id === activeMood.id;
          return (
            <button
              key={m.id}
              type="button"
              role="tab"
              aria-selected={active}
              className={active ? `mood-pill active ${m.accentClass}` : "mood-pill"}
              onClick={() => switchMood(m.id)}
            >
              <MIcon size={16} aria-hidden />
              <span>{m.label}</span>
            </button>
          );
        })}
      </div>

      <section className="hero mood-hero result-swap" key={activeMood.id}>
        <div className="mood-hero-copy">
          <span className="mood-hero-tag"><Icon size={14} aria-hidden /> {activeMood.badge}</span>
          <h1>{activeMood.label}</h1>
          <p>{activeMood.tagline}</p>
          <label className="location mood-city">
            <MapPin size={16} aria-hidden />
            <span>City</span>
            <select aria-label="Select city" value={selectedCity} onChange={(e) => setCity(e.target.value)}>
              <option value="">Select a city</option>
              {cityOptions.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </label>
        </div>
        <FoodImage
          name={activeMood.sampleDish}
          cuisine={activeMood.sampleCuisine}
          className="dash-hero-img"
          alt={activeMood.label}
          eager
        />
      </section>

      {publicView && (
        <div className="notice-bar">
          <span>Viewing public mood picks. Sign in to apply your personal diet, allergen checks, follow-ups, and cart.</span>
          <span className="notice-actions">
            <Link to="/login">Login</Link>
            <Link className="button" to="/signup">Signup</Link>
          </span>
        </div>
      )}

      {!publicView && selectedCity && (
        <section className="panel mood-refine">
          <form
            className="composer mood-composer"
            onSubmit={(e) => {
              e.preventDefault();
              setAppliedQuery(followUp.trim());
            }}
          >
            <Search size={17} aria-hidden />
            <input
              value={followUp}
              maxLength={300}
              placeholder="Refine with Genie: e.g. less spicy, vegetarian only, under ₹300"
              onChange={(e) => setFollowUp(e.target.value)}
            />
            <button type="submit" className="primary" disabled={busy}>
              <Sparkles size={14} aria-hidden /> Apply
            </button>
          </form>
          <div className="chips">
            {FOLLOW_UPS.map((f) => (
              <button
                key={f}
                type="button"
                aria-pressed={appliedQuery === f}
                onClick={() => { setFollowUp(f); setAppliedQuery(f); }}
              >
                {f}
              </button>
            ))}
            {appliedQuery && (
              <button type="button" onClick={() => { setFollowUp(""); setAppliedQuery(""); }}>
                Reset filter
              </button>
            )}
          </div>
        </section>
      )}

      {note && (
        <div className="feedback-bar feedback-in" role="status">
          <span>{note}</span>
          {conflict && (
            <button type="button" onClick={() => void addDish(conflict, true)}>
              Empty cart and add {conflict.name}
            </button>
          )}
        </div>
      )}

      {!selectedCity ? (
        <section className="panel empty city-picker">
          <MapPin size={28} aria-hidden />
          <h2>Select a city for {activeMood.label}</h2>
          <p>We&apos;ll show real dishes matching this mood in your chosen city, with no address or GPS needed.</p>
          {citiesLoading && <p role="status">Loading cities…</p>}
          <div className="city-grid">
            {cityOptions.map((c) => (
              <button key={c} type="button" className="city-btn" onClick={() => setCity(c)}>
                <MapPin size={15} aria-hidden /> {c}
              </button>
            ))}
          </div>
        </section>
      ) : error ? (
        <p className="error" role="alert">{error}</p>
      ) : busy || !data ? (
        <CardGridSkeleton count={6} />
      ) : (
        <div className="result-swap" key={`${activeMood.id}:${selectedCity}:${appliedQuery}`}>
          <p className="mood-summary" role="status">{data.summary}</p>
          {!data.items.length ? (
            <div className="panel empty">
              <Icon size={28} aria-hidden />
              <h2>No {activeMood.label.toLowerCase()} matches in {selectedCity}</h2>
              <p>{data.empty_reason}</p>
              <div className="city-grid">
                {cities.filter((c) => c !== selectedCity).slice(0, 4).map((c) => (
                  <button key={c} type="button" className="city-btn" onClick={() => setCity(c)}>
                    Try {c}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="grid">
              {data.items.map((d, idx) => (
                <Reveal key={d.id} delay={Math.min(idx, 7) * 45} className="reveal-fill">
                  <article className="card food-card mood-dish-card">
                    <FoodImage name={d.name} cuisine={d.restaurant.cuisine} className="card-photo" />
                    <div className="card-body">
                      <div className="card-title-row">
                        <b>{d.name}</b>
                        <span className="price">{inr(d.price_paise)}</span>
                      </div>
                      <small className="mood-rest-line">
                        {d.restaurant.name} · {d.restaurant.cuisine}
                        {d.restaurant.rating && <> · <Star size={11} aria-label="Rating" /> {d.restaurant.rating}</>}
                      </small>
                      <div className="rest-badges">
                        {d.diet && <span className={`tag diet-${d.diet}`}>{d.diet === "veg" ? "Veg" : d.diet === "egg" ? "Egg" : "Non-veg"}</span>}
                        {d.jain_friendly && <span className="tag jain">Jain</span>}
                        {d.spice_level != null && d.spice_level > 0 && (
                          <span className="pill spice-pill"><Flame size={11} aria-hidden /> {d.spice_level}/5</span>
                        )}
                      </div>
                      <small className="mood-reason">{d.mood_reason}</small>
                      <small>Allergens: {d.allergens === null ? "unknown" : d.allergens.join(", ") || "none listed"}</small>
                      <div className="mood-dish-actions">
                        <Link
                          className="mood-menu-link"
                          to={`/restaurants/${d.restaurant.id}?city=${encodeURIComponent(selectedCity)}`}
                        >
                          Open menu <ArrowRight size={13} aria-hidden />
                        </Link>
                        {publicView ? (
                          <Link className="button secondary mood-add-btn" to="/login">Sign in</Link>
                        ) : (
                          <button
                            type="button"
                            className={addedId === d.id ? "add-btn added mood-add-btn" : "add-btn mood-add-btn"}
                            disabled={!d.eligible || !d.restaurant.is_open}
                            onClick={() => void addDish(d)}
                          >
                            {addedId === d.id ? <><Check size={14} aria-hidden /> Added</> : "Add"}
                          </button>
                        )}
                      </div>
                    </div>
                  </article>
                </Reveal>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
