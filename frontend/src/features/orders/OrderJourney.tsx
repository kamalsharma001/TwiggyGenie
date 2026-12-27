import { useEffect, useState } from "react";
import {
  ORDER_FLOW,
  hasSeenStatus,
  journeyCopy,
  journeyStepIndex,
  markStatusSeen,
} from "./orderJourneyState";

interface OrderJourneyProps {
  orderId: string;
  status: string;
  restaurant: string;
  etaMinutes?: number | null;
}

const SPARKS = [0, 60, 120, 180, 240, 300] as const;

function PlacedScene({ accepted }: { accepted: boolean }) {
  return (
    <div className="oj-art oj-art-placed" aria-hidden="true">
      <div className="oj-sparks">
        {SPARKS.map((deg) => (
          <span
            key={deg}
            className="oj-spark"
            style={{ ["--spark-angle" as string]: `${deg}deg` }}
          />
        ))}
      </div>
      <svg viewBox="0 0 180 110" className="oj-svg" role="presentation">
        {/* Table shadow */}
        <ellipse cx="90" cy="96" rx="52" ry="7" fill="#e8d6c4" className="oj-shadow-settle" />
        {/* Warm food package / cloche base */}
        <g className="oj-plate-drop">
          <rect x="44" y="68" width="92" height="22" rx="7" fill="#fff" stroke="#eedfcf" strokeWidth="2" />
          <rect x="52" y="75" width="76" height="8" rx="4" fill="#ffeadb" />
          {/* Cloche dome */}
          <path d="M54 68a36 36 0 0 1 72 0Z" fill="#24211f" />
          <circle cx="90" cy="29" r="5" fill="#d84f00" />
        </g>
        {/* Confirmation ring + check */}
        <g className="oj-ring-badge" transform="translate(128, 30)">
          <circle cx="0" cy="0" r="19" fill="#fff" stroke="#eedfcf" strokeWidth="2" />
          <circle
            cx="0"
            cy="0"
            r="16"
            fill="none"
            stroke={accepted ? "#1f6f43" : "#d84f00"}
            strokeWidth="3"
            strokeLinecap="round"
            pathLength="100"
            className="oj-draw-ring"
          />
          <path
            d="M-7 0.5l4.5 4.5 9.5-9.5"
            fill="none"
            stroke={accepted ? "#1f6f43" : "#d84f00"}
            strokeWidth="3"
            strokeLinecap="round"
            strokeLinejoin="round"
            pathLength="100"
            className="oj-draw-check"
          />
        </g>
      </svg>
    </div>
  );
}

function PreparingScene() {
  return (
    <div className="oj-art oj-art-preparing" aria-hidden="true">
      <svg viewBox="0 0 180 110" className="oj-svg" role="presentation">
        {/* Soft shelf / heat base */}
        <rect x="42" y="92" width="96" height="6" rx="3" fill="#e8d6c4" />
        {/* Burner flame accents (solid shapes, no gradients) */}
        <g className="oj-burners">
          <rect x="64" y="85" width="12" height="7" rx="3.5" fill="#d84f00" />
          <rect x="84" y="83" width="12" height="9" rx="4" fill="#d84f00" />
          <rect x="104" y="85" width="12" height="7" rx="3.5" fill="#d84f00" />
        </g>
        {/* Rising steam curls */}
        <path
          d="M74 52c-4-7 4-11 0-18"
          fill="none"
          stroke="#d8a27c"
          strokeWidth="3"
          strokeLinecap="round"
          className="oj-steam oj-steam-1"
        />
        <path
          d="M92 48c-4-8 4-12 0-20"
          fill="none"
          stroke="#d84f00"
          strokeWidth="3"
          strokeLinecap="round"
          className="oj-steam oj-steam-2"
        />
        <path
          d="M110 52c-4-7 4-11 0-18"
          fill="none"
          stroke="#d8a27c"
          strokeWidth="3"
          strokeLinecap="round"
          className="oj-steam oj-steam-3"
        />
        {/* Wooden spatula stirring gently */}
        <g className="oj-spoon">
          <rect x="98" y="20" width="6" height="44" rx="3" fill="#8a4f00" transform="rotate(24 101 42)" />
          <ellipse cx="91" cy="60" rx="8" ry="5" fill="#b86b14" transform="rotate(24 91 60)" />
        </g>
        {/* Cooking handi pot */}
        <path d="M48 60h84v9c0 11-9 18-20 18H68c-11 0-20-7-20-18Z" fill="#24211f" />
        <rect x="44" y="57" width="92" height="7" rx="3.5" fill="#3a3531" />
        {/* Handles */}
        <rect x="37" y="65" width="11" height="5" rx="2.5" fill="#d84f00" />
        <rect x="132" y="65" width="11" height="5" rx="2.5" fill="#d84f00" />
        {/* Pot band */}
        <rect x="58" y="72" width="64" height="5" rx="2.5" fill="#d84f00" />
      </svg>
      <div className="oj-prep-bar" role="presentation">
        <span className="oj-prep-bar-fill" />
      </div>
    </div>
  );
}

