import { MapPin, SlidersHorizontal } from "lucide-react";
import { useState } from "react";
import { request } from "../../services/client";
import type { Profile } from "../../services/types";
import { State, msg, useLoad } from "../../app/shared";
import { Reveal } from "../../components/ui/Reveal";
import { Fields } from "./Fields";

const changed = () => window.dispatchEvent(new Event("tg:profile"));

export default function ProfilePage() {
  const q = useLoad(() => request<Profile>("/api/me"), "me");
  const [note, setNote] = useState("");
  const [where, setWhere] = useState("");

  async function save(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>;
    try {
      q.setData(
        await request<Profile>("/api/me/profile", "PATCH", {
          ...f,
          address_line: f.address_line?.trim() || null,
          budget: Number(f.budget),
          allergens: f.allergens.split(",").map((a) => a.trim()).filter(Boolean),
        }),
      );
      setNote("Changes saved.");
      changed();
    } catch (x) {
      setNote(msg(x));
    }
  }

  // Coordinates come only from the browser, on request. Nothing is estimated from the address text.
  async function point(value: { latitude: number; longitude: number } | { latitude: null; longitude: null }, done: string) {
    try {
      q.setData(await request<Profile>("/api/me/profile", "PATCH", value));
      setWhere(done);
    } catch (x) {
      setWhere(msg(x));
    }
  }

  function locate() {
    if (!navigator.geolocation) { setWhere("This browser can't share a location."); return; }
    setWhere("Waiting for your browser…");
    navigator.geolocation.getCurrentPosition(
      (g) => void point({ latitude: Number(g.coords.latitude.toFixed(4)), longitude: Number(g.coords.longitude.toFixed(4)) }, "Location saved."),
      () => setWhere("Location was not shared, so delivery times can't be estimated."),
      { timeout: 10000 },
    );
  }

  return (<>
    <div className="page-head">
      <h1>Preferences</h1>
      <p><small>Your diet, allergens, and budget are enforced by the backend on every order.</small></p>
    </div>
    <State data={q.data} error={q.error} retry={q.reload} />
    {q.data && (
      <div className="split prefs-grid">
        <Reveal variant="settle">
          <form className="panel" onSubmit={(e) => void save(e)}>
            <div className="side-head">
              <SlidersHorizontal size={17} aria-hidden />
              <h2>Account &amp; dietary defaults</h2>
            </div>
            <p><small>{q.data.email}</small></p>
            <Fields p={q.data} />
            <button className="primary">Save changes</button>
            {note && <p className="feedback-in" role="status">{note}</p>}
          </form>
        </Reveal>
        <Reveal variant="settle" delay={80}>
          <section className="panel">
            <div className="side-head">
              <MapPin size={17} aria-hidden />
              <h2>Delivery location</h2>
            </div>
            <p>
              {q.data.latitude != null
                ? "A location is saved for delivery time estimates."
                : "No location saved, so no delivery time estimate."}
              {" "}Use this only while you are at the delivery address. Changing the address or city clears it.
            </p>
            <div className="land-actions">
              <button type="button" onClick={locate}>Use my current location</button>
              {q.data.latitude != null && (
                <button type="button" onClick={() => void point({ latitude: null, longitude: null }, "Location removed.")}>
                  Remove location
                </button>
              )}
            </div>
            {where && <p className="feedback-in" role="status">{where}</p>}
          </section>
        </Reveal>
      </div>
    )}
  </>);
}
