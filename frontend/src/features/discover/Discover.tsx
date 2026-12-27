import { ArrowRight, MapPin, MessageCircle, Search, ShieldCheck, Star, Wallet } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { BASE } from "../../api";
import { request } from "../../services/client";
import { fetchCachedJson } from "../../services/publicCache";
import type { FoundDish, Profile, Restaurant } from "../../services/types";
import { useLoad } from "../../app/shared";
import { inr, priceBand } from "../../format";
import { useCitiesState } from "../profile/useCities";
import { FoodImage } from "../../components/ui/FoodImage";
import { Reveal } from "../../components/ui/Reveal";
import { CardGridSkeleton } from "../../components/ui/Skeleton";

const dietLabel = (diet: string | null) =>
  diet === "veg" ? "Veg" : diet === "egg" ? "Egg" : diet === "nonveg" ? "Non-veg" : null;

export default function Discover({ publicView = false }: { publicView?: boolean }) {
  const [params, setParams] = useSearchParams();
  const urlCity = (params.get("city") ?? "").trim();
  const urlCuisine = (params.get("cuisine") ?? "").trim();
  const [s, setS] = useState("");
  const [term, setTerm] = useState("");
  const { cities, loading: citiesLoading, error: citiesError, reload: reloadCities } = useCitiesState();

  useEffect(() => {
    const t = setTimeout(() => setTerm(s.trim()), 300);
    return () => clearTimeout(t);
  }, [s]);

  const me = useLoad(
    () => (publicView ? Promise.resolve(undefined) : request<Profile>("/api/me")),
    publicView ? "me:public" : "me:auth",
  );

  const selectedCity = urlCity || (!publicView ? me.data?.city ?? "" : "");
  const cuisine = urlCuisine;

  const setSelection = (nextCity: string, nextCuisine: string) => {
    const next = new URLSearchParams(params);
    if (nextCity) next.set("city", nextCity); else next.delete("city");
    if (nextCuisine) next.set("cuisine", nextCuisine); else next.delete("cuisine");
    setParams(next, { replace: true });
  };

  const rKey = `${publicView ? "pub" : "auth"}:${selectedCity}`;
  const q = useLoad(async () => {
    if (!selectedCity) return { rKey, items: [] as Restaurant[], cityRequired: true };
    const p = new URLSearchParams({ limit: "50", open_only: "false", city: selectedCity });
    const path = publicView ? "/api/public/restaurants" : "/api/restaurants";
    const res = publicView
      ? await fetchCachedJson<{ items: Restaurant[]; city_required?: boolean }>(`${BASE}${path}?${p}`)
      : await request<{ items: Restaurant[]; city_required?: boolean }>(`${path}?${p}`);
    return { rKey, items: res.items, cityRequired: Boolean(res.city_required) };
  }, rKey);

  const dKey = JSON.stringify([publicView ? "pub" : "auth", selectedCity, cuisine, term]);
  const d = useLoad(async () => {
    if (!selectedCity) return { dKey, total: 0, items: [] as FoundDish[] };
    const p = new URLSearchParams({
      limit: "12",
      query: term,
      city: selectedCity,
      ...(cuisine ? { cuisine } : {}),
    });
    const path = publicView ? "/api/public/dishes" : "/api/dishes";
    const res = publicView
      ? await fetchCachedJson<{ total: number; items: FoundDish[] }>(`${BASE}${path}?${p}`)
      : await request<{ total: number; items: FoundDish[] }>(`${path}?${p}`);
    return { dKey, ...res };
  }, dKey);

  const data = q.data?.rKey === rKey ? q.data : undefined;
  const dishes = d.data?.dKey === dKey ? d.data : undefined;
  const cityOptions = [...new Set([...(!publicView && me.data ? [me.data.city] : []), ...cities])];
  const cuisineOptions = ["", ...new Set([...(cuisine ? [cuisine] : []), ...(data?.items.flatMap((r) => r.cuisine ?? []) ?? [])])];
  const list = data?.items.filter((r) => (!cuisine || r.cuisine === cuisine) && r.name.toLowerCase().includes(s.trim().toLowerCase())) ?? [];
  const menuLink = (id: string) => (selectedCity ? `/restaurants/${id}?city=${encodeURIComponent(selectedCity)}` : `/restaurants/${id}`);

  return (<>
    <div className="discover-top">
      <label className="location">
        <MapPin size={17} aria-hidden />
        <span>Browsing restaurants in</span>
        <select
          aria-label="Select city"
          value={selectedCity}
          onChange={(e) => setSelection(e.target.value, "")}
        >
          <option value="">Select a city</option>
          {cityOptions.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
      </label>
      {!publicView && me.data && (
        <div className="profile-pills" aria-label="Your ordering defaults">
          <span className="pill"><ShieldCheck size={14} aria-hidden /> {me.data.diet}</span>
          {me.data.budget != null && <span className="pill"><Wallet size={14} aria-hidden /> {inr(me.data.budget * 100)} budget</span>}
          {me.data.allergens.length > 0 && <span className="pill muted">No {me.data.allergens.join(", ")}</span>}
        </div>
      )}
    </div>

    {citiesError && (
      <p className="error" role="alert">
        Couldn&apos;t load cities. <button type="button" onClick={reloadCities}>Try again</button>
      </p>
    )}

    {publicView && (
      <div className="notice-bar">
        <span>Viewing the public catalogue. Sign in to apply your diet and allergen filters or place an order.</span>
        <span className="notice-actions">
          <Link to="/login">Login</Link>
          <Link className="button" to="/signup">Signup</Link>
        </span>
      </div>
    )}

    {!publicView && me.data && !me.data.address_line && (
      <p className="hint-line"><small>No delivery address saved yet. You can browse freely and <Link to="/preferences">add an address in Preferences</Link> when you&apos;re ready to check out.</small></p>
    )}
    {!publicView && selectedCity && me.data && selectedCity !== me.data.city && (
      <p className="hint-line"><small>Delivery still uses your saved address in {me.data.city}. <Link to="/preferences">Change it in Preferences</Link></small></p>
    )}

    <section className="hero dash-hero">
      <div className="dash-hero-copy">
        <h1>{publicView ? "Discover restaurants by city" : me.data?.name ? `Order smarter, ${me.data.name.split(" ")[0]}` : "Order smarter with Genie"}</h1>
        <p>{publicView ? "Choose a city to browse restaurants and menus. No delivery address or GPS needed to explore." : "Browse dishes filtered to your preferences, or tell Genie what you are craving."}</p>
        <div className="land-actions">
          <Link className="button" to={publicView ? "/signup" : "/chat"}>
            {publicView ? "Start Ordering" : <><MessageCircle size={16} aria-hidden /> Try AI Ordering</>}
          </Link>
          {!publicView && <Link className="button secondary" to="/orders">My Orders</Link>}
        </div>
      </div>
      <FoodImage
        name={cuisine === "Biryani" ? "Hyderabadi Chicken Biryani" : "Masala Dosa"}
        cuisine={cuisine || "South Indian"}
        className="dash-hero-img"
        alt="Featured dish photography"
        eager
      />
    </section>

    {!selectedCity ? (
      <section className="panel empty city-picker">
        <MapPin size={28} aria-hidden />
        <h2>Select a city to browse restaurants</h2>
        <p>City is used for restaurant discovery and availability. No street address or GPS location is required just to browse.</p>
        {citiesLoading && <p role="status">Loading available cities…</p>}
        {citiesError && <p className="error" role="alert">{citiesError} <button type="button" onClick={reloadCities}>Try again</button></p>}
        {cityOptions.length > 0 && (
          <div className="city-grid">
            {cityOptions.map((c) => (
              <button
                key={c}
                type="button"
                className="city-btn"
                onClick={() => setSelection(c, cuisine)}
              >
                <MapPin size={15} aria-hidden />
                {c}
              </button>
            ))}
          </div>
        )}
        {cuisine && <p><small>Cuisine filter selected: <b>{cuisine}</b>. Pick a city to view matching restaurants.</small></p>}
      </section>
    ) : (<>
      <div className="search-wrap">
        <Search size={17} aria-hidden />
        <input
          type="search"
          aria-label="Search restaurants and dishes"
          placeholder="Search restaurants or dishes"
          value={s}
          maxLength={100}
          onChange={(e) => setS(e.target.value)}
        />
      </div>
      <div className="chips" role="tablist" aria-label="Filter by cuisine">
        {cuisineOptions.map((c) => (
          <button key={c || "all"} aria-pressed={c === cuisine} onClick={() => setSelection(selectedCity, c)}>
            {c || "All"}
          </button>
        ))}
      </div>

      <div className="section-head">
        <h2>{term ? "Matching dishes" : "Dishes from top-rated restaurants"}</h2>
        {dishes && dishes.total > dishes.items.length && (
          <small key={`${dKey}:${dishes.total}`} className="count-pop">Showing {dishes.items.length} of {dishes.total}</small>
        )}
      </div>
      {d.error ? (
        <p className="error" role="alert">{d.error} <button type="button" onClick={d.reload}>Try again</button></p>
      ) : !dishes ? (
        <CardGridSkeleton count={4} />
      ) : !dishes.items.length ? (
        <div className="panel empty result-swap">
          <p>No dishes match your current filters in {selectedCity}.</p>
          {(term || cuisine) && <button type="button" onClick={() => { setS(""); setTerm(""); setSelection(selectedCity, ""); }}>Clear filters</button>}
        </div>
      ) : (
        <div className="grid result-swap" key={`d:${dKey}`}>
          {dishes.items.map((x, idx) => {
            const dl = dietLabel(x.diet);
            return (
              <Reveal key={`${dKey}:${x.id}`} delay={Math.min(idx, 7) * 45} className="reveal-fill">
                <Link className="card food-card" to={menuLink(x.restaurant.id)}>
                  <FoodImage name={x.name} cuisine={x.restaurant.cuisine} className="card-photo" />
                  <div className="card-body">
                    <b>{x.name}</b>
                    <div className="card-meta">
                      <span className="price">{inr(x.price_paise)}</span>
                      {dl && <span className={`tag diet-${x.diet}`}>{dl}</span>}
                    </div>
                    <small className="card-secondary">{x.restaurant.name}{x.prep_minutes != null && ` · ${x.prep_minutes} min prep`}</small>
                    {!x.restaurant.is_open ? (
                      <span className="status-tag closed">Closed</span>
                    ) : !publicView && x.block_reason ? (
                      <span className="status-tag warn">{x.block_reason.replaceAll("_", " ").toLowerCase()}</span>
                    ) : null}
                  </div>
                </Link>
              </Reveal>
            );
          })}
        </div>
      )}

      <div className="section-head">
        <h2>Restaurants in {selectedCity}</h2>
        {data && <small key={`${rKey}:${cuisine}:${list.length}`} className="count-pop">{list.length} {list.length === 1 ? "restaurant" : "restaurants"}</small>}
      </div>
      {q.error ? (
        <p className="error" role="alert">{q.error} <button type="button" onClick={q.reload}>Try again</button></p>
      ) : !data ? (
        <CardGridSkeleton count={4} />
      ) : !list.length ? (
        <div className="panel empty result-swap">
          <p>No restaurants match your current filters in {selectedCity}. Try another search, cuisine or city.</p>
          {(s.trim() || cuisine) && <button type="button" onClick={() => { setS(""); setTerm(""); setSelection(selectedCity, ""); }}>Clear filters</button>}
        </div>
      ) : (
        <div className="grid result-swap" key={`r:${rKey}:${cuisine}:${s.trim().toLowerCase()}`}>
          {list.map((r, idx) => (
            <Reveal key={`${rKey}:${r.id}`} delay={Math.min(idx, 7) * 45} className="reveal-fill">
              <Link className="card food-card" to={menuLink(r.id)}>
                <FoodImage name={r.name} cuisine={r.cuisine} kind="restaurant" className="card-photo" />
                <div className="card-body">
                  <div className="card-title-row">
                    <b>{r.name}</b>
                    <span className="rating-pill"><Star size={12} aria-label="Rating" /> {r.rating ?? "–"}</span>
                  </div>
                  <small className="card-secondary">{r.cuisine ?? "Restaurant"}{priceBand(r.price_band) ? ` · ${priceBand(r.price_band)}` : ""}</small>
                  <div className="card-foot">
                    {!r.is_open ? (
                      <span className="status-tag closed">Closed</span>
                    ) : (
                      <small className="card-secondary">{r.from_price_paise != null ? `From ${inr(r.from_price_paise)}` : "Open"}{r.eta_minutes != null ? ` · ${r.eta_minutes} min` : ""}</small>
                    )}
                    <ArrowRight size={14} className="card-arrow" aria-hidden />
                  </div>
                </div>
              </Link>
            </Reveal>
          ))}
        </div>
      )}
    </>)}
  </>);
}
