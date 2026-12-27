import { ArrowDown, ArrowRight, Loader2, RefreshCw, ShieldCheck, Sparkles, Wallet, WifiOff } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Footer } from "../../components/navigation/Footer";
import { PublicHeader } from "../../components/navigation/PublicHeader";
import { FoodImage } from "../../components/ui/FoodImage";
import { Reveal } from "../../components/ui/Reveal";
import { useBackendWakeup } from "../../hooks/useBackendWakeup";
import { findDemoLocation, loadDemoCity, saveDemoCity, type DemoLocation } from "./demoLocations";
import { LandingGenie } from "./LandingGenie";

const HERO_SLIDES = [
  {
    src: "/images/dishes/veg-biryani.webp",
    label: "Veg Biryani",
    alt: "Aromatic vegetable biryani with saffron rice and raita in a copper handi",
  },
  {
    src: "/images/dishes/paneer-tikka.webp",
    label: "Paneer Tikka",
    alt: "Char-grilled paneer tikka skewers with peppers and mint chutney",
  },
  {
    src: "/images/dishes/masala-dosa.webp",
    label: "Masala Dosa",
    alt: "Crisp golden masala dosa served with fresh chutneys and sambar",
  },
  {
    src: "/images/dishes/veg-thali.webp",
    label: "Vegetarian Thali",
    alt: "Traditional vegetarian thali with dal makhani, paneer curry, sabzi, rice, and rotis",
  },
] as const;

const HERO_ROTATE_MS = 4000;

const STORY_BEATS = [
  {
    num: "01",
    title: "Ask naturally, skip the filters.",
    body: "Describe what you feel like eating, a budget, or a delivery window. Genie searches live menus across six Indian cities in seconds.",
    image: "/images/dishes/paneer-butter-masala.webp",
    alt: "Paneer Butter Masala with warm naan",
    note: "Natural language discovery",
    Icon: Sparkles,
  },
  {
    num: "02",
    title: "Guardrails stay server-side.",
    body: "Diet rules, allergens, unknown ingredients, and budget caps are enforced by the backend before anything enters your cart.",
    image: "/images/dishes/grilled-chicken-bowl.webp",
    alt: "Grilled chicken bowl with fresh greens",
    note: "Strict allergen & budget checks",
    Icon: Wallet,
  },
  {
    num: "03",
    title: "Nothing places until you confirm.",
    body: "Every preview locks prices, fees, and ETA. Orders above ₹2,000 require a second, separate approval message.",
    image: "/images/dishes/masala-dosa.webp",
    alt: "Crisp Masala Dosa with chutneys",
    note: "Two-step confirmation safety",
    Icon: ShieldCheck,
  },
] as const;

const CURATED_CUISINES = [
  { name: "South Indian", sample: "Masala Dosa" },
  { name: "North Indian", sample: "Paneer Butter Masala" },
  { name: "Biryani", sample: "Hyderabadi Chicken Biryani" },
  { name: "Chinese", sample: "Veg Hakka Noodles" },
] as const;

interface LandingProps {
  isAuthenticated?: boolean;
  onLogout?: () => void;
}

