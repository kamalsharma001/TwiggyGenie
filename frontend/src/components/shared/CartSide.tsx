import { Link } from "react-router-dom";
import { Minus, Plus, ShoppingCart, Trash2 } from "lucide-react";
import { useState } from "react";
import { isUncertain, request } from "../../services/client";
import type { Cart } from "../../services/types";
import { State, msg, useLoad } from "../../app/shared";
import { inr } from "../../format";
import { FoodImage } from "../ui/FoodImage";

export function CartSide({ version }: { version: number }) {
  const q = useLoad(() => request<Cart>("/api/cart"), String(version));
  const c = q.data;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Quantities are absolute, so repeating one of these after a lost response is harmless.
  async function edit(id: string, quantity: number) {
    setBusy(true); setError("");
    try { await request(`/api/cart/items/${id}`, quantity ? "PATCH" : "DELETE", quantity ? { quantity } : undefined); }
    catch (x) { setError(isUncertain(x) ? "We couldn't confirm that change. Check the cart below." : msg(x)); }
    q.reload(); setBusy(false);
  }
  return (
    <aside className="panel side cart-drawer-in" aria-label="Your cart">
      <div className="side-head">
        <ShoppingCart size={17} aria-hidden />
        <h2>Your cart</h2>
      </div>
      <State data={c} error={q.error} retry={q.reload} />
      {error && <p className="error" role="alert">{error}</p>}
      {c && (c.items.length ? (
        <>
          {c.items.map((i) => (
            <div className="side-item" key={i.item_id}>
              <FoodImage name={i.name} className="side-thumb" />
              <div className="side-item-info">
                <b>{i.quantity} × {i.name}</b>
                <small>{inr(i.unit_price_paise)} each</small>
                <span className="steps">
                  <button type="button" aria-label={`Fewer ${i.name}`} disabled={busy} onClick={() => void edit(i.item_id, i.quantity - 1)}><Minus size={13} /></button>
                  <button type="button" aria-label={`More ${i.name}`} disabled={busy || i.quantity >= 20} onClick={() => void edit(i.item_id, i.quantity + 1)}><Plus size={13} /></button>
                  <button type="button" aria-label={`Remove ${i.name}`} disabled={busy} onClick={() => void edit(i.item_id, 0)}><Trash2 size={13} /></button>
                </span>
              </div>
            </div>
          ))}
          <div className="line total"><b>Total</b><b key={c.total_paise} className="price-flash">{inr(c.total_paise)}</b></div>
          <Link className="button" to="/cart">Review order</Link>
        </>
      ) : (
        <p className="side-empty">Nothing here yet. Ask Genie for a dish or browse restaurants.</p>
      ))}
    </aside>
  );
}
