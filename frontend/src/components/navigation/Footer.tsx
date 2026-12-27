import { Link } from "react-router-dom";
import { Logo } from "../shared/Logo";
import { useCities } from "../../features/profile/useCities";

export function Footer({ isAuthenticated = false }: { isAuthenticated?: boolean }) {
  const cities = useCities();
  return (
    <footer className="pub-footer">
      <div className="pub-wrap pub-footer-grid">
        <div className="pub-footer-brand">
          <Link to="/" className="pub-logo-link" aria-label="Twiggy Genie Home">
            <Logo />
          </Link>
          <p>Order food through natural conversation with backend-enforced dietary, allergen, budget, and confirmation guardrails.</p>
        </div>
        <div>
          <h3>Product</h3>
          <ul>
            <li><Link to="/">Home</Link></li>
            <li><Link to="/discover">Discover</Link></li>
            <li><a href="/#how-it-works">How It Works</a></li>
          </ul>
        </div>
        <div>
          <h3>Account</h3>
          <ul>
            {isAuthenticated ? (
              <>
                <li><Link to="/chat">AI Ordering</Link></li>
                <li><Link to="/orders">My Orders</Link></li>
                <li><Link to="/preferences">Preferences</Link></li>
              </>
            ) : (
              <>
                <li><Link to="/login">Login</Link></li>
                <li><Link to="/signup">Signup</Link></li>
              </>
            )}
          </ul>
        </div>
        <div>
          <h3>Cities</h3>
          {cities.length > 0 ? (
            <ul>
              {cities.map((c) => (
                <li key={c}><Link to={`/discover?city=${encodeURIComponent(c)}`}>{c}</Link></li>
              ))}
            </ul>
          ) : (
            <p><small>Cities load from the live catalogue API.</small></p>
          )}
        </div>
      </div>
      <div className="pub-wrap pub-footer-bottom">
        <small>Twiggy Genie. Every order requires explicit user confirmation.</small>
      </div>
    </footer>
  );
}
