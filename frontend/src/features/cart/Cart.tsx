import { Minus, Plus, ShieldCheck, ShoppingBag } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, isUncertain, request } from "../../services/client";
import { load, save } from "../../services/store";
import type { Cart, Money, Order, Preview } from "../../services/types";
import { msg, useLoad } from "../../app/shared";
import { inr } from "../../format";
import { FoodImage } from "../../components/ui/FoodImage";
import { MenuRowsSkeleton } from "../../components/ui/Skeleton";

const Bill = ({ m }: { m: Money }) => (
  <dl className="bill-list">
    {([
      ["Items", m.subtotal_paise],
      ["Delivery", m.delivery_fee_paise],
      ["Packaging", m.packaging_fee_paise],
      ["Tax", m.tax_paise],
      ["Total", m.total_paise],
    ] as const).map(([k, v]) => (
      <div className={k === "Total" ? "line total" : "line"} key={k}>
        <dt>{k}</dt>
        <dd key={`${k}:${v}`} className="price-flash">{inr(v)}</dd>
      </div>
    ))}
  </dl>
);

const RESTART = ["CONFIRMATION_STALE", "CONFIRMATION_EXPIRED", "CONFIRMATION_INVALID", "APPROVAL_INVALID"];
interface Held { preview: Preview; approval?: string } // a confirmation sent but not yet answered

export default function CartPage() {
  const q = useLoad(() => request<Cart>("/api/cart"), "cart");
  const [held] = useState(() => load<Held>("confirming"));
  const [p, setP] = useState(held?.preview);
  const [approval, setApproval] = useState(held?.approval);
  const [placed, setPlaced] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState(held ? "Your last confirmation was not answered. Press the button again to finish or check it: one confirmation can place only one order." : "");
  const reset = () => { setP(undefined); setApproval(undefined); save("confirming", undefined); };

  async function run(label: string, f: () => Promise<void>) {
    setBusy(label); setError("");
    try { await f(); } catch (x) {
      const code = x instanceof ApiError ? x.code ?? "" : "";
      if (isUncertain(x)) setError(label === "place" ? "We couldn't confirm whether the order went through. Retrying is safe: one confirmation can place only one order. You can also check My Orders." : "We couldn't reach the server, so this may or may not have been saved. The cart below is reloaded when the connection returns.");
      else {
        if (label === "place") save("confirming", undefined);
        if (RESTART.includes(code)) { reset(); setError(`${msg(x)} Preview your order again.`); } else setError(msg(x));
      }
      q.reload();
    }
    setBusy("");
  }

  const edit = (id: string, n: number) => run("edit", async () => { reset(); q.setData(await request<Cart>(`/api/cart/items/${id}`, n ? "PATCH" : "DELETE", n ? { quantity: n } : undefined)); });
  const place = () => run("place", async () => {
    save("confirming", { preview: p, approval });
    const o = await request<Order>("/api/orders", "POST", { confirmation_id: p!.confirmation_id, approval_id: approval });
    save("confirming", undefined);
    if (o.status === "HIGH_VALUE_APPROVAL_REQUIRED") setApproval(o.approval_id);
    else if (o.status === "PLACED") {
      reset();
      const r = o as Order & { replayed?: boolean; order_status?: string };
      setPlaced(r.replayed ? `Order ${o.order_id.slice(0, 8)} was already placed. Current status: ${r.order_status?.replaceAll("_", " ").toLowerCase()}.` : `Order ${o.order_id.slice(0, 8)} placed for ${inr(o.total_paise)}.`);
      q.reload();
    } else setError(`Order not placed: ${o.status}`);
  });

  const c = q.data;
  if (placed) {
    return (
      <div className="panel empty order-success">
        <ShieldCheck size={36} className="success-pop" aria-hidden />
        <h1>{placed}</h1>
        <Link className="button" to="/orders">View my orders</Link>
      </div>
    );
  }

  return (<>
    <div className="page-head">
      <h1>Your cart</h1>
      <p><small>Review items and confirm your order preview before anything is placed.</small></p>
    </div>
    {q.error ? (
      <p className="error" role="alert">{q.error} <button type="button" onClick={q.reload}>Try again</button></p>
    ) : !c ? (
      <MenuRowsSkeleton count={3} />
    ) : null}
    {error && <p className="error" role="alert">{error}</p>}
    {c && !c.items.length && !p && (
      <div className="panel empty">
        <ShoppingBag size={30} aria-hidden />
        <h2>Your cart is empty</h2>
        <p>Browse restaurants by city or ask Genie to help build a meal.</p>
        <div className="land-actions">
          <Link className="button" to="/discover">Find something to eat</Link>
          <Link className="button secondary" to="/chat">Ask Genie</Link>
        </div>
      </div>
    )}
    {c && (c.items.length > 0 || p) && (
      <div className="split">
        <div className="cart-items">
          {c.items.map((i) => (
            <div className="row dish-row" key={i.item_id}>
              <FoodImage name={i.name} className="menu-thumb" />
              <div className="dish-info">
                <b>{i.name}</b>
                <small>{inr(i.unit_price_paise)} each · Line total <span key={i.quantity} className="price-flash">{inr(i.unit_price_paise * i.quantity)}</span></small>
                {i.block_reason && <span className="status-tag warn">{i.block_reason.replaceAll("_", " ").toLowerCase()}</span>}
              </div>
              <div className="qty-control">
                <button type="button" aria-label={`Fewer ${i.name}`} disabled={!!busy} onClick={() => void edit(i.item_id, i.quantity - 1)}><Minus size={14} /></button>
                <span key={i.quantity} className="qty-pop">{i.quantity}</span>
                <button type="button" aria-label={`More ${i.name}`} disabled={!!busy || i.quantity >= 20} onClick={() => void edit(i.item_id, i.quantity + 1)}><Plus size={14} /></button>
              </div>
            </div>
          ))}
        </div>
        <section className="panel summary-card cart-drawer-in">
          <h2>{p ? "Check your order" : "Bill details"}</h2>
          <Bill m={p ?? c} />
          {p ? (
            <>
              <div className="preview-meta">
                <b>{p.restaurant}</b>
                <small>Delivering to {p.address}{p.eta_minutes != null ? ` · About ${p.eta_minutes} min` : ""}</small>
                {p.applied_budget_paise != null && <small>Budget cap: {inr(p.applied_budget_paise)}</small>}
              </div>
              {approval && <p className="error" role="alert">High-value order of {inr(p.total_paise)}. Approve it a second time to place it.</p>}
              <button type="button" className="primary" disabled={!!busy} onClick={() => void place()}>
                {busy === "place" ? "Confirming…" : approval ? "Approve this order" : "Place order"}
              </button>
              <button type="button" disabled={!!busy} onClick={reset}>Back to cart</button>
            </>
          ) : (
            <button
              type="button"
              className="primary"
              disabled={!!busy}
              onClick={() => void run("preview", async () => setP(await request<Preview>("/api/orders/preview", "POST", {})))}
            >
              {busy === "preview" ? "Preparing…" : "Preview order"}
            </button>
          )}
        </section>
      </div>
    )}
  </>);
}
