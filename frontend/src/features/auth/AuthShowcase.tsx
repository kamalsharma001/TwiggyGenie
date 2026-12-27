import { Clock, MessageSquare, ShieldCheck, Sparkles, Zap } from "lucide-react";
import { Link } from "react-router-dom";

const STEPS = [
  { icon: Sparkles, label: "Genie:", detail: "Analyzing menus…" },
  { icon: Clock, label: "Comparing", detail: "delivery times & rules…" },
  { icon: Zap, label: "Optimizing", detail: "checkout & budget…" },
];

export function AuthShowcase() {
  return (
    <aside className="auth-brand" aria-label="Twiggy Genie overview">
      <div className="auth-ambient" aria-hidden>
        <span className="auth-glow auth-glow-1" />
        <span className="auth-glow auth-glow-2" />
      </div>

      <div className="auth-brand-inner">
        <Link to="/" className="auth-logo auth-stagger" aria-label="Twiggy Genie Home">
          <svg
            className="auth-logo-mark"
            xmlns="http://www.w3.org/2000/svg"
            viewBox="0 0 40 40"
            width="38"
            height="38"
            aria-hidden
          >
            <rect width="40" height="40" rx="11" fill="#d84f00" />
            <path
              fill="#ffffff"
              d="M9 22h22a11 9 0 0 1-22 0zM20 6l2 5 5 2-5 2-2 5-2-5-5-2 5-2z"
            />
          </svg>
          <span className="auth-logo-text">
            Twiggy <em>Genie</em>
          </span>
        </Link>

        <div className="auth-copy">
          <span className="auth-eyebrow auth-stagger">AGENTIC FOOD DELIVERY</span>
          <h1 className="auth-headline auth-stagger">Order food with AI</h1>
          <p className="auth-subcopy auth-stagger">
            Tell Genie what you’re craving. Nothing is ordered until you confirm.
          </p>
        </div>

        <div className="auth-stage auth-stagger" aria-label="Sample AI ordering flow">
          <div className="auth-prompt">
            <MessageSquare size={15} aria-hidden className="auth-prompt-icon" />
            <span>
              Genie, find me spicy paneer butter masala and naan nearby under ₹400
            </span>
          </div>

          <div className="auth-stage-grid">
            <div className="auth-steps" aria-label="Agent workflow indicators">
              {STEPS.map(({ icon: Icon, label, detail }, idx) => (
                <div
                  key={label}
                  className="auth-step"
                  style={{ ["--step-i" as string]: idx }}
                >
                  <Icon size={16} aria-hidden className="auth-step-icon" />
                  <div>
                    <b>{label}</b>
                    <span>{detail}</span>
                  </div>
                </div>
              ))}
            </div>

            <div className="auth-agent-core" aria-hidden>
              <div className="auth-orbit">
                <svg viewBox="0 0 96 96" className="auth-orbit-svg">
                  <ellipse
                    cx="48"
                    cy="48"
                    rx="38"
                    ry="16"
                    className="auth-ring auth-ring-a"
                  />
                  <ellipse
                    cx="48"
                    cy="48"
                    rx="38"
                    ry="16"
                    className="auth-ring auth-ring-b"
                  />
                </svg>
                <span className="auth-core-dot">
                  <Sparkles size={16} />
                </span>
              </div>
              <span className="auth-agent-label">Active Agent</span>
              <span className="auth-wave">
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
              </span>
            </div>

            <div className="auth-food-card">
              <div className="auth-food-media">
                <img
                  src="/images/dishes/paneer-butter-masala.webp"
                  alt="Sample dish preview: Paneer Butter Masala"
                  loading="eager"
                />
                <span className="auth-food-pill">Veg · Sample</span>
              </div>
              <div className="auth-food-foot">
                <div>
                  <b>Genie</b>
                  <span>Recommended</span>
                </div>
                <div className="auth-food-eta">
                  <small>Example ETA</small>
                  <b>24 mins</b>
                </div>
              </div>
            </div>
          </div>

          <div className="auth-concierge-pill">
            <ShieldCheck size={14} aria-hidden />
            <span>Your autonomous food concierge</span>
          </div>
        </div>
      </div>
    </aside>
  );
}
