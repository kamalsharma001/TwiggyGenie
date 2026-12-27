import { useEffect } from "react";
import { Link, NavLink } from "react-router-dom";
import { Compass, Flame, LogOut, MessageCircle, Package, ShoppingCart, SlidersHorizontal } from "lucide-react";
import { Logo } from "../shared/Logo";
import { request } from "../../services/client";
import type { Profile } from "../../services/types";
import { useLoad } from "../../app/shared";

const LINKS = [
  ["/discover", "Discover", Compass],
  ["/mood", "Food Mood", Flame],
  ["/chat", "AI Ordering", MessageCircle],
  ["/cart", "Cart", ShoppingCart],
  ["/orders", "My Orders", Package],
  ["/preferences", "Preferences", SlidersHorizontal],
] as const;

export function Nav({ onLogout }: { onLogout: () => void }) {
  const { data: me, reload } = useLoad(() => request<Profile>("/api/me"), "nav");
  useEffect(() => {
    window.addEventListener("tg:profile", reload);
    return () => window.removeEventListener("tg:profile", reload);
  }, [reload]);

  return (
    <nav className="sidebar" aria-label="Main">
      <Link to="/" className="brand logo-link" aria-label="Twiggy Genie Home">
        <Logo />
      </Link>
      <div className="nav-links">
        {LINKS.map(([to, label, Icon]) => (
          <NavLink key={to} to={to}>
            <Icon size={19} aria-hidden />
            <span>{label}</span>
          </NavLink>
        ))}
      </div>
      <div className="nav-footer">
        {me?.name && (
          <Link to="/preferences" className="me" aria-label="Open preferences">
            <i aria-hidden>{me.name.slice(0, 1).toUpperCase()}</i>
            <span className="me-copy">
              <b>{me.name}</b>
              <small>{me.diet}, {me.city}</small>
            </span>
          </Link>
        )}
        <button type="button" className="logout" onClick={onLogout}>
          <LogOut size={17} aria-hidden />
          <span>Log out</span>
        </button>
      </div>
    </nav>
  );
}