function DeliveryScene() {
  return (
    <div className="oj-art oj-art-delivery" aria-hidden="true">
      <svg viewBox="0 0 280 110" className="oj-svg oj-svg-wide" role="presentation">
        {/* Route track */}
        <path
          d="M28 84 H252"
          fill="none"
          stroke="#e8d6c4"
          strokeWidth="5"
          strokeLinecap="round"
        />
        <path
          d="M28 84 C88 84, 112 64, 168 64 C205 64, 224 84, 252 84"
          fill="none"
          stroke="#eedfcf"
          strokeWidth="4"
          strokeLinecap="round"
          strokeDasharray="6 6"
        />
        <path
          d="M28 84 C88 84, 112 64, 168 64 C205 64, 224 84, 252 84"
          fill="none"
          stroke="#d84f00"
          strokeWidth="4"
          strokeLinecap="round"
          pathLength="100"
          className="oj-route-draw"
        />
        {/* Origin restaurant pin */}
        <circle cx="28" cy="84" r="7" fill="#24211f" />
        <circle cx="28" cy="84" r="3" fill="#fff" />
        {/* Destination pulsing pin */}
        <g transform="translate(252, 84)">
          <circle cx="0" cy="0" r="14" fill="#ffeadb" className="oj-dest-pulse" />
          <path d="M0-24c-7 0-12 5.4-12 12 0 8.5 12 16 12 16s12-7.5 12-16c0-6.6-5-12-12-12Z" fill="#d84f00" />
          <circle cx="0" cy="-12" r="4.5" fill="#fff" />
        </g>
        {/* Animated delivery scooter + rider + bouncing insulated bag */}
        <g className="oj-scooter">
          <g className="oj-scooter-bob">
            {/* Speed lines */}
            <line x1="-22" y1="-16" x2="-8" y2="-16" stroke="#d8a27c" strokeWidth="2.5" strokeLinecap="round" className="oj-wind" />
            <line x1="-18" y1="-9" x2="-6" y2="-9" stroke="#e8d6c4" strokeWidth="2.5" strokeLinecap="round" className="oj-wind" />
            {/* Delivery bag */}
            <g className="oj-bag">
              <rect x="-18" y="-33" width="20" height="17" rx="4" fill="#d84f00" />
              <rect x="-18" y="-27" width="20" height="3" fill="#fff" />
            </g>
            {/* Scooter body */}
            <path d="M-12 -10h28c5 0 10-4 12-10h5l-4 18H-14Z" fill="#24211f" />
            <rect x="20" y="-28" width="4" height="14" rx="2" fill="#24211f" transform="rotate(-14 22 -21)" />
            {/* Rider torso & helmet */}
            <rect x="3" y="-27" width="10" height="15" rx="4" fill="#3a3531" />
            <circle cx="10" cy="-34" r="6.5" fill="#d84f00" />
            <rect x="10" y="-36" width="6" height="4" rx="1.5" fill="#24211f" />
            {/* Wheels */}
            <circle cx="-6" cy="0" r="8" fill="#24211f" />
            <circle cx="-6" cy="0" r="3.5" fill="#ffeadb" />
            <circle cx="22" cy="0" r="8" fill="#24211f" />
            <circle cx="22" cy="0" r="3.5" fill="#ffeadb" />
          </g>
        </g>
      </svg>
    </div>
  );
}

function DeliveredScene() {
  return (
    <div className="oj-art oj-art-delivered" aria-hidden="true">
      <div className="oj-sparks oj-sparks-green">
        {SPARKS.map((deg) => (
          <span
            key={deg}
            className="oj-spark"
            style={{ ["--spark-angle" as string]: `${deg}deg` }}
          />
        ))}
      </div>
      <svg viewBox="0 0 180 110" className="oj-svg" role="presentation">
        {/* Doorstep mat */}
        <rect x="36" y="88" width="108" height="10" rx="5" fill="#e8d6c4" />
        {/* Delivered package box / revealed meal bowl */}
        <g className="oj-package-land">
          <rect x="54" y="54" width="72" height="36" rx="8" fill="#fff" stroke="#cce7d7" strokeWidth="2.5" />
          <rect x="54" y="66" width="72" height="6" fill="#ffeadb" />
          {/* Warm meal bowl rising slightly inside */}
          <g className="oj-meal-reveal">
            <path d="M68 54a22 22 0 0 1 44 0Z" fill="#d84f00" />
            <rect x="64" y="52" width="52" height="5" rx="2.5" fill="#24211f" />
          </g>
        </g>
        {/* Success checkmark badge */}
        <g className="oj-ring-badge" transform="translate(128, 30)">
          <circle cx="0" cy="0" r="19" fill="#fff" stroke="#cce7d7" strokeWidth="2" />
          <circle
            cx="0"
            cy="0"
            r="16"
            fill="#e9f6ee"
            stroke="#1f6f43"
            strokeWidth="3"
            strokeLinecap="round"
            pathLength="100"
            className="oj-draw-ring"
          />
          <path
            d="M-7 0.5l4.5 4.5 9.5-9.5"
            fill="none"
            stroke="#1f6f43"
            strokeWidth="3"
            strokeLinecap="round"
            strokeLinejoin="round"
            pathLength="100"
            className="oj-draw-check"
          />
        </g>
      </svg>
    </div>
  );
}

