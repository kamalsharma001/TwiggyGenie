import {
  AlertCircle,
  CheckCircle2,
  Loader2,
  MessageCircle,
  Minus,
  Plus,
  RefreshCw,
  ShieldCheck,
  ShoppingCart,
  Sparkles,
  Star,
  Trash2,
  Users,
} from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { FoodImage } from "../../components/ui/FoodImage";
import { Reveal } from "../../components/ui/Reveal";
import { inr, priceBand } from "../../format";
import { isUncertain } from "../../services/client";
import { msg } from "../../app/shared";
import {
  addMealToCart,
  composeMeal,
  type ComposeReply,
  type MealProposal,
} from "./mealApi";

const QUICK_PROMPTS = [
  "Dinner for 3 people, vegetarian, no peanuts, North Indian, under ₹900",
  "Lunch for 2, vegetarian, South Indian, under ₹500",
  "Vegetarian snacks for 2, Street Food, under ₹450",
  "Dinner for 2, desserts, no tree nuts, under ₹600",
] as const;

const FOLLOW_UPS = [
  "Make it cheaper",
  "Add a dessert",
  "Remove rice",
  "Make it for 2 people instead",
] as const;

function dietLabel(diet: string | null): string | null {
  if (diet === "veg") return "Veg";
  if (diet === "egg") return "Egg";
  if (diet === "nonveg") return "Non-veg";
  return null;
}

