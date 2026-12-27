import {
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  Clock,
  Flame,
  Loader2,
  MapPin,
  Minus,
  Plus,
  RefreshCw,
  Send,
  ShieldAlert,
  ShieldCheck,
  ShoppingBag,
  Sparkles,
  Star,
  Trash2,
  WifiOff,
  Wrench,
  XCircle,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { BASE, chat, type Cards, type ToolTraceEntry } from "../../api";
import { FoodImage } from "../../components/ui/FoodImage";
import { inr } from "../../format";
import type { BackendStatus } from "../../hooks/useBackendWakeup";
import { fetchCachedJson } from "../../services/publicCache";
import { safeErrorCode, summarizeTrace, toolLabel } from "../chat/toolTrace";
import {
  DEMO_LOCATIONS,
  answerGeneralFoodQuestion,
  demoCartTotals,
  parseGuestFilters,
  saveGuestHandoff,
  type DemoCartItem,
  type DemoLocation,
} from "./demoLocations";

const SUGGESTED_PROMPTS = [
  "Recommend spicy vegetarian dishes under ₹300.",
  "Compare popular Indian cuisines.",
  "Find budget-friendly meals.",
  "Suggest something for a high-protein diet.",
  "Help me choose between two dishes.",
  "Find restaurants delivering within 30 minutes.",
] as const;

interface PublicRestaurant {
  id: string;
  name: string;
  city: string;
  cuisine: string | null;
  rating: string | null;
  is_open: boolean;
  from_price_paise: number;
  eta_minutes: number | null;
}

interface PublicDish {
  id: string;
  restaurant_id: string;
  name: string;
  price_paise: number;
  diet: string | null;
  spice_level: number | null;
  eta_minutes: number | null;
  restaurant: { id: string; name: string; cuisine: string | null; is_open: boolean };
}

interface ChatLine {
  who: "user" | "genie";
  text: string;
  askCity?: boolean;
  toolTrace?: ToolTraceEntry[];
  cards?: Cards;
}

const DEMO_CART_KEY = "tg:demo_cart";

function loadDemoCart(): DemoCartItem[] {
  try {
    const raw = window.sessionStorage.getItem(DEMO_CART_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? (parsed as DemoCartItem[]) : [];
  } catch {
    return [];
  }
}

function saveDemoCart(items: DemoCartItem[]) {
  try {
    window.sessionStorage.setItem(DEMO_CART_KEY, JSON.stringify(items));
  } catch {
    // ignore storage errors
  }
}

function CompactTrace({ trace }: { trace: ToolTraceEntry[] }) {
  const [open, setOpen] = useState(false);
  if (!trace.length) return null;
  const summary = summarizeTrace(trace);
  return (
    <div className="tool-trace">
      <button type="button" className="tool-trace-toggle" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <Wrench size={13} aria-hidden />
        <span>
          Tool trace · {summary.count} {summary.count === 1 ? "step" : "steps"}
          {summary.hasMs ? ` · ${summary.totalMs} ms` : ""}
        </span>
        {summary.issues > 0 && <span className="tool-trace-issues">{summary.issues} blocked</span>}
        <ChevronDown size={14} className={open ? "tool-trace-chev open" : "tool-trace-chev"} aria-hidden />
      </button>
      {open && (
        <ul className="tool-trace-list" aria-label="Sanitised MCP tool trace">
          {trace.map((entry, idx) => {
            const code = safeErrorCode(entry.error_code);
            const Icon = entry.ok
              ? CheckCircle2
              : entry.status === "rejected" || entry.status === "stopped"
                ? ShieldAlert
                : XCircle;
            const label = entry.ok
              ? "OK"
              : entry.status === "rejected"
                ? "Blocked"
                : entry.status === "stopped"
                  ? "Stopped"
                  : "Failed";
            return (
              <li key={idx} className={`tool-trace-row is-${entry.status}`}>
                <Icon size={14} aria-hidden className="tool-trace-icon" />
                <span className="tool-trace-name">
                  <b>{toolLabel(entry.tool)}</b>
                  {entry.tool && <code>{entry.tool}</code>}
                </span>
                <span className="tool-trace-meta">
                  <span className={`tool-trace-badge is-${entry.status}`}>{label}</span>
                  {code && <code className="tool-trace-code">{code}</code>}
                  {typeof entry.ms === "number" && entry.ms >= 0 && (
                    <span className="tool-trace-ms">{entry.ms} ms</span>
                  )}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

interface LandingGenieProps {
  location: DemoLocation | null;
  onSelectCity: (city: string) => void;
  isAuthenticated: boolean;
  backendStatus?: BackendStatus;
  onRetryBackend?: () => void;
}

function SkeletonCards({ count = 4 }: { count?: number }) {
  return (
    <div className="gf-recs-grid" aria-hidden="true">
      {Array.from({ length: count }, (_, k) => (
        <div key={k} className="card gf-skeleton-card">
          <div className="gf-skeleton-media" />
          <div className="card-body gf-skeleton-body">
            <div className="gf-skeleton-line gf-skel-w70" />
            <div className="gf-skeleton-line gf-skel-w45" />
            <div className="gf-skeleton-line gf-skel-w30" />
          </div>
        </div>
      ))}
    </div>
  );
}

export function LandingGenie({
  location,
  onSelectCity,
  isAuthenticated,
  backendStatus = "ready",
  onRetryBackend,
}: LandingGenieProps) {
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [activity, setActivity] = useState("");
  const [convId, setConvId] = useState<string | undefined>();
  const [lastPrompt, setLastPrompt] = useState("");
  const [error, setError] = useState("");
  const [lines, setLines] = useState<ChatLine[]>([
    {
      who: "genie",
      text: isAuthenticated
        ? "Ask me to find food, compare options, edit your cart, or prepare an order preview. Nothing is placed until you confirm."
        : "Ask a general food question anytime, or pick a city to explore live menus, real prices, and delivery estimates.",
    },
  ]);

  const [restaurants, setRestaurants] = useState<PublicRestaurant[]>([]);
  const [dishes, setDishes] = useState<PublicDish[]>([]);
  const [restsLoading, setRestsLoading] = useState(false);
  const [dishesLoading, setDishesLoading] = useState(false);
  const [recsHeading, setRecsHeading] = useState("");
  const [demoCart, setDemoCart] = useState<DemoCartItem[]>(loadDemoCart);
  const [demoNotice, setDemoNotice] = useState("");
  const [showPreview, setShowPreview] = useState(false);

  const logRef = useRef<HTMLDivElement>(null);
  const skipNextAutoFetchRef = useRef(false);

  useEffect(() => {
    saveDemoCart(demoCart);
  }, [demoCart]);

  useEffect(() => {
    logRef.current?.scrollTo({ top: logRef.current.scrollHeight, behavior: "smooth" });
  }, [lines, busy]);

  // Fetch restaurants and dishes independently with caching so each section renders as soon as its data arrives.
  useEffect(() => {
    if (!location) {
      setRestaurants([]);
      setDishes([]);
      setRestsLoading(false);
      setDishesLoading(false);
      setRecsHeading("");
      return;
    }
    if (skipNextAutoFetchRef.current) {
      skipNextAutoFetchRef.current = false;
      return;
    }
    let active = true;
    let failedCount = 0;
    setRestsLoading(true);
    setDishesLoading(true);
    setRecsHeading(`Open now in ${location.city}`);
    setError("");
    const params = new URLSearchParams({
      city: location.city,
      open_only: "true",
      sort: "rating",
      limit: "4",
      lat: String(location.latitude),
      lng: String(location.longitude),
    });
    const dishParams = new URLSearchParams({
      city: location.city,
      limit: "4",
      lat: String(location.latitude),
      lng: String(location.longitude),
    });

    fetchCachedJson<{ items: PublicRestaurant[] }>(`${BASE}/api/public/restaurants?${params.toString()}`)
      .then((restRes) => {
        if (!active) return;
        setRestaurants(restRes.items);
      })
      .catch(() => {
        if (!active) return;
        failedCount += 1;
        setRestaurants([]);
        if (failedCount >= 2) {
          setError("Could not reach the live catalogue right now. Please try again shortly.");
        }
      })
      .finally(() => {
        if (active) setRestsLoading(false);
      });

    fetchCachedJson<{ items: PublicDish[] }>(`${BASE}/api/public/dishes?${dishParams.toString()}`)
      .then((dishRes) => {
        if (!active) return;
        setDishes(dishRes.items);
      })
      .catch(() => {
        if (!active) return;
        failedCount += 1;
        setDishes([]);
        if (failedCount >= 2) {
          setError("Could not reach the live catalogue right now. Please try again shortly.");
        }
      })
      .finally(() => {
        if (active) setDishesLoading(false);
      });

    return () => {
      active = false;
    };
  }, [location]);

  function persistHandoff() {
    saveGuestHandoff({
      city: location?.city ?? null,
      lastPrompt,
      demoCart,
    });
  }

  function addToDemoCart(dish: {
    id: string;
    name: string;
    price_paise: number;
    restaurant_id: string;
    restaurant_name: string;
  }) {
    setDemoNotice("");
    setDemoCart((prev) => {
      if (prev.length > 0 && prev[0].restaurant_id !== dish.restaurant_id) {
        setDemoNotice(
          `Your demo cart already holds items from ${prev[0].restaurant_name}. Clear it first to switch restaurants.`,
        );
        return prev;
      }
      const existing = prev.find((i) => i.dish_id === dish.id);
      if (existing) {
        return prev.map((i) => (i.dish_id === dish.id ? { ...i, quantity: Math.min(20, i.quantity + 1) } : i));
      }
      return [
        ...prev,
        {
          dish_id: dish.id,
          name: dish.name,
          restaurant_id: dish.restaurant_id,
          restaurant_name: dish.restaurant_name,
          price_paise: dish.price_paise,
          quantity: 1,
        },
      ];
    });
    setShowPreview(false);
  }

  function updateDemoQty(dishId: string, delta: number) {
    setDemoNotice("");
    setDemoCart((prev) =>
      prev
        .map((i) => (i.dish_id === dishId ? { ...i, quantity: i.quantity + delta } : i))
        .filter((i) => i.quantity > 0),
    );
    setShowPreview(false);
  }

  async function sendMessage(raw: string, overrideLocation?: DemoLocation) {
    const prompt = raw.trim();
    if (!prompt || busy) return;
    const activeLoc = overrideLocation ?? location;
    setInput("");
    setError("");
    setLastPrompt(prompt);
    setBusy(true);
    setLines((prev) => [...prev, { who: "user", text: prompt }]);

    if (isAuthenticated) {
      setActivity("Running Genie agent and MCP tools...");
      try {
        const res = await chat(prompt, convId, undefined, undefined, activeLoc?.city);
        setConvId(res.conversation_id);
        setLines((prev) => [
          ...prev,
          { who: "genie", text: res.reply, toolTrace: res.tool_trace, cards: res.cards },
        ]);
        if (res.cards.restaurants?.length) {
          setRestaurants(
            res.cards.restaurants.slice(0, 4).map((r) => ({
              id: r.id,
              name: r.name,
              city: activeLoc?.city ?? "",
              cuisine: r.cuisine,
              rating: r.rating,
              is_open: true,
              from_price_paise: r.from_price_paise,
              eta_minutes: r.eta_minutes,
            })),
          );
          setRecsHeading("Matched by Genie");
        }
        if (res.cards.dishes?.length) {
          setDishes(
            res.cards.dishes
              .filter((d) => d.eligible)
              .slice(0, 4)
              .map((d) => ({
                id: d.id,
                restaurant_id: d.restaurant_id ?? res.cards.restaurant?.id ?? "",
                name: d.name,
                price_paise: d.price_paise,
                diet: d.diet,
                spice_level: d.spice_level,
                eta_minutes: d.eta_minutes ?? null,
                restaurant: {
                  id: d.restaurant_id ?? res.cards.restaurant?.id ?? "",
                  name: d.restaurant_name ?? res.cards.restaurant?.name ?? "Restaurant",
                  cuisine: null,
                  is_open: true,
                },
              })),
          );
        }
      } catch (e) {
        setError(e instanceof Error ? e.message : "Could not reach Genie right now.");
      } finally {
        setBusy(false);
        setActivity("");
      }
      return;
    }

    // Check honest city-independent questions first.
    const generalAnswer = answerGeneralFoodQuestion(prompt);
    if (generalAnswer) {
      setBusy(false);
      setActivity("");
      setLines((prev) => [...prev, { who: "genie", text: generalAnswer, askCity: !activeLoc }]);
      return;
    }

    // Location-dependent query without a chosen city: ask cleanly instead of assuming Bengaluru.
    if (!activeLoc) {
      setBusy(false);
      setActivity("");
      setLines((prev) => [
        ...prev,
        {
          who: "genie",
          text: "Choose a city below so I can check live restaurants, prices, and backend delivery times for you.",
          askCity: true,
        },
      ]);
      return;
    }

    setActivity(`Searching ${activeLoc.city} menus...`);
    try {
      const filters = parseGuestFilters(prompt);
      const rParams = new URLSearchParams({
        city: activeLoc.city,
        open_only: "true",
        sort: filters.sort,
        limit: "4",
        lat: String(activeLoc.latitude),
        lng: String(activeLoc.longitude),
      });
      const dParams = new URLSearchParams({
        city: activeLoc.city,
        limit: "4",
        lat: String(activeLoc.latitude),
        lng: String(activeLoc.longitude),
      });
      if (filters.query) {
        rParams.set("query", filters.query);
        dParams.set("query", filters.query);
      }
      if (filters.cuisine) {
        rParams.set("cuisine", filters.cuisine);
        dParams.set("cuisine", filters.cuisine);
      }
      if (filters.vegetarian_only) {
        rParams.set("vegetarian_only", "true");
        dParams.set("vegetarian_only", "true");
      }
      if (filters.max_price_paise !== undefined) {
        rParams.set("max_price_paise", String(filters.max_price_paise));
        dParams.set("max_price_paise", String(filters.max_price_paise));
      }
      if (filters.min_spice !== undefined) {
        rParams.set("min_spice", String(filters.min_spice));
        dParams.set("min_spice", String(filters.min_spice));
      }
      if (filters.max_eta_minutes !== undefined) {
        rParams.set("max_eta_minutes", String(filters.max_eta_minutes));
        dParams.set("max_eta_minutes", String(filters.max_eta_minutes));
      }

      const [restRes, dishRes] = await Promise.all([
        fetchCachedJson<{ total: number; items: PublicRestaurant[] }>(
          `${BASE}/api/public/restaurants?${rParams.toString()}`,
        ),
        fetchCachedJson<{ total: number; items: PublicDish[] }>(
          `${BASE}/api/public/dishes?${dParams.toString()}`,
        ),
      ]);

      setRestaurants(restRes.items);
      setDishes(dishRes.items);
      setRecsHeading(
        restRes.total > 0 || dishRes.total > 0
          ? `${activeLoc.city} matches (${restRes.total} restaurants · ${dishRes.total} dishes)`
          : `No matches in ${activeLoc.city}`,
      );

      const parts: string[] = [];
      if (filters.vegetarian_only) parts.push("vegetarian");
      if (filters.min_spice) parts.push("spicy");
      if (filters.max_price_paise) parts.push(`under ${inr(filters.max_price_paise)}`);
      if (filters.max_eta_minutes) parts.push(`within ${filters.max_eta_minutes} min`);
      const scope = parts.length ? ` (${parts.join(", ")})` : "";

      setLines((prev) => [
        ...prev,
        {
          who: "genie",
          text:
            restRes.total > 0 || dishRes.total > 0
              ? `Found ${restRes.total} open ${restRes.total === 1 ? "restaurant" : "restaurants"} and ${dishRes.total} available ${dishRes.total === 1 ? "dish" : "dishes"} in ${activeLoc.label}${scope}. Add items to your demo cart below, or sign in for allergen checks and real ordering.`
              : `No open restaurants in ${activeLoc.label} matched those criteria${scope}. Try relaxing your price, spice, or time filter, or switch cities.`,
        },
      ]);
    } catch {
      setError("Could not reach the live catalogue API. Please try again.");
    } finally {
      setBusy(false);
      setActivity("");
    }
  }

  const demoTotals = demoCartTotals(demoCart);
  const showDemoCart = !isAuthenticated && demoCart.length > 0;

  return (
    <section className="studio-section" id="genie">
      <div className="pub-wrap">
        <div className="studio-head">
          <span className="studio-kicker">
            <i className="gf-pulse-dot" aria-hidden />
            {isAuthenticated ? "Live AI Agent" : "Try Genie"}
          </span>
          <h2>One conversation from craving to checkout.</h2>
          <p>
            {location
              ? `Exploring ${location.label} (demo location). Sign in anytime to apply allergen rules and place real orders.`
              : "Ask a general question right away, or choose a city for live restaurants and delivery estimates."}
          </p>
        </div>

        <div className={showDemoCart ? "gf-workbench" : "gf-workbench gf-workbench-single"}>
          <div className="gf-chat-card" aria-label="Genie conversational ordering interface">
            <div className="gf-chat-bar">
              <div className="gf-chat-title">
                <span className="gf-avatar" aria-hidden>
                  <Sparkles size={15} />
                </span>
                <div>
                  <b>Genie</b>
                  <small>{isAuthenticated ? "MCP connected · explicit confirmation enforced" : "Guest mode · no sign-in required to explore"}</small>
                </div>
              </div>
              <label className="studio-city-inline">
                <MapPin size={13} aria-hidden />
                <select
                  aria-label="Choose city for live recommendations"
                  value={location?.city ?? ""}
                  onChange={(e) => onSelectCity(e.target.value)}
                >
                  <option value="">Choose a city</option>
                  {DEMO_LOCATIONS.map((l) => (
                    <option key={l.city} value={l.city}>
                      {l.label} (Demo)
                    </option>
                  ))}
                </select>
              </label>
            </div>

            {backendStatus !== "ready" && (
              <div className={`gf-wake-bar is-${backendStatus}`} role="status" aria-live="polite">
                {backendStatus === "offline" ? (
                  <>
                    <WifiOff size={13} aria-hidden />
                    <span>Backend is offline or taking longer than usual.</span>
                    {onRetryBackend && (
                      <button type="button" className="gf-wake-retry" onClick={onRetryBackend}>
                        <RefreshCw size={12} aria-hidden /> Retry
                      </button>
                    )}
                  </>
                ) : (
                  <>
                    <Loader2 size={13} className="spin" aria-hidden />
                    <span>
                      {backendStatus === "slow"
                        ? "Backend is still waking up. You can keep typing while it connects."
                        : "Waking up the live menu backend..."}
                    </span>
                  </>
                )}
              </div>
            )}

            <div className="gf-log" ref={logRef} aria-live="polite">
              {lines.map((line, i) => (
                <div key={i} className={`gf-msg gf-msg-${line.who}`}>
                  <p>{line.text}</p>
                  {line.askCity && (
                    <div className="studio-city-picks" aria-label="Pick a supported city">
                      {DEMO_LOCATIONS.map((loc) => (
                        <button
                          key={loc.city}
                          type="button"
                          className="gf-chip"
                          onClick={() => {
                            const replay = Boolean(lastPrompt && !answerGeneralFoodQuestion(lastPrompt));
                            if (replay) skipNextAutoFetchRef.current = true;
                            onSelectCity(loc.city);
                            if (replay) {
                              void sendMessage(lastPrompt, loc);
                            }
                          }}
                        >
                          {loc.city}
                        </button>
                      ))}
                    </div>
                  )}
                  {line.toolTrace && line.toolTrace.length > 0 && <CompactTrace trace={line.toolTrace} />}
                </div>
              ))}
              {busy && (
                <div className="gf-msg gf-msg-genie">
                  <p className="gf-thinking">
                    <Loader2 size={14} className="spin" aria-hidden />
                    <span>{activity || "Thinking..."}</span>
                  </p>
                </div>
              )}
              {error && (
                <p className="error gf-error" role="alert">
                  {error}
                </p>
              )}
            </div>

            <div className="gf-chips" aria-label="Suggested questions">
              {SUGGESTED_PROMPTS.map((p) => (
                <button
                  key={p}
                  type="button"
                  className="gf-chip"
                  disabled={busy}
                  onClick={() => void sendMessage(p)}
                >
                  {p}
                </button>
              ))}
            </div>

            <form
              className="gf-composer"
              onSubmit={(e) => {
                e.preventDefault();
                void sendMessage(input);
              }}
            >
              <input
                type="text"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder="Tell Genie what you're craving..."
                maxLength={1000}
                autoComplete="off"
                aria-label="Tell Genie what you're craving"
              />
              <button type="submit" className="button gf-send" disabled={busy || !input.trim()}>
                <Send size={15} aria-hidden />
                <span>Send</span>
              </button>
            </form>

            <div className="gf-live-link">
              {isAuthenticated ? (
                <>
                  <small>
                    <ShieldCheck size={13} aria-hidden /> Profile rules and confirmation safeguards active.
                  </small>
                  <Link to="/chat">
                    Open full workspace <ArrowRight size={13} aria-hidden />
                  </Link>
                </>
              ) : (
                <>
                  <small>Sign in for saved allergen checks, preferences, and real ordering.</small>
                  <span className="studio-auth-links">
                    <Link to="/login" onClick={persistHandoff}>Login</Link>
                    <Link to="/signup" onClick={persistHandoff}>
                      Sign up <ArrowRight size={13} aria-hidden />
                    </Link>
                  </span>
                </>
              )}
            </div>
          </div>

          {showDemoCart && (
            <aside className="gf-demo-cart" aria-label="Demo cart and preview">
              <div className="gf-demo-head">
                <span className="gf-demo-title">
                  <ShoppingBag size={16} aria-hidden />
                  <b>Demo Cart</b>
                </span>
                <span className="gf-demo-badge">{demoCart.reduce((s, i) => s + i.quantity, 0)}</span>
              </div>
              <p className="gf-demo-disclaimer">
                {location ? `Demo location: ${location.label}.` : "Demo cart."} Not your real address. Sign in to verify allergens and place an order.
              </p>
              {demoNotice && <p className="gf-demo-notice" role="status">{demoNotice}</p>}
              <div className="gf-demo-rest">
                <small>From</small>
                <b>{demoCart[0].restaurant_name}</b>
              </div>
              <ul className="gf-demo-items">
                {demoCart.map((item) => (
                  <li key={item.dish_id}>
                    <div className="gf-demo-item-info">
                      <b>{item.name}</b>
                      <small>{inr(item.price_paise)} each</small>
                    </div>
                    <div className="gf-qty">
                      <button
                        type="button"
                        aria-label={`Decrease quantity of ${item.name}`}
                        onClick={() => updateDemoQty(item.dish_id, -1)}
                      >
                        <Minus size={12} aria-hidden />
                      </button>
                      <span>{item.quantity}</span>
                      <button
                        type="button"
                        aria-label={`Increase quantity of ${item.name}`}
                        onClick={() => updateDemoQty(item.dish_id, 1)}
                      >
                        <Plus size={12} aria-hidden />
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
              <div className="gf-demo-totals">
                <div><span>Items</span><span>{inr(demoTotals.subtotal_paise)}</span></div>
                {showPreview && (
                  <>
                    <div><span>Delivery (est.)</span><span>{inr(demoTotals.delivery_fee_paise)}</span></div>
                    <div><span>Packaging (est.)</span><span>{inr(demoTotals.packaging_fee_paise)}</span></div>
                    <div><span>Tax (5% est.)</span><span>{inr(demoTotals.tax_paise)}</span></div>
                  </>
                )}
                <div className="gf-demo-total-row">
                  <b>{showPreview ? "Preview Total" : "Estimated Total"}</b>
                  <b>{inr(demoTotals.total_paise)}</b>
                </div>
              </div>
              <div className="gf-demo-actions">
                {!showPreview ? (
                  <button type="button" className="button secondary" onClick={() => setShowPreview(true)}>
                    Preview order
                  </button>
                ) : (
                  <Link to="/login" className="button" onClick={persistHandoff}>
                    Sign in to place order <ArrowRight size={15} aria-hidden />
                  </Link>
                )}
                <button
                  type="button"
                  className="gf-clear-btn"
                  onClick={() => {
                    setDemoCart([]);
                    setShowPreview(false);
                    setDemoNotice("");
                  }}
                >
                  <Trash2 size={13} aria-hidden /> Clear demo cart
                </button>
              </div>
            </aside>
          )}
        </div>

        {/* Progressive reveal: restaurants and dishes render independently as soon as each responds */}
        {(location || restsLoading || dishesLoading || restaurants.length > 0 || dishes.length > 0) && (
          <div className="gf-recs" aria-label="Live restaurant and dish recommendations">
            <div className="gf-recs-head">
              <div>
                <h3>{recsHeading || "Live matches"}</h3>
                {location && <small>Real catalogue data for {location.label}</small>}
              </div>
              {location && (
                <Link to={`/discover?city=${encodeURIComponent(location.city)}`} className="gf-recs-link">
                  View all in {location.city} <ArrowRight size={15} aria-hidden />
                </Link>
              )}
            </div>

            {restsLoading ? (
              <SkeletonCards count={4} />
            ) : restaurants.length > 0 ? (
              <div className="gf-recs-grid">
                {restaurants.map((r) => (
                  <Link key={r.id} to={`/restaurants/${r.id}`} className="card food-card gf-rec-card">
                    <FoodImage name={r.name} cuisine={r.cuisine} kind="restaurant" className="gf-rec-img" />
                    <div className="card-body">
                      <div className="card-title-row">
                        <h3>{r.name}</h3>
                        {r.rating && (
                          <span className="rating-pill">
                            <Star size={12} aria-hidden /> {r.rating}
                          </span>
                        )}
                      </div>
                      <small>{r.cuisine ?? "Restaurant"} · from {inr(r.from_price_paise)}</small>
                      <div className="card-foot">
                        <span className="gf-eta">
                          <Clock size={12} aria-hidden />
                          {r.eta_minutes != null ? `~${r.eta_minutes} min` : "ETA at checkout"}
                        </span>
                        <ArrowRight size={14} className="card-arrow" aria-hidden />
                      </div>
                    </div>
                  </Link>
                ))}
              </div>
            ) : null}

            {dishesLoading ? (
              <div className="gf-dishes-wrap">
                <h4 className="gf-subhead">Dishes to explore</h4>
                <SkeletonCards count={4} />
              </div>
            ) : dishes.length > 0 ? (
              <div className="gf-dishes-wrap">
                <h4 className="gf-subhead">Dishes to explore</h4>
                <div className="gf-recs-grid">
                  {dishes.map((d) => (
                    <article key={d.id} className="card food-card gf-rec-card">
                      <FoodImage name={d.name} cuisine={d.restaurant.cuisine} className="gf-rec-img" />
                      <div className="card-body">
                        <div className="card-title-row">
                          <h3>{d.name}</h3>
                          <span className="price">{inr(d.price_paise)}</span>
                        </div>
                        <small>{d.restaurant.name}</small>
                        <div className="gf-dish-tags">
                          {d.spice_level != null && d.spice_level >= 3 && (
                            <span className="pill spice-pill">
                              <Flame size={11} aria-hidden /> Spicy {d.spice_level}/5
                            </span>
                          )}
                          {d.eta_minutes != null && (
                            <span className="gf-eta">
                              <Clock size={12} aria-hidden /> ~{d.eta_minutes} min
                            </span>
                          )}
                        </div>
                        <div className="gf-dish-foot">
                          <Link to={`/restaurants/${d.restaurant_id}`}>Menu</Link>
                          {!isAuthenticated ? (
                            <button
                              type="button"
                              className="button gf-add-btn"
                              onClick={() =>
                                addToDemoCart({
                                  id: d.id,
                                  name: d.name,
                                  price_paise: d.price_paise,
                                  restaurant_id: d.restaurant_id,
                                  restaurant_name: d.restaurant.name,
                                })
                              }
                            >
                              <Plus size={13} aria-hidden /> Demo cart
                            </button>
                          ) : (
                            <button
                              type="button"
                              className="button gf-add-btn"
                              disabled={busy}
                              onClick={() => {
                                void (async () => {
                                  setBusy(true);
                                  setError("");
                                  setActivity(`Adding ${d.name}...`);
                                  try {
                                    const res = await chat(
                                      `Add ${d.name}`,
                                      convId,
                                      { type: "add_to_cart", dish_id: d.id },
                                      undefined,
                                      location?.city,
                                    );
                                    setConvId(res.conversation_id);
                                    setLines((prev) => [
                                      ...prev,
                                      { who: "user", text: `Add ${d.name}` },
                                      { who: "genie", text: res.reply, toolTrace: res.tool_trace, cards: res.cards },
                                    ]);
                                  } catch (e) {
                                    setError(e instanceof Error ? e.message : "Could not add dish to cart.");
                                  } finally {
                                    setBusy(false);
                                    setActivity("");
                                  }
                                })();
                              }}
                            >
                              <Plus size={13} aria-hidden /> Add
                            </button>
                          )}
                        </div>
                      </div>
                    </article>
                  ))}
                </div>
              </div>
            ) : null}

            {!restsLoading && !dishesLoading && restaurants.length === 0 && dishes.length === 0 && (
              <div className="gf-empty">
                <p>No live matches found for those filters.</p>
                <button
                  type="button"
                  className="button ghost"
                  onClick={() => void sendMessage("Find budget-friendly meals.")}
                >
                  Try budget-friendly meals
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
