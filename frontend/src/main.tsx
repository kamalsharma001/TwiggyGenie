import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Link, Navigate, Route, Routes, useNavigate } from "react-router-dom";
import { request, sessionToken, setToken } from "./services/client";
import { Logo } from "./components/shared/Logo";
import Auth from "./features/auth/Auth";
import Discover from "./features/discover/Discover";
import Landing from "./features/landing/Landing";
import RestaurantPage from "./features/restaurants/Restaurant";
import CartPage from "./features/cart/Cart";
import Orders from "./features/orders/Orders";
import ProfilePage from "./features/profile/Profile";
import { Genie } from "./Genie";
import MealComposer from "./features/meals/MealComposer";
import FoodMoodPage from "./features/mood/FoodMoodPage";
import { Nav } from "./components/navigation/Nav";
import { PublicHeader } from "./components/navigation/PublicHeader";
import { Footer } from "./components/navigation/Footer";
import "./styles/app.css";

function PublicLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="pub-shell">
      <PublicHeader />
      <main className="pub-main pub-wrap">{children}</main>
      <Footer />
    </div>
  );
}

function App() {
  const [session, setSession] = useState(sessionToken); // presence flag, restored for this tab after a reload
  const go = useNavigate();
  const out = () => { setToken(); setSession(undefined); };
  const logout = () => void request("/api/auth/logout", "POST").finally(() => { out(); go("/", { replace: true }); });
  useEffect(() => { window.addEventListener("tg:expired", out); return () => window.removeEventListener("tg:expired", out); });
  const onAuth = () => setSession(sessionToken());
  const isAuthed = Boolean(session);

  return (
    <Routes>
      {/* Landing page is always accessible at /, preserving the login session when authenticated. */}
      <Route path="/" element={<Landing isAuthenticated={isAuthed} onLogout={logout} />} />

      {!isAuthed ? (
        <>
          <Route path="/discover" element={<PublicLayout><Discover publicView /></PublicLayout>} />
          <Route path="/mood" element={<PublicLayout><FoodMoodPage publicView /></PublicLayout>} />
          <Route path="/mood/:moodId" element={<PublicLayout><FoodMoodPage publicView /></PublicLayout>} />
          <Route path="/restaurants/:id" element={<PublicLayout><RestaurantPage publicView /></PublicLayout>} />
          <Route path="/login" element={<Auth mode="login" onAuth={onAuth} />} />
          <Route path="/signup" element={<Auth mode="signup" onAuth={onAuth} />} />
          <Route path="/forgot-password" element={<Auth mode="forgot" onAuth={onAuth} />} />
          <Route path="/chat" element={<Navigate to="/login" replace />} />
          <Route path="/meal-composer" element={<Navigate to="/login" replace />} />
          <Route path="/cart" element={<Navigate to="/login" replace />} />
          <Route path="/orders" element={<Navigate to="/login" replace />} />
          <Route path="/preferences" element={<Navigate to="/login" replace />} />
          <Route path="/profile" element={<Navigate to="/login" replace />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </>
      ) : (
        <Route
          path="*"
          element={
            <div className="shell">
              <Nav onLogout={logout} />
              <main className="app-main">
                <header className="mobilebar">
                  <Link to="/" className="logo-link" aria-label="Twiggy Genie Home">
                    <Logo />
                  </Link>
                </header>
                <div className="page-enter">
                  <Routes>
                    <Route path="/discover" element={<Discover />} />
                    <Route path="/mood" element={<FoodMoodPage />} />
                    <Route path="/mood/:moodId" element={<FoodMoodPage />} />
                    <Route path="/restaurants/:id" element={<RestaurantPage />} />
                    <Route path="/chat" element={<Genie />} />
                    <Route path="/meal-composer" element={<MealComposer />} />
                    <Route path="/cart" element={<CartPage />} />
                    <Route path="/orders" element={<Orders />} />
                    <Route path="/preferences" element={<ProfilePage />} />
                    <Route path="/profile" element={<ProfilePage />} />
                    <Route path="*" element={<Navigate to="/discover" replace />} />
                  </Routes>
                </div>
              </main>
            </div>
          }
        />
      )}
    </Routes>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><BrowserRouter><App /></BrowserRouter></StrictMode>);