function CancelledScene() {
  return (
    <div className="oj-art oj-art-cancelled" aria-hidden="true">
      <svg viewBox="0 0 120 90" className="oj-svg oj-svg-sm" role="presentation">
        <circle cx="60" cy="45" r="28" fill="#fff" stroke="#efcaca" strokeWidth="2.5" />
        <path
          d="M49 34l22 22M71 34L49 56"
          fill="none"
          stroke="#a31515"
          strokeWidth="4"
          strokeLinecap="round"
        />
      </svg>
    </div>
  );
}

export function OrderJourney({ orderId, status, restaurant, etaMinutes }: OrderJourneyProps) {
  // Determine whether this exact (orderId, status) should play its one-shot celebration.
  const [freshKey, setFreshKey] = useState<string>(() =>
    hasSeenStatus(orderId, status) ? "" : `${orderId}:${status}`,
  );

  useEffect(() => {
    const key = `${orderId}:${status}`;
    if (!hasSeenStatus(orderId, status)) {
      setFreshKey(key);
      // Mark seen shortly after mount so refreshes / tab switches never replay celebrations.
      const t = window.setTimeout(() => markStatusSeen(orderId, status), 120);
      return () => window.clearTimeout(t);
    }
    setFreshKey("");
  }, [orderId, status]);

  const isFresh = freshKey === `${orderId}:${status}`;
  const isCancelled = status === "CANCELLED";
  const stepIdx = journeyStepIndex(status);
  const copy = journeyCopy(status, restaurant);
  const progressPct = stepIdx < 0 ? 0 : Math.round((stepIdx / (ORDER_FLOW.length - 1)) * 100);

  return (
    <section
      key={`${orderId}:${status}`}
      className={`oj-stage oj-status-${status.toLowerCase()} ${isFresh ? "oj-fresh" : "oj-settled"}`}
      aria-label={`Order status: ${copy.title}`}
    >
      <div className="oj-scene-grid">
        <div className="oj-visual">
          {status === "PLACED" && <PlacedScene accepted={false} />}
          {status === "ACCEPTED" && <PlacedScene accepted />}
          {status === "PREPARING" && <PreparingScene />}
          {status === "OUT_FOR_DELIVERY" && <DeliveryScene />}
          {status === "DELIVERED" && <DeliveredScene />}
          {isCancelled && <CancelledScene />}
        </div>

        <div className="oj-copy" aria-live="polite">
          <span className={`status-tag ${status === "DELIVERED" ? "open" : isCancelled ? "closed" : "active-order"}`}>
            {status.replaceAll("_", " ").toLowerCase()}
          </span>
          <h3>{copy.title}</h3>
          <p>{copy.subtitle}</p>
          {!isCancelled && status !== "DELIVERED" && etaMinutes != null && (
            <small className="oj-eta">Estimated arrival: {etaMinutes} min</small>
          )}
        </div>
      </div>

      {!isCancelled && (
        <div className="oj-steps" aria-label={`Progress: ${copy.title}`}>
          <div className="oj-steps-rail">
            <div
              className={status === "DELIVERED" ? "oj-steps-fill done" : "oj-steps-fill"}
              style={{ width: `${progressPct}%` }}
            />
          </div>
          <ol className="oj-steps-list">
            {ORDER_FLOW.map((step, i) => {
              const reached = i <= stepIdx;
              const current = i === stepIdx;
              return (
                <li
                  key={step}
                  className={`oj-step ${reached ? "reached" : ""} ${current ? "current" : ""}`}
                  aria-current={current ? "step" : undefined}
                >
                  <span className="oj-dot" aria-hidden="true" />
                  <small>{step.replaceAll("_", " ").toLowerCase()}</small>
                </li>
              );
            })}
          </ol>
        </div>
      )}
    </section>
  );
}
