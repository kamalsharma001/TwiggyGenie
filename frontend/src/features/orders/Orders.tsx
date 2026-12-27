import { CheckCircle2, Package, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { isUncertain, request } from "../../services/client";
import type { OrderRow } from "../../services/types";
import { msg, useLoad } from "../../app/shared";
import { inr } from "../../format";
import { FoodImage } from "../../components/ui/FoodImage";
import { Reveal } from "../../components/ui/Reveal";
import { MenuRowsSkeleton } from "../../components/ui/Skeleton";
import { OrderJourney } from "./OrderJourney";

const words = (s: string) => s.replaceAll("_", " ").toLowerCase();
const statusClass = (s: string) =>
  s === "DELIVERED" ? "open" : s === "CANCELLED" ? "closed" : "active-order";
const PAGE = 20;

export default function Orders() {
  const [past, setPast] = useState(false);
  const [page, setPage] = useState(0);
  const [error, setError] = useState("");
  const key = `${past ? "past" : "active"}:${page}`;
  const q = useLoad(
    async () => ({ key, ...(await request<{ total: number; items: OrderRow[] }>(`/api/orders?state=${past ? "past" : "active"}&limit=${PAGE}&offset=${page * PAGE}`)) }),
    key,
  );
  const data = q.data?.key === key ? q.data : undefined;
  const { reload } = q;
  useEffect(() => {
    if (past) return;
    const t = setInterval(reload, 10000);
    return () => clearInterval(t);
  }, [past, reload]);

  const cancel = async (id: string) => {
    setError("");
    try { await request(`/api/orders/${id}/cancel`, "POST"); }
    catch (x) { setError(isUncertain(x) ? "We couldn't confirm the cancellation. Check the status below." : msg(x)); }
    reload();
  };

  return (<>
    <div className="page-head">
      <h1>My orders</h1>
      <p><small>Live status updates come straight from the backend.</small></p>
    </div>
    <div className="chips">
      {[false, true].map((v) => (
        <button key={String(v)} aria-pressed={past === v} onClick={() => { setPast(v); setPage(0); }}>
          {v ? "Past orders" : "Active orders"}
        </button>
      ))}
      <button type="button" className="refresh-btn" onClick={reload}>
        <RefreshCw size={14} aria-hidden /> Refresh status
      </button>
    </div>
    {q.error ? (
      <p className="error" role="alert">{q.error} <button type="button" onClick={reload}>Try again</button></p>
    ) : !data ? (
      <MenuRowsSkeleton count={3} />
    ) : null}
    {error && <p className="error" role="alert">{error}</p>}
    {data && !data.items.length && (
      <div className="panel empty result-swap">
        <Package size={30} aria-hidden />
        <h2>No {past ? "past" : "active"} orders</h2>
        <p>When you place an order, its status and receipt appear here.</p>
        <Link className="button" to="/discover">Browse restaurants</Link>
      </div>
    )}
    {data?.items.map((o, idx) => (
      <Reveal key={o.order_id} delay={Math.min(idx, 6) * 55} variant="serve">
        <details className="panel order-card" open={!past}>
          <summary className="order-summary">
            <div>
              <b>{o.restaurant}</b>
              <small>Order {o.order_id.slice(0, 8)} · {new Date(o.placed_at).toLocaleString()}</small>
            </div>
            <div className="order-summary-right">
              <span key={o.status} className={`status-tag status-swap ${statusClass(o.status)}`}>
                {o.status === "DELIVERED" && <CheckCircle2 size={13} className="success-pop" aria-hidden />}
                {words(o.status)}
              </span>
              <b>{inr(o.total_paise)}</b>
            </div>
          </summary>
          <div className="order-body">
            <OrderJourney
              orderId={o.order_id}
              status={o.status}
              restaurant={o.restaurant}
              etaMinutes={!past ? o.eta_minutes : null}
            />
            {o.address && <p><small>Delivering to {o.address}</small></p>}
            <div className="order-items">
              {o.items.map((i, n) => (
                <div className="order-item-row" key={n}>
                  <FoodImage name={i.name} className="side-thumb" />
                  <span>{i.quantity} × {i.name}</span>
                  <span>{inr(i.unit_price_paise)} each</span>
                </div>
              ))}
            </div>
            <div className="line total"><span>Delivery, packaging and tax</span><span>{inr(o.total_paise - o.subtotal_paise)}</span></div>
            <ol className="order-timeline">
              {o.events.map((e) => (
                <li key={e.id}>
                  <b>{words(e.status)}</b>
                  <small>{new Date(e.at).toLocaleTimeString()}</small>
                </li>
              ))}
            </ol>
            {o.can_cancel && <button type="button" className="cancel-btn" onClick={() => void cancel(o.order_id)}>Cancel order</button>}
          </div>
        </details>
      </Reveal>
    ))}
    {data && data.total > PAGE && (
      <div className="chips">
        <button disabled={page === 0} onClick={() => setPage(page - 1)}>Newer</button>
        <button disabled={(page + 1) * PAGE >= data.total} onClick={() => setPage(page + 1)}>Older</button>
      </div>
    )}
  </>);
}
