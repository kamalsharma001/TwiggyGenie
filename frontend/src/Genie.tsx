import { CheckCircle2, ChevronDown, Loader2, MessageCircle, Send, ShieldAlert, Sparkles, Star, Wrench, XCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { chat, type Action, type Cards, type ToolTraceEntry } from "./api";
import { CartSide } from "./components/shared/CartSide";
import { FoodImage } from "./components/ui/FoodImage";
import { isUncertain, request } from "./services/client";
import { load, save } from "./services/store";
import { submission, type Submission } from "./features/chat/requestId";
import { clearGuestHandoff, loadDemoCity, loadGuestHandoff, type GuestHandoff } from "./features/landing/demoLocations";
import { safeErrorCode, summarizeTrace, toolLabel } from "./features/chat/toolTrace";
import { CONFIRM_TEXT, inr, type Phase } from "./format";

interface Line { who: "you" | "genie"; text: string; cards?: Cards; toolTrace?: ToolTraceEntry[] }

function ToolTraceView({ trace }: { trace: ToolTraceEntry[] }) {
  const [open, setOpen] = useState(false);
  if (!trace.length) return null;
  const summary = summarizeTrace(trace);
  return (
    <div className="tool-trace">
      <button
        type="button"
        className="tool-trace-toggle"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <Wrench size={13} aria-hidden />
        <span>
          Tool trace · {summary.count} {summary.count === 1 ? "step" : "steps"}
          {summary.hasMs ? ` · ${summary.totalMs} ms` : ""}
        </span>
        {summary.issues > 0 && (
          <span className="tool-trace-issues">{summary.issues} blocked</span>
        )}
        <ChevronDown size={14} className={open ? "tool-trace-chev open" : "tool-trace-chev"} aria-hidden />
      </button>
      {open && (
        <ul className="tool-trace-list" aria-label="Sanitised MCP tool trace">
          {trace.map((entry, idx) => {
            const code = safeErrorCode(entry.error_code);
            const Icon = entry.ok ? CheckCircle2 : entry.status === "rejected" || entry.status === "stopped" ? ShieldAlert : XCircle;
            const statusText = entry.ok ? "OK" : entry.status === "rejected" ? "Blocked" : entry.status === "stopped" ? "Stopped" : "Failed";
            return (
              <li key={idx} className={`tool-trace-row is-${entry.status}`}>
                <Icon size={14} aria-hidden className="tool-trace-icon" />
                <span className="tool-trace-name">
                  <b>{toolLabel(entry.tool)}</b>
                  {entry.tool && <code>{entry.tool}</code>}
                </span>
                <span className="tool-trace-meta">
                  <span className={`tool-trace-badge is-${entry.status}`}>{statusText}</span>
                  {code && <code className="tool-trace-code">{code}</code>}
                  {typeof entry.ms === "number" && entry.ms >= 0 && <span className="tool-trace-ms">{entry.ms} ms</span>}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function CardsView({ cards, phase, send, busy }: { cards: Cards; phase: Phase; send: (m: string, a?: Action) => void; busy: boolean }) {
  const confirm = CONFIRM_TEXT[phase];
  return (
    <div className="cards">
      {cards.restaurants?.map((r) => (
        <div className="card chat-rest-card" key={r.id}>
          <FoodImage name={r.name} cuisine={r.cuisine} kind="restaurant" className="chat-thumb" />
          <div className="chat-card-info">
            <b>{r.name}</b>
            <small>{r.cuisine} · <Star size={12} aria-label="Rating" /> {r.rating ?? "–"} · from {inr(r.from_price_paise)}{r.eta_minutes != null ? ` · ~${r.eta_minutes} min` : ""}</small>
          </div>
          <button type="button" disabled={busy} onClick={() => send(`Show menu: ${r.name}`, { type: "menu", restaurant_id: r.id })}>Menu</button>
        </div>
      ))}
      {cards.dishes && (
        <div className="card">
          <b>{cards.restaurant?.name ?? "Matching dishes"}</b>
          {cards.dishes.map((d) => (
            <div className={d.eligible ? "dish" : "dish blocked"} key={d.id}>
              <FoodImage name={d.name} className="side-thumb" />
              <div className="dish-chat-info">
                <b>{d.name}</b>
                <small>
                  {d.restaurant_name ? `${d.restaurant_name} · ` : ""}
                  {inr(d.price_paise)}
                  {d.diet ? ` · ${d.diet}` : ""}
                  {d.eta_minutes != null ? ` · ~${d.eta_minutes} min` : ""}
                  {d.why_not ? ` · ${d.why_not}` : ""}
                </small>
              </div>
              {d.eligible && <button type="button" disabled={busy} onClick={() => send(`Add ${d.name}`, { type: "add_to_cart", dish_id: d.id })}>Add</button>}
            </div>
          ))}
        </div>
      )}
      {cards.cart && cards.cart.items.length > 0 && (
        <div className="card card-expand">
          <b>Your cart</b>
          {cards.cart.items.map((i, n) => <span key={n}>{i.quantity} × {i.name} · {inr(i.unit_price_paise)}</span>)}
          <small>Total with fees and tax: <b>{inr(cards.cart.total_paise)}</b></small>
          {phase === "CART_READY" && <button type="button" disabled={busy} onClick={() => send("Preview my order", { type: "preview" })}>Preview order</button>}
        </div>
      )}
      {cards.preview && (
        <div className="card preview card-expand">
          <b>Order preview · {cards.preview.restaurant}</b>
          {cards.preview.items.map((i, n) => <span key={n}>{i.quantity} × {i.name}</span>)}
          <small>Items {inr(cards.preview.subtotal_paise)} · Delivery {inr(cards.preview.delivery_fee_paise)} · Packaging {inr(cards.preview.packaging_fee_paise)} · Tax {inr(cards.preview.tax_paise)}</small>
          <b>Total {inr(cards.preview.total_paise)}</b>
        </div>
      )}
      {confirm && (
        <button type="button" className="primary" disabled={busy} onClick={() => send(confirm)}>
          {phase === "AWAITING_SECOND_CONFIRMATION" ? "Approve this order" : "Place order"}
        </button>
      )}
      {cards.order && (
        <div className="card">
          <b>Order {cards.order.order_id.slice(0, 8)}</b>
          <span>{cards.order.status.replaceAll("_", " ").toLowerCase()} · {inr(cards.order.total_paise)}</span>
        </div>
      )}
    </div>
  );
}

interface History { phase: Phase; preview: Cards["preview"] | null; messages: { role: "user" | "assistant"; content: string }[] }
const GREETING: Line = { who: "genie", text: "Hi, I'm Genie. Tell me what you're craving, for example “something spicy and vegetarian under ₹400”." };
const UNCONFIRMED = "We couldn't confirm whether that went through. Retry is safe: it will not run twice.";

export function Genie() {
  const [lines, setLines] = useState<Line[]>([GREETING]);
  const [conv, setConv] = useState(() => load<string>("conversation"));
  const [phase, setPhase] = useState<Phase>("IDLE");
  const [busy, setBusy] = useState(false);
  // An unanswered message is kept with its ID, so Retry works even after leaving this page.
  const [pending, setPending] = useState(() => load<Submission<Action>>("pending"));
  const [error, setError] = useState(pending ? "Your last message was not answered. " + UNCONFIRMED : "");
  const [handoff, setHandoff] = useState<GuestHandoff | null>(() => loadGuestHandoff());
  const [handoffMsg, setHandoffMsg] = useState("");
  const keep = (s?: Submission<Action>) => { save("pending", s); setPending(s); };

  async function importDemoCart() {
    if (!handoff?.demoCart.length || busy) return;
    setBusy(true);
    setHandoffMsg("");
    let added = 0;
    const blocked: string[] = [];
    for (const item of handoff.demoCart) {
      try {
        await request("/api/cart/items", "POST", {
          dish_id: item.dish_id,
          quantity: item.quantity,
          request_id: crypto.randomUUID(),
        });
        added += 1;
      } catch (e) {
        blocked.push(`${item.name}: ${e instanceof Error ? e.message : "blocked"}`);
      }
    }
    setBusy(false);
    setLines((l) => [...l]);
    if (blocked.length) {
      setHandoffMsg(`Imported ${added} item(s). Skipped: ${blocked.join("; ")}`);
    } else {
      setHandoffMsg(`Moved ${added} item(s) from your demo cart into your validated cart.`);
    }
    clearGuestHandoff();
    setHandoff(null);
  }

  useEffect(() => {
    const id = load<string>("conversation");
    if (!id) return;
    let on = true;
    request<History>(`/api/genie/conversations/${id}`).then((h) => {
      if (!on) return;
      const past: Line[] = h.messages.map((m) => ({ who: m.role === "user" ? "you" : "genie", text: m.content }));
      if (past.length && h.preview) past[past.length - 1] = { ...past[past.length - 1], cards: { preview: h.preview } };
      setLines([GREETING, ...past]); setPhase(h.phase);
    }, () => { if (on) setError("Couldn't load your earlier conversation."); });
    return () => { on = false; };
  }, []);

  const log = useRef<HTMLDivElement>(null);
  useEffect(() => { log.current?.scrollTo({ top: log.current.scrollHeight }); }, [lines, busy, error]);

  async function send(message: string, action?: Action, retry?: Submission<Action>) {
    if (!message.trim() || busy) return;
    const s = retry ?? submission(message, action, conv);
    keep(s);
    setBusy(true); setError("");
    if (!retry) setLines((l) => [...l, { who: "you", text: message }]);
    try {
      const activeCity = loadDemoCity()?.city;
      const r = await chat(s.message, s.conversation, s.action, s.id, activeCity);
      save("conversation", r.conversation_id); keep(undefined);
      setConv(r.conversation_id); setPhase(r.phase);
      const reply: Line = { who: "genie", text: r.reply, cards: r.cards, toolTrace: r.tool_trace };
      // after a reload the history may already hold this reply: attach its cards instead of repeating it
      setLines((l) => (retry && l.at(-1)?.text === r.reply ? [...l.slice(0, -1), reply] : [...l, reply]));
    } catch (e) {
      if (isUncertain(e)) setError(UNCONFIRMED);
      else { keep(undefined); setError(e instanceof Error ? e.message : "Something went wrong."); }
    }
    setBusy(false);
  }
  const lastCards = lines.length - 1;
  return (
    <div className="chatgrid">
      <section className="chat">
        <div className="genie-tabs" role="tablist" aria-label="Genie modes">
          <Link to="/chat" className="genie-tab active" aria-current="page">
            <MessageCircle size={15} aria-hidden /> Chat with Genie
          </Link>
          <Link to="/meal-composer" className="genie-tab">
            <Sparkles size={15} aria-hidden /> Smart Meal Composer
          </Link>
        </div>
        <div className="page-head">
          <h1>What are we craving today?</h1>
          <p><small>Genie helps you discover and build a cart. Every order requires your explicit confirmation.</small></p>
        </div>
        <div className="chips">
          {["Something spicy", "Vegetarian options", "Under ₹300", "In 30 minutes", "Show my cart"].map((t) => (
            <button key={t} disabled={busy} onClick={() => void send(t)}>{t}</button>
          ))}
        </div>
        {handoff && (
          <div className="handoff-bar" role="region" aria-label="Continue guest session">
            <span>
              <b>Continue from preview:</b>{" "}
              {handoff.lastPrompt ? `“${handoff.lastPrompt}”` : `${handoff.demoCart.length} demo cart item(s)`}
            </span>
            <span className="handoff-actions">
              {handoff.lastPrompt && (
                <button
                  type="button"
                  className="button"
                  disabled={busy}
                  onClick={() => {
                    const p = handoff.lastPrompt;
                    clearGuestHandoff();
                    setHandoff(null);
                    void send(p);
                  }}
                >
                  Ask Genie
                </button>
              )}
              {handoff.demoCart.length > 0 && (
                <button type="button" className="button secondary" disabled={busy} onClick={() => void importDemoCart()}>
                  Validate &amp; add cart ({handoff.demoCart.length})
                </button>
              )}
              <button type="button" className="link" onClick={() => { clearGuestHandoff(); setHandoff(null); }}>
                Dismiss
              </button>
            </span>
          </div>
        )}
        {handoffMsg && <p className="hint-line" role="status"><small>{handoffMsg}</small></p>}
        <div className="log" aria-live="polite" ref={log}>
          {lines.map((l, i) => (
            <div key={i} className={`msg ${l.who}`}>
              <p>{l.text}</p>
              {l.toolTrace && l.toolTrace.length > 0 && <ToolTraceView trace={l.toolTrace} />}
              {l.cards && <CardsView cards={l.cards} phase={i === lastCards ? phase : "IDLE"} send={(m, a) => void send(m, a)} busy={busy} />}
            </div>
          ))}
          {busy && (
            <div className="msg genie">
              <p className="tool-status typing"><Loader2 size={14} className="spin" aria-hidden /> <span /><span /><span /> Checking menus &amp; rules…</p>
            </div>
          )}
          {error && (
            <p className="error" role="alert">
              {error} {pending && <button className="link" disabled={busy} onClick={() => void send(pending.message, pending.action, pending)}>Retry</button>}
            </p>
          )}
        </div>
        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault();
            const f = e.currentTarget;
            const v = new FormData(f).get("m") as string;
            f.reset();
            void send(v);
          }}
        >
          <input name="m" placeholder="What are you craving?" maxLength={1000} autoComplete="off" />
          <button className="primary send-btn" disabled={busy}>
            <Send size={15} aria-hidden /> Send
          </button>
        </form>
      </section>
      <CartSide version={lines.length} />
    </div>
  );
}
