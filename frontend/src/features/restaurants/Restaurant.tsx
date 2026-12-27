import { ArrowLeft, Check, Search, Star } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { ApiError, isUncertain, request } from "../../services/client";
import { load, save } from "../../services/store";
import type { Dish, Restaurant } from "../../services/types";
import { msg, useLoad } from "../../app/shared";
import { inr, priceBand } from "../../format";
import { FoodImage } from "../../components/ui/FoodImage";
import { Reveal } from "../../components/ui/Reveal";
import { MenuRowsSkeleton } from "../../components/ui/Skeleton";

export default function RestaurantPage({ publicView = false }: { publicView?: boolean }) {
  const { id = "" } = useParams();
  const [params] = useSearchParams();
  const city = params.get("city") ?? "";
  const [note, setNote] = useState("");
  const [find, setFind] = useState("");
  const [diet, setDiet] = useState("");
  const [addedId, setAddedId] = useState("");
  const [tossingId, setTossingId] = useState("");
  const [parallax, setParallax] = useState(0);
  const [conflict, setConflict] = useState<Dish>();
  const path = publicView ? `/api/public/restaurants/${encodeURIComponent(id)}/menu` : `/api/restaurants/${encodeURIComponent(id)}/menu`;
  const q = useLoad(() => request<{ restaurant: Restaurant; dishes: Dish[] }>(path), `${publicView ? "pub" : "auth"}:${id}`);
  const r = q.data?.restaurant;
  const backTo = city ? `/discover?city=${encodeURIComponent(city)}` : r?.city ? `/discover?city=${encodeURIComponent(r.city)}` : "/discover";

  // Subtle hero image scroll parallax (disabled when prefers-reduced-motion is enabled).
  useEffect(() => {
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    let raf = 0;
    const onScroll = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        setParallax(Math.min(18, Math.max(0, window.scrollY * 0.08)));
      });
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("scroll", onScroll);
    };
  }, []);

  // The same ID is reused until the server answers, even after leaving the page, so a retry cannot add twice.
  const add = async (d: Dish, replace_cart = false) => {
    const key = `${d.id}:${replace_cart}`;
    const pending = load<Record<string, string>>("adds") ?? {};
    const request_id = pending[key] ?? crypto.randomUUID();
    save("adds", { ...pending, [key]: request_id });
    const settle = () => { const rest = load<Record<string, string>>("adds") ?? {}; delete rest[key]; save("adds", rest); };
    setConflict(undefined);
    try {
      await request("/api/cart/items", "POST", { dish_id: d.id, quantity: 1, replace_cart, request_id });
      settle();
      setAddedId(d.id);
      setTossingId(d.id);
      setNote(`Added ${d.name} to cart.`);
      setTimeout(() => setTossingId((cur) => (cur === d.id ? "" : cur)), 520);
      setTimeout(() => setAddedId((cur) => (cur === d.id ? "" : cur)), 2400);
    } catch (x) {
      if (isUncertain(x)) { setNote(`We couldn't confirm whether ${d.name} was added. Press Add again; it won't be added twice.`); return; }
      settle(); setNote(msg(x));
      if (x instanceof ApiError && x.code === "RESTAURANT_CONFLICT") setConflict(d);
    }
  };

  const filtered = q.data?.dishes.filter(
    (d) => d.name.toLowerCase().includes(find.toLowerCase()) && (!diet || (diet === "jain" ? d.jain_friendly : d.diet === diet)),
  ) ?? [];

  return (<>
    <p className="back-wrap"><Link className="back-link" to={backTo}><ArrowLeft size={15} aria-hidden /> Back to Discover</Link></p>
    {q.error ? (
      <p className="error" role="alert">{q.error} <button type="button" onClick={q.reload}>Try again</button></p>
    ) : !q.data ? (
      <MenuRowsSkeleton count={6} />
    ) : (
      <>
        {r && (
          <section className="hero rest-hero">
            <div className="rest-hero-parallax" style={{ ["--rest-parallax" as string]: `${parallax.toFixed(1)}px` }}>
              <FoodImage name={r.name} cuisine={r.cuisine} kind="restaurant" className="rest-hero-img" eager />
            </div>
            <div className="rest-hero-copy">
              <div className="rest-badges">
                <span className={`status-tag ${r.is_open ? "open" : "closed"}`}>{r.is_open ? "Open" : "Closed"}</span>
                {r.cuisine && <span className="pill">{r.cuisine}</span>}
                {priceBand(r.price_band) && <span className="pill">{priceBand(r.price_band)}</span>}
              </div>
              <h1>{r.name}</h1>
              <p className="rest-meta">
                <span>{r.city}</span>
                <span><Star size={14} aria-label="Rating" /> {r.rating ?? "–"}</span>
                <span>{q.data.dishes.length} dishes</span>
              </p>
              {publicView && <p><small>Sign in to check personal dietary and allergen eligibility and add dishes to your cart.</small></p>}
              {publicView && <Link className="button" to="/login">Sign in to order</Link>}
            </div>
          </section>
        )}

        {note && (
          <div className="feedback-bar feedback-in" role="status">
            <span>{note}</span>
            {conflict && <button type="button" onClick={() => void add(conflict, true)}>Empty the cart and add {conflict.name}</button>}
          </div>
        )}

        {r && (
          <>
            <div className="search-wrap">
              <Search size={17} aria-hidden />
              <input type="search" aria-label="Search dishes" placeholder="Search dishes in this restaurant" value={find} onChange={(e) => setFind(e.target.value)} />
            </div>
            <div className="chips">
              {[["", "All"], ["veg", "Veg"], ["egg", "Egg"], ["nonveg", "Non-veg"], ["jain", "Jain-friendly"]].map(([v, l]) => (
                <button key={l} aria-pressed={diet === v} onClick={() => setDiet(v)}>{l}</button>
              ))}
            </div>
          </>
        )}

        {!filtered.length ? (
          <div className="panel empty result-swap">
            <p>No dishes match your search or filter.</p>
            <button type="button" onClick={() => { setFind(""); setDiet(""); }}>Clear filters</button>
          </div>
        ) : (
          <div className="menu-list result-swap" key={`${id}:${diet}:${find.toLowerCase()}`}>
            {filtered.map((d, idx) => (
              <Reveal key={d.id} delay={Math.min(idx, 8) * 38} variant="serve">
                <article className="row dish-row">
                  <FoodImage
                    name={d.name}
                    cuisine={r?.cuisine}
                    className={tossingId === d.id ? "menu-thumb thumb-toss" : "menu-thumb"}
                  />
                  <div className="dish-info">
                    <div className="dish-title-line">
                      <b>{d.name}</b>
                      {d.diet && <span className={`tag diet-${d.diet}`}>{d.diet === "veg" ? "Veg" : d.diet === "egg" ? "Egg" : "Non-veg"}</span>}
                      {d.jain_friendly && <span className="tag jain">Jain</span>}
                    </div>
                    <small>
                      {d.prep_minutes != null ? `${d.prep_minutes} min prep · ` : ""}
                      Allergens: {d.allergens === null ? "unknown" : d.allergens.join(", ") || "none listed"}
                    </small>
                    {!publicView && d.block_reason && (
                      <span className="status-tag warn">{d.block_reason.replaceAll("_", " ").toLowerCase()}</span>
                    )}
                  </div>
                  <div className="dish-actions">
                    <span className="price">{inr(d.price_paise)}</span>
                    {publicView ? (
                      <Link className="button secondary" to="/login">Sign in</Link>
                    ) : (
                      <button
                        type="button"
                        className={addedId === d.id ? "add-btn added" : "add-btn"}
                        disabled={!d.eligible || !r?.is_open}
                        onClick={() => void add(d)}
                      >
                        {addedId === d.id ? <><Check size={15} aria-hidden /> Added</> : "Add"}
                      </button>
                    )}
                  </div>
                </article>
              </Reveal>
            ))}
          </div>
        )}
      </>
    )}
  </>);
}