export default function Landing({ isAuthenticated = false, onLogout }: LandingProps) {
  const { status: backendStatus, retry: retryBackend } = useBackendWakeup();
  const [location, setLocation] = useState<DemoLocation | null>(loadDemoCity);
  const [heroProgress, setHeroProgress] = useState(0);
  const [heroIndex, setHeroIndex] = useState(0);
  const [activeBeat, setActiveBeat] = useState(0);
  const [stripShift, setStripShift] = useState(0);

  const heroTrackRef = useRef<HTMLDivElement>(null);
  const beatRefs = useRef<(HTMLElement | null)[]>([]);
  const stripRef = useRef<HTMLElement>(null);

  // Preload all hero images on mount to prevent blank frames during crossfades.
  useEffect(() => {
    HERO_SLIDES.forEach((slide) => {
      const img = new Image();
      img.decoding = "async";
      img.src = slide.src;
    });
  }, []);

  // Rotate hero slides every 4 seconds (respects prefers-reduced-motion; resets when user selects a slide).
  useEffect(() => {
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (reduced) return;
    const timer = window.setInterval(() => {
      setHeroIndex((idx) => (idx + 1) % HERO_SLIDES.length);
    }, HERO_ROTATE_MS);
    return () => window.clearInterval(timer);
  }, [heroIndex]);

  function handleLocationChange(city: string) {
    const next = findDemoLocation(city);
    saveDemoCity(next ? next.city : null);
    setLocation(next);
  }

  // Scroll-zoom hero + layered parallax (disabled cleanly under prefers-reduced-motion).
  useEffect(() => {
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (reduced) return;
    let raf = 0;
    const update = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        const track = heroTrackRef.current;
        if (track) {
          const rect = track.getBoundingClientRect();
          const span = Math.max(1, track.offsetHeight - window.innerHeight);
          const p = Math.min(1, Math.max(0, -rect.top / span));
          setHeroProgress(p);
        }
        const strip = stripRef.current;
        if (strip) {
          const r = strip.getBoundingClientRect();
          const mid = (r.top + r.height / 2 - window.innerHeight / 2) / window.innerHeight;
          setStripShift(Math.max(-22, Math.min(22, mid * 28)));
        }
      });
    };
    update();
    window.addEventListener("scroll", update, { passive: true });
    window.addEventListener("resize", update, { passive: true });
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("scroll", update);
      window.removeEventListener("resize", update);
    };
  }, []);

  // Track which pinned storytelling chapter is in view.
  useEffect(() => {
    if (!("IntersectionObserver" in window)) return;
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            const idx = Number((entry.target as HTMLElement).dataset.beat ?? "0");
            setActiveBeat(idx);
          }
        }
      },
      { rootMargin: "-42% 0px -42% 0px", threshold: 0.01 },
    );
    beatRefs.current.forEach((el) => {
      if (el) observer.observe(el);
    });
    return () => observer.disconnect();
  }, []);

  const heroScale = (1 + heroProgress * 0.16).toFixed(4);
  const heroCopyY = (heroProgress * -42).toFixed(1);
  const heroCopyOpacity = Math.max(0, 1 - heroProgress * 1.18).toFixed(3);
  const heroOverlayOpacity = (0.48 + heroProgress * 0.34).toFixed(3);

  return (
    <div className="pub-shell">
      <PublicHeader
        isAuthenticated={isAuthenticated}
        onLogout={onLogout}
        location={location ?? undefined}
        onLocationChange={handleLocationChange}
      />

      <main>
        {/* 1. Scroll-Zoom Rotating Vegetarian Hero */}
        <div className="cinema-track" ref={heroTrackRef}>
          <section className="cinema-stage" aria-label="Twiggy Genie introduction">
            <div className="cinema-bg-layer" style={{ transform: `scale(${heroScale})` }} aria-hidden>
              {HERO_SLIDES.map((slide, idx) => (
                <img
                  key={slide.src}
                  src={slide.src}
                  alt={idx === heroIndex ? slide.alt : ""}
                  width={1248}
                  height={832}
                  loading="eager"
                  decoding="async"
                  fetchPriority={idx === 0 ? "high" : "low"}
                  className={idx === heroIndex ? "cinema-bg cinema-bg-slide active" : "cinema-bg cinema-bg-slide"}
                />
              ))}
            </div>
            <div className="cinema-scrim" style={{ opacity: heroOverlayOpacity }} aria-hidden />
            <div
              className="pub-wrap cinema-copy"
              style={{
                transform: `translate3d(0, ${heroCopyY}px, 0)`,
                opacity: Number(heroCopyOpacity),
              }}
            >
              <span className="cinema-kicker">Twiggy Genie</span>
              <h1>Food ordering, reimagined as conversation.</h1>
              <p>
                Tell Genie what you want. Real menus, verified rules, and explicit confirmation on every order.
              </p>
              <div className="cinema-actions">
                <a href="#genie" className="button cinema-cta">
                  Ask Genie <ArrowRight size={17} aria-hidden />
                </a>
                <Link to="/discover" className="cinema-link">
                  Browse restaurants
                </Link>
              </div>
              {backendStatus !== "ready" && (
                <div className={`gf-wake-pill gf-wake-hero is-${backendStatus}`} role="status" aria-live="polite">
                  {backendStatus === "offline" ? (
                    <>
                      <WifiOff size={13} aria-hidden />
                      <span>Backend unavailable</span>
                      <button type="button" className="gf-wake-retry" onClick={retryBackend}>
                        <RefreshCw size={12} aria-hidden /> Retry
                      </button>
                    </>
                  ) : (
                    <>
                      <Loader2 size={13} className="spin" aria-hidden />
                      <span>
                        {backendStatus === "slow" ? "Still waking up the kitchen API..." : "Connecting to live menus..."}
                      </span>
                    </>
                  )}
                </div>
              )}
            </div>
            <div className="cinema-slide-controls" aria-label="Featured vegetarian dishes">
              <span className="cinema-slide-label">{HERO_SLIDES[heroIndex].label}</span>
              <div className="cinema-dots" role="tablist" aria-label="Hero dish slides">
                {HERO_SLIDES.map((slide, idx) => (
                  <button
                    key={slide.label}
                    type="button"
                    role="tab"
                    aria-selected={idx === heroIndex}
                    aria-label={`Show ${slide.label}`}
                    className={idx === heroIndex ? "cinema-dot active" : "cinema-dot"}
                    onClick={() => setHeroIndex(idx)}
                  />
                ))}
              </div>
            </div>
            <a href="#story" className="cinema-scroll-cue" aria-label="Scroll to story">
              <ArrowDown size={16} aria-hidden />
            </a>
          </section>
        </div>

        {/* 2. Pinned 3-Beat Storytelling */}
        <section className="story-section" id="story" aria-label="How Twiggy Genie works">
          <div className="pub-wrap story-grid">
            <div className="story-beats">
              {STORY_BEATS.map((beat, idx) => {
                const Icon = beat.Icon;
                return (
                  <article
                    key={beat.num}
                    data-beat={idx}
                    ref={(el) => {
                      beatRefs.current[idx] = el;
                    }}
                    className={activeBeat === idx ? "story-beat active" : "story-beat"}
                  >
                    <span className="story-num">
                      {beat.num} · <Icon size={14} aria-hidden /> {beat.note}
                    </span>
                    <h2>{beat.title}</h2>
                    <p>{beat.body}</p>
                    <div className="story-mobile-media">
                      <img src={beat.image} alt={beat.alt} loading="lazy" />
                    </div>
                  </article>
                );
              })}
            </div>

            <div className="story-pin" aria-hidden>
              <div className="story-frame">
                {STORY_BEATS.map((beat, idx) => (
                  <img
                    key={beat.num}
                    src={beat.image}
                    alt=""
                    className={activeBeat === idx ? "story-img active" : "story-img"}
                  />
                ))}
                <div className="story-caption">
                  <span>{STORY_BEATS[activeBeat].num} / 03</span>
                  <b>{STORY_BEATS[activeBeat].note}</b>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* 3. Primary Interactive Genie Studio */}
        <LandingGenie
          location={location}
          onSelectCity={handleLocationChange}
          isAuthenticated={isAuthenticated}
          backendStatus={backendStatus}
          onRetryBackend={retryBackend}
        />

        {/* 4. Minimal Parallax Cuisine Showcase */}
        <section className="curated-section" ref={stripRef} aria-label="Explore cuisines">
          <div className="pub-wrap">
            <Reveal>
              <div className="curated-head">
                <h2>Explore by cuisine.</h2>
                <Link
                  to={location ? `/discover?city=${encodeURIComponent(location.city)}` : "/discover"}
                  className="gf-recs-link"
                >
                  All eight cuisines <ArrowRight size={15} aria-hidden />
                </Link>
              </div>
            </Reveal>
            <div className="curated-grid">
              {CURATED_CUISINES.map(({ name, sample }, idx) => (
                <Link
                  key={name}
                  to={
                    location
                      ? `/discover?city=${encodeURIComponent(location.city)}&cuisine=${encodeURIComponent(name)}`
                      : `/discover?cuisine=${encodeURIComponent(name)}`
                  }
                  className="curated-card"
                  style={{
                    transform: `translate3d(0, ${(idx % 2 === 0 ? stripShift : -stripShift).toFixed(1)}px, 0)`,
                  }}
                >
                  <FoodImage name={sample} cuisine={name} className="curated-img" alt={name} />
                  <div className="curated-label">
                    <b>{name}</b>
                    <ArrowRight size={14} aria-hidden />
                  </div>
                </Link>
              ))}
            </div>
          </div>
        </section>
      </main>

      <Footer isAuthenticated={isAuthenticated} />
    </div>
  );
}