export default function MealComposer() {
  const [prompt, setPrompt] = useState("");
  const [followUp, setFollowUp] = useState("");
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState("");
  const [cartNote, setCartNote] = useState("");
  const [addedDone, setAddedDone] = useState(false);
  const [reply, setReply] = useState<ComposeReply | null>(null);
  const [active, setActive] = useState<MealProposal | null>(null);
  const [addRequestId, setAddRequestId] = useState<string | null>(null);

  async function runCompose(message: string, useCurrent: boolean) {
    const trimmed = message.trim();
    if (!trimmed || busy) return;
    setBusy(true);
    setError("");
    setCartNote("");
    setAddedDone(false);
    setAddRequestId(null);
    try {
      const res = await composeMeal({
        message: trimmed,
        current_proposal: useCurrent ? active : null,
      });
      setReply(res);
      setActive(res.proposal);
      if (useCurrent) setFollowUp("");
    } catch (e) {
      setError(msg(e));
    }
    setBusy(false);
  }

  function selectAlternative(alt: MealProposal) {
    setActive(alt);
    setCartNote("");
    setAddedDone(false);
    setAddRequestId(null);
  }

  function removeItem(dishId: string) {
    if (!active || active.items.length <= 1) return;
    const nextItems = active.items.filter((i) => i.dish_id !== dishId);
    const subtotal = nextItems.reduce((sum, i) => sum + i.line_total_paise, 0);
    const tax = Math.floor((subtotal * 5 + 50) / 100);
    const delivery = active.pricing.delivery_fee_paise;
    const packaging = active.pricing.packaging_fee_paise;
    setActive({
      ...active,
      items: nextItems,
      pricing: {
        subtotal_paise: subtotal,
        delivery_fee_paise: delivery,
        packaging_fee_paise: packaging,
        tax_paise: tax,
        total_paise: subtotal + delivery + packaging + tax,
      },
    });
    setAddRequestId(null);
    setAddedDone(false);
  }

  function changeQty(dishId: string, delta: number) {
    if (!active) return;
    const nextItems = active.items.map((i) => {
      if (i.dish_id !== dishId) return i;
      const quantity = Math.max(1, Math.min(20, i.quantity + delta));
      return { ...i, quantity, line_total_paise: i.unit_price_paise * quantity };
    });
    const subtotal = nextItems.reduce((sum, i) => sum + i.line_total_paise, 0);
    const tax = Math.floor((subtotal * 5 + 50) / 100);
    const delivery = active.pricing.delivery_fee_paise;
    const packaging = active.pricing.packaging_fee_paise;
    setActive({
      ...active,
      items: nextItems,
      pricing: {
        subtotal_paise: subtotal,
        delivery_fee_paise: delivery,
        packaging_fee_paise: packaging,
        tax_paise: tax,
        total_paise: subtotal + delivery + packaging + tax,
      },
    });
    setAddRequestId(null);
    setAddedDone(false);
  }

  async function handleAddMeal() {
    if (!active || adding) return;
    const reqId = addRequestId ?? crypto.randomUUID();
    setAddRequestId(reqId);
    setAdding(true);
    setError("");
    setCartNote("");
    try {
      const cart = await addMealToCart(
        reqId,
        active.items.map((i) => ({ dish_id: i.dish_id, quantity: i.quantity })),
        true,
        reply?.constraints.budget_paise ?? undefined,
      );
      setAddRequestId(null);
      setAddedDone(true);
      setCartNote(`Added ${cart.items.length} meal items to your cart. Total: ${inr(cart.total_paise)}.`);
    } catch (e) {
      if (isUncertain(e)) {
        setError("We couldn't confirm whether the meal was added. Pressing Add Meal to Cart again is safe and won't add duplicates.");
      } else {
        setAddRequestId(null);
        setError(msg(e));
      }
    }
    setAdding(false);
  }

  const budgetCap = reply?.constraints.budget_paise ?? null;
  const overBudget = active && budgetCap != null && active.pricing.total_paise > budgetCap;

  return (
    <div className="mc-page">
      <div className="genie-tabs" role="tablist" aria-label="Genie modes">
        <Link to="/chat" className="genie-tab">
          <MessageCircle size={15} aria-hidden /> Chat with Genie
        </Link>
        <Link to="/meal-composer" className="genie-tab active" aria-current="page">
          <Sparkles size={15} aria-hidden /> Smart Meal Composer
        </Link>
      </div>

      <div className="page-head">
        <h1>Smart Meal Composer</h1>
        <p><small>Describe the meal you want in plain language. Every dish, allergen rule, and price is verified by the backend.</small></p>
      </div>

      <section className="panel mc-prompt-card">
        <form
          className="mc-form"
          onSubmit={(e) => {
            e.preventDefault();
            void runCompose(prompt, false);
          }}
        >
          <label htmlFor="meal-prompt">Describe your meal</label>
          <textarea
            id="meal-prompt"
            rows={2}
            maxLength={1000}
            placeholder="e.g. Dinner for 3 people, vegetarian, no peanuts, North Indian, under ₹900"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
          />
          <div className="mc-form-actions">
            <button type="submit" className="primary send-btn" disabled={busy || !prompt.trim()}>
              {busy ? <><Loader2 size={15} className="spin" aria-hidden /> Composing…</> : <><Sparkles size={15} aria-hidden /> Compose Meal</>}
            </button>
            <small>No form required. Ask naturally and refine with follow-ups.</small>
          </div>
        </form>
        <div className="chips">
          {QUICK_PROMPTS.map((q) => (
            <button key={q} type="button" disabled={busy} onClick={() => { setPrompt(q); void runCompose(q, false); }}>
              {q}
            </button>
          ))}
        </div>
      </section>

      {error && (
        <p className="error feedback-in" role="alert">
          <AlertCircle size={15} aria-hidden /> {error}
        </p>
      )}

      {cartNote && (
        <div className="feedback-bar feedback-in" role="status">
          <span><CheckCircle2 size={16} aria-hidden /> {cartNote}</span>
          <div className="land-actions">
            <Link className="button" to="/cart">Review Cart &amp; Checkout</Link>
            <Link className="button secondary" to="/chat">Continue in Chat</Link>
          </div>
        </div>
      )}

      {reply && (
        <div className="mc-result result-swap">
          <div className="mc-constraints" aria-label="Applied constraints">
            <span className="pill"><Users size={13} aria-hidden /> {reply.constraints.people} {reply.constraints.people === 1 ? "person" : "people"}</span>
            <span className="pill"><ShieldCheck size={13} aria-hidden /> {reply.constraints.vegan ? "vegan" : reply.constraints.diet}</span>
            {reply.constraints.city && <span className="pill">{reply.constraints.city}</span>}
            {reply.constraints.cuisine && <span className="pill">{reply.constraints.cuisine}</span>}
            {reply.constraints.budget_paise != null && <span className="pill">Under {inr(reply.constraints.budget_paise)}</span>}
            {reply.constraints.allergens.length > 0 && <span className="pill muted">No {reply.constraints.allergens.join(", ")}</span>}
          </div>

          {reply.status === "NEEDS_CLARIFICATION" && (
            <div className="panel empty">
              <MessageCircle size={26} aria-hidden />
              <h2>A quick detail needed</h2>
              <p>{reply.clarification ?? reply.explanation}</p>
            </div>
          )}

          {reply.status === "NO_MATCH" && (
            <div className="panel empty">
              <AlertCircle size={28} aria-hidden />
              <h2>No matching meal found</h2>
              <p>{reply.explanation}</p>
              {reply.reasons.length > 0 && (
                <ul className="mc-reasons">
                  {reply.reasons.map((r, i) => <li key={i}>{r}</li>)}
                </ul>
              )}
              {reply.clarification && <small>{reply.clarification}</small>}
            </div>
          )}

          {active && (
            <div className="split mc-layout">
              <div className="mc-main">
                <section className="panel mc-proposal-card">
                  <div className="mc-rest-head">
                    <div>
                      <div className="rest-badges">
                        <span className="status-tag open">Open</span>
                        {active.cuisine && <span className="pill">{active.cuisine}</span>}
                        {priceBand(active.price_band) && <span className="pill">{priceBand(active.price_band)}</span>}
                      </div>
                      <h2>{active.restaurant_name}</h2>
                      <p className="rest-meta">
                        <span>{active.city}</span>
                        <span><Star size={14} aria-label="Rating" /> {active.rating ?? "–"}</span>
                        <span>{active.items.length} {active.items.length === 1 ? "dish" : "dishes"}</span>
                      </p>
                    </div>
                  </div>
                  <p className="mc-explanation">{reply.explanation}</p>
                  <p className="mc-serving-note">
                    <small>{active.quantity_note}</small>
                  </p>

                  <div className="menu-list">
                    {active.items.map((item, idx) => (
                      <Reveal key={item.dish_id} delay={idx * 45} variant="serve">
                        <article className="row dish-row mc-dish-row">
                          <FoodImage name={item.name} cuisine={active.cuisine} className="menu-thumb" />
                          <div className="dish-info">
                            <div className="dish-title-line">
                              <b>{item.name}</b>
                              <span className="tag role-tag">{item.role}</span>
                              {dietLabel(item.diet) && <span className={`tag diet-${item.diet}`}>{dietLabel(item.diet)}</span>}
                              {item.jain_friendly && <span className="tag jain">Jain</span>}
                            </div>
                            <small>
                              {inr(item.unit_price_paise)} each
                              {item.prep_minutes != null ? ` · ${item.prep_minutes} min prep` : ""}
                              {" · "}Allergens: {item.allergens === null ? "unknown" : item.allergens.join(", ") || "none listed"}
                            </small>
                            <div className="mc-item-actions">
                              <button
                                type="button"
                                className="mc-mini-btn"
                                disabled={busy}
                                onClick={() => void runCompose(`Replace ${item.name}`, true)}
                              >
                                <RefreshCw size={12} aria-hidden /> Replace
                              </button>
                              <button
                                type="button"
                                className="mc-mini-btn danger"
                                disabled={busy || active.items.length <= 1}
                                onClick={() => removeItem(item.dish_id)}
                              >
                                <Trash2 size={12} aria-hidden /> Remove
                              </button>
                            </div>
                          </div>
                          <div className="dish-actions">
                            <div className="qty-control">
                              <button type="button" aria-label={`Fewer ${item.name}`} onClick={() => changeQty(item.dish_id, -1)}><Minus size={13} /></button>
                              <span key={item.quantity} className="qty-pop">{item.quantity}</span>
                              <button type="button" aria-label={`More ${item.name}`} onClick={() => changeQty(item.dish_id, 1)}><Plus size={13} /></button>
                            </div>
                            <span key={item.line_total_paise} className="price price-flash">{inr(item.line_total_paise)}</span>
                          </div>
                        </article>
                      </Reveal>
                    ))}
                  </div>
                </section>

                <section className="panel mc-followup-card">
                  <h3>Refine this meal</h3>
                  <div className="chips">
                    {FOLLOW_UPS.map((f) => (
                      <button key={f} type="button" disabled={busy} onClick={() => void runCompose(f, true)}>
                        {f}
                      </button>
                    ))}
                  </div>
                  <form
                    className="composer"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void runCompose(followUp, true);
                    }}
                  >
                    <input
                      value={followUp}
                      maxLength={1000}
                      placeholder="e.g. Replace the paneer dish, or add a dessert"
                      onChange={(e) => setFollowUp(e.target.value)}
                    />
                    <button type="submit" className="primary" disabled={busy || !followUp.trim()}>
                      Update
                    </button>
                  </form>
                </section>

                {reply.alternatives.length > 0 && (
                  <section className="mc-alts">
                    <h3>Other matching restaurants</h3>
                    <div className="grid">
                      {reply.alternatives.map((alt) => (
                        <button
                          key={alt.restaurant_id}
                          type="button"
                          className="card food-card mc-alt-card"
                          aria-pressed={active.restaurant_id === alt.restaurant_id}
                          onClick={() => selectAlternative(alt)}
                        >
                          <FoodImage name={alt.restaurant_name} cuisine={alt.cuisine} kind="restaurant" className="card-photo" />
                          <div className="card-body">
                            <b>{alt.restaurant_name}</b>
                            <small>{alt.cuisine} · {alt.items.length} dishes</small>
                            <span className="price">{inr(alt.pricing.total_paise)}</span>
                          </div>
                        </button>
                      ))}
                    </div>
                  </section>
                )}
              </div>

              <aside className="panel summary-card cart-drawer-in">
                <h2>Meal summary</h2>
                <dl className="bill-list">
                  <div className="line"><dt>Items</dt><dd className="price-flash" key={`sub:${active.pricing.subtotal_paise}`}>{inr(active.pricing.subtotal_paise)}</dd></div>
                  <div className="line"><dt>Delivery</dt><dd>{inr(active.pricing.delivery_fee_paise)}</dd></div>
                  <div className="line"><dt>Packaging</dt><dd>{inr(active.pricing.packaging_fee_paise)}</dd></div>
                  <div className="line"><dt>Tax</dt><dd>{inr(active.pricing.tax_paise)}</dd></div>
                  <div className="line total"><dt>Total</dt><dd className="price-flash" key={`tot:${active.pricing.total_paise}`}>{inr(active.pricing.total_paise)}</dd></div>
                </dl>
                {budgetCap != null && (
                  <span className={`status-tag ${overBudget ? "warn" : "open"}`}>
                    {overBudget ? `Over ${inr(budgetCap)} budget` : `Within ${inr(budgetCap)} budget`}
                  </span>
                )}
                {active.requires_high_value_approval && (
                  <small className="error">Orders above ₹2,000 require a second explicit approval at checkout.</small>
                )}
                <button
                  type="button"
                  className="primary send-btn"
                  disabled={adding || Boolean(overBudget)}
                  onClick={() => void handleAddMeal()}
                >
                  {adding ? (
                    <><Loader2 size={15} className="spin" aria-hidden /> Adding…</>
                  ) : addedDone ? (
                    <><CheckCircle2 size={15} aria-hidden /> Added to Cart</>
                  ) : (
                    <><ShoppingCart size={15} aria-hidden /> Add Meal to Cart</>
                  )}
                </button>
                <small>Nothing is ordered until you review your cart and explicitly confirm checkout.</small>
              </aside>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
