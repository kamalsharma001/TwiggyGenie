import { MapPin, Menu, X } from "lucide-react";
import { useState } from "react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import { DEMO_LOCATIONS, type DemoLocation } from "../../features/landing/demoLocations";
import { Logo } from "../shared/Logo";

interface PublicHeaderProps {
  isAuthenticated?: boolean;
  onLogout?: () => void;
  location?: DemoLocation;
  onLocationChange?: (city: string) => void;
}

export function PublicHeader({
  isAuthenticated = false,
  onLogout,
  location,
  onLocationChange,
}: PublicHeaderProps) {
  const [open, setOpen] = useState(false);
  const go = useNavigate();
  const close = () => setOpen(false);
  const activeCity = location?.city ?? "";

  function handleCity(city: string) {
    if (onLocationChange) {
      onLocationChange(city);
    } else {
      go(`/discover?city=${encodeURIComponent(city)}`);
    }
  }

  return (
    <header className="pub-header">
      <div className="pub-wrap pub-bar">
        <div className="pub-left-group">
          <Link to="/" className="pub-logo-link" onClick={close} aria-label="Twiggy Genie Home">
            <Logo />
          </Link>
          <div className="pub-loc-select" title="Choose a demo delivery location (not your real address)">
            <MapPin size={14} aria-hidden />
            <select
              aria-label="Select city and demo delivery location"
              value={activeCity}
              onChange={(e) => handleCity(e.target.value)}
            >
              <option value="">Choose city</option>
              {DEMO_LOCATIONS.map((l) => (
                <option key={l.city} value={l.city}>
                  {l.label}
                </option>
              ))}
            </select>
            {activeCity && <span className="pub-demo-pill" aria-hidden>Demo</span>}
          </div>
        </div>
        <button
          type="button"
          className="pub-menu-btn"
          aria-expanded={open}
          aria-label={open ? "Close navigation menu" : "Open navigation menu"}
          onClick={() => setOpen((v) => !v)}
        >
          {open ? <X size={20} aria-hidden /> : <Menu size={20} aria-hidden />}
        </button>
        <nav className={open ? "pub-nav open" : "pub-nav"} aria-label="Primary">
          <NavLink to="/discover" onClick={close}>Discover</NavLink>
          <NavLink to="/mood" onClick={close}>Food Mood</NavLink>
          {isAuthenticated ? (
            <>
              <NavLink to="/chat" onClick={close}>Genie</NavLink>
              <NavLink to="/orders" onClick={close}>Orders</NavLink>
              <div className="pub-auth">
                <Link className="button" to="/profile" onClick={close}>Profile</Link>
                {onLogout && (
                  <button
                    type="button"
                    className="button ghost"
                    onClick={() => { close(); onLogout(); }}
                  >
                    Log out
                  </button>
                )}
              </div>
            </>
          ) : (
            <div className="pub-auth">
              <Link className="button ghost" to="/login" onClick={close}>Login</Link>
              <Link className="button" to="/signup" onClick={close}>Sign up</Link>
            </div>
          )}
        </nav>
      </div>
    </header>
  );
}
