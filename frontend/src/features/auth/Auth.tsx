import { Mail, User } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { login, signup } from "../../api";
import { msg } from "../../app/shared";
import { PasswordInput } from "../../components/ui/PasswordInput";
import { ApiError, setToken } from "../../services/client";
import { loadGuestHandoff } from "../landing/demoLocations";
import { useCities } from "../profile/useCities";
import { AuthShowcase } from "./AuthShowcase";

export default function Auth({
  mode,
  onAuth,
}: {
  mode: "login" | "signup" | "forgot";
  onAuth: () => void;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const go = useNavigate();
  const cities = useCities();

  useEffect(() => {
    setError("");
    setBusy(false);
  }, [mode]);

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const f = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>;
    try {
      const r =
        mode === "login"
          ? await login(f.email, f.password)
          : await signup({
              ...f,
              address_line: f.address_line?.trim() || null,
              budget: Number(f.budget),
              allergens: (f.allergens ?? "")
                .split(",")
                .map((a) => a.trim())
                .filter(Boolean),
            });
      setToken(r.access_token);
      onAuth();
      go(loadGuestHandoff() ? "/chat" : "/discover");
    } catch (x) {
      setError(
        mode === "login" && x instanceof ApiError && x.status === 401
          ? "Email or password is incorrect."
          : msg(x),
      );
      setBusy(false);
    }
  }

  return (
    <div className="auth-split">
      <AuthShowcase />

      <main className="auth-right">
        {mode === "forgot" ? (
          <div key="forgot" className="auth-card auth-card-enter">
            <div className="auth-card-head">
              <h2>Reset password</h2>
              <p>Password reset isn’t available yet.</p>
            </div>
            <Link to="/login" className="auth-submit auth-submit-link">
              Back to log in
            </Link>
          </div>
        ) : (
          <form
            key={mode}
            className={mode === "signup" ? "auth-card auth-card-signup auth-card-enter" : "auth-card auth-card-enter"}
            onSubmit={(e) => {
              void submit(e);
            }}
          >
            <div className="auth-card-head">
              <h2>{mode === "login" ? "Welcome back" : "Create your account"}</h2>
              <p>
                {mode === "login"
                  ? "Sign in to your Twiggy Genie account"
                  : "Join Twiggy Genie and let AI handle your cravings"}
              </p>
            </div>

            {mode === "signup" && (
              <div className="auth-field">
                <label htmlFor="auth-name">Full Name</label>
                <div className="auth-input-wrap">
                  <User size={16} aria-hidden className="auth-input-icon" />
                  <input
                    id="auth-name"
                    name="name"
                    type="text"
                    placeholder="Enter your name"
                    autoComplete="name"
                    required
                  />
                </div>
              </div>
            )}

            <div className="auth-field">
              <label htmlFor="auth-email">Email address</label>
              <div className="auth-input-wrap">
                <Mail size={16} aria-hidden className="auth-input-icon" />
                <input
                  id="auth-email"
                  name="email"
                  type="email"
                  placeholder="Enter your email"
                  autoComplete="email"
                  required
                />
              </div>
            </div>

            <div className="auth-field">
              <label htmlFor="password">Password</label>
              <PasswordInput
                min={mode === "signup" ? 10 : 1}
                placeholder={mode === "signup" ? "At least 10 characters" : "Enter your password"}
                variant="auth"
              />
            </div>

            {mode === "signup" && (
              <>
                <div className="auth-row-3">
                  <div className="auth-field">
                    <label htmlFor="auth-city">City</label>
                    <select key={cities.length} id="auth-city" name="city" defaultValue="" required>
                      <option value="" disabled>
                        Select
                      </option>
                      {cities.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="auth-field">
                    <label htmlFor="auth-diet">Diet</label>
                    <select id="auth-diet" name="diet" defaultValue="veg">
                      <option value="veg">Vegetarian</option>
                      <option value="jain">Jain</option>
                      <option value="eggetarian">Eggetarian</option>
                      <option value="nonveg">Non-vegetarian</option>
                    </select>
                  </div>

                  <div className="auth-field">
                    <label htmlFor="auth-budget">Budget (₹)</label>
                    <input
                      id="auth-budget"
                      name="budget"
                      type="number"
                      min={1}
                      defaultValue={500}
                      required
                    />
                  </div>
                </div>

                <details className="auth-extras">
                  <summary>Allergens &amp; delivery address (optional)</summary>
                  <div className="auth-extras-body">
                    <div className="auth-field">
                      <label htmlFor="auth-allergens">Allergens, comma separated</label>
                      <input
                        id="auth-allergens"
                        name="allergens"
                        type="text"
                        placeholder="e.g. peanuts, dairy"
                      />
                    </div>
                    <div className="auth-field">
                      <label htmlFor="auth-address">
                        Delivery address <small>(needed at checkout)</small>
                      </label>
                      <input
                        id="auth-address"
                        name="address_line"
                        type="text"
                        placeholder="House / street / landmark"
                        autoComplete="street-address"
                      />
                    </div>
                  </div>
                </details>
              </>
            )}

            {error && (
              <p className="error auth-error" role="alert">
                {error}
              </p>
            )}

            <button className="auth-submit" disabled={busy}>
              {busy ? "Please wait…" : mode === "login" ? "Log in" : "Sign up"}
            </button>

            <div className="auth-foot">
              {mode === "login" ? (
                <p>
                  New here? <Link to="/signup">Sign up</Link>
                </p>
              ) : (
                <p>
                  Already have an account? <Link to="/login">Log in</Link>
                </p>
              )}
            </div>
          </form>
        )}
      </main>
    </div>
  );
}
