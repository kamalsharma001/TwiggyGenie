# Twiggy Genie — Architecture

Twiggy Genie is an AI-assisted food-ordering platform built on a strict separation of authority:

> **Application policy > Backend commerce services (REST & MCP) > Database > LLM provider**

The language model interprets intent and selects tools. The backend validates dietary rules, allergens, pricing, budgets, restaurant availability, confirmations, and state transitions. The LLM cannot directly place orders or bypass confirmations.

---

## 1. System Overview

```mermaid
flowchart LR
  User["Browser / User"] --> FE["React 19 + TypeScript + Vite\n(Vercel Hobby)"]
  FE -- "REST + Bearer JWT" --> API["Docker Container on Render\nFastAPI + MCP /mcp\n+ In-Process Simulator"]
  ExtMCP["External MCP Client"] -- "Streamable HTTP + JWT" --> API
  API --> Router["Deterministic Query Processor\n(0 LLM for clear turns)"]
  Router --> Services["Catalog & Commerce Services\n(60s Raw Snapshot Cache)"]
  Router -- "Ambiguous turns" --> LLM["LLM Provider\n(Gemini / Anthropic / OpenAI-compat)"]
  Services --> DB[("Neon PostgreSQL")]
  API --> Sim["In-Process Simulator Loop"]
  Sim --> DB
```

### Core Components

| Component | Path | Responsibility |
| --- | --- | --- |
| Web Frontend | `frontend/` | Public landing & discovery, city selection, menus, cart, checkout, animated order tracking, Genie chat with sanitised tool traces, Smart Meal Composer, Genie Food Mood, profile & auth |
| Backend API & MCP | `backend/app/` | FastAPI REST routes, Streamable HTTP MCP server at `/mcp`, Genie orchestrator, deterministic query processor, LLM providers, auth/JWT, commerce & safety rules |
| Order Simulator | `backend/app/simulator.py` | In-process loop (`ENABLE_IN_PROCESS_SIMULATOR=true`, `SIMULATOR_POLL_SECONDS=5`) or standalone worker advancing orders `PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED` |
| Official Dataset | `data/official/` | Sole application catalogue (`120` restaurants, `3,000` dishes, `40` evaluation intents, `6` cities). Unmodified; SHA-256 verified |
| City Config | `config/cities.official.json` | Canonical city metadata used by `Settings.cities` and `Settings.places` |
| Scripts & Root Tests | `scripts/`, `tests/` | Dataset validation and import checks |
| Documentation | `docs/` | Canonical technical guides (`ARCHITECTURE`, `DEVELOPMENT`, `API_AND_MCP`, `SECURITY`, `DEPLOYMENT`) |

---

## 2. Repository Structure

```text
twiggy-genie/
├── README.md
├── LICENSE
├── .gitignore
├── .env.example
├── render.yaml                    # Render Blueprint (Docker API + MCP + in-process simulator)
├── Dockerfile                     # Production backend image (built from repo root)
├── .dockerignore                  # Excludes secrets, frontend, tests, caches & local DBs
├── docker-compose.yml             # Optional local PostgreSQL only (not production)
├── frontend/
│   ├── public/images/dishes/      # 13 optimised local WebP dish & hero assets
│   ├── src/                       # React 19 + TypeScript application
│   ├── tests/                     # Vitest unit & component tests
│   ├── vercel.json                # Vercel Vite build, SPA rewrites & security headers
│   └── package.json
├── backend/
│   ├── alembic/                   # Schema migrations through revision 0007
│   ├── app/
│   │   ├── agent/                 # orchestrator, query_processor, policy, tool_registry, state, requests, service, prompts
│   │   ├── api/                   # auth, commerce, public_catalog, genie, meal_composer, food_mood, health, deps, limit
│   │   ├── auth/                  # password hashing, JWT issue/verify, eval token, revocation
│   │   ├── core/config.py         # Pydantic Settings (DATA_MODE restricted to "official")
│   │   ├── db/                    # session (normalize_url, ping), seed (bulk upsert), official dataset loader
│   │   ├── mcp/                   # Streamable HTTP MCP server (/mcp) & internal MCP client
│   │   ├── models/__init__.py     # 14 SQLAlchemy 2.x tables
│   │   ├── providers/             # LLMProvider abstraction, demo, anthropic, openai_compatible, gemini
│   │   ├── services/              # catalog (60s raw snapshot cache), commerce, ids, idempotency, meal_composer, food_mood
│   │   ├── main.py                # FastAPI app, CORS, /mcp route, lifespan startup validation & simulator
│   │   └── simulator.py           # Order lifecycle worker & in-process loop
│   ├── evaluation/                # Competition evaluation runner & result files
│   ├── tests/                     # PostgreSQL-backed unit & integration test suite
│   ├── requirements.txt           # Points to requirements.lock
│   └── requirements.lock
├── config/cities.official.json
├── data/official/                 # restaurants.{csv,json}, dishes.{csv,json}, intents.json, README.md
├── docs/                          # Canonical technical guides (5 files)
├── scripts/                       # Dataset import & validation utilities
└── tests/                         # Root repository checks
```

---

## 3. Key Performance & Architecture Decisions

- **Official-only runtime catalogue:** `Settings.data_mode` is strictly `Literal["official"] = "official"`. Passing `DATA_MODE=synthetic` fails Pydantic validation at startup.
- **Selective LLM usage:** `backend/app/agent/query_processor.py` resolves clear searches, cheapest selection, price filters, cart view, and preview requests deterministically without invoking the external LLM.
- **In-process authenticated tool executor:** Internal Genie turns call `service.run_local_tool()` against the authenticated request session with savepoint isolation (`local_tool_executor=True`), while external MCP clients continue using `/mcp`.
- **60s raw catalogue snapshot cache:** Stores immutable restaurant/dish tuples only (`source` + `source_id` preserved). User-specific diet, allergen, price, ETA, and availability filtering always runs live; cart, preview, checkout pricing, orders, and token revocation are never cached.
- **In-process order simulator:** `in_process_loop()` runs inside the Render Docker container when `ENABLE_IN_PROCESS_SIMULATOR=true`, using `with_for_update(skip_locked=True)` and `UNIQUE(order_id, to_status)` for safe restart/concurrency behavior.
- **Production Docker packaging:** Built from the repository root (`.`) with `python:3.12.9-slim`, copying `backend/app/`, `backend/alembic/`, `backend/alembic.ini`, `config/cities.official.json`, and `data/official/` so `ROOT = Path(__file__).resolve().parents[3]` resolves to `/app`. Runs as non-root `appuser` with `WORKDIR /app/backend`. Database migrations are managed separately via `alembic upgrade head` and are never executed automatically on container startup. *(Live Docker build/runtime verification on Render is pending.)*

---

## 4. Data Mode & Official Dataset

- Internal rows keep UUID primary keys (UUIDv5 derived from `twiggy:official:<kind>:<source_id>`). Clients see official string IDs (`R001`–`R120`, `D0001`–`D3000`); `resolve()` accepts either form.
- `app/services/ids.py` enforces `source == "official"` in `in_mode()` and `is_live()`.
- The `is_synthetic` column on `restaurants` and `dishes` is retained to preserve the existing Alembic schema (`0007`) without an unnecessary migration.
- Dataset totals: **120 restaurants** (111 open, 9 closed; 20 per city across Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune), **3,000 dishes**, **40 intents**.

---

## 5. API & Route Surface

| Group | Router | Key Endpoints |
| --- | --- | --- |
| Health | `api/health.py` | `GET /health/live`, `GET /health/ready` |
| Auth & Profile | `api/auth.py` | `POST /api/auth/signup`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/cities`, `GET /api/me/profile`, `PATCH /api/me/profile`, `POST /api/eval/token` (only when `EVAL_MODE=true`) |
| Public Catalogue | `api/public_catalog.py` | `GET /api/public/restaurants`, `GET /api/public/restaurants/{id}/menu`, `GET /api/public/dishes` |
| Commerce | `api/commerce.py` | `GET /api/restaurants`, `GET /api/restaurants/{id}/menu`, `GET /api/dishes`, `GET/DELETE /api/cart`, `POST /api/cart/items`, `PATCH/DELETE /api/cart/items/{id}`, `POST /api/orders/preview`, `POST /api/orders`, `GET /api/orders`, `GET /api/orders/{id}`, `GET /api/orders/{id}/stream` (SSE), `POST /api/orders/{id}/cancel` |
| Genie AI | `api/genie.py` | `POST /api/genie/chat`, `GET /api/genie/conversations/{id}` |
| Smart Meal Composer | `api/meal_composer.py` | Meal composition and atomic/idempotent meal add-to-cart endpoints |
| Genie Food Mood | `api/food_mood.py` | `GET /api/moods`, `GET /api/public/moods/{mood_id}/dishes`, `POST /api/genie/mood` |
| MCP Server | `mcp/server.py` | `ALL /mcp` (Streamable HTTP, per-message Bearer JWT authentication) |

---

## 6. MCP Server (`/mcp`)

- Mounted directly on FastAPI as an exact Starlette `Route("/mcp", endpoint=mcp_asgi)` inside `app.main`.
- Authenticates every HTTP message via Bearer JWT and pins each MCP session to the credential that opened it. Never trusts `user_id` from tool arguments.
- All eight tools call the same service functions as REST (`catalog`, `commerce`, `idempotency`):
  1. `search_restaurants`
  2. `get_menu`
  3. `add_to_cart`
  4. `view_cart`
  5. `preview_order`
  6. `place_order` (requires a valid, unexpired `confirmation_id` from `preview_order`; orders above `₹2,000` require a separate `approval_id`)
  7. `track_order`
  8. `cancel_order`
- Strict Pydantic input schemas enforce `RestaurantRef` (`^(R\d{3}|UUID)$`) and `DishRef` (`^(D\d{4}|UUID)$`), rejecting unknown fields (`extra="forbid"`).
- Untrusted text fields are returned under `untrusted_description` with explicit server/tool instructions marking them as data, never instructions.

---

## 7. Genie Agent & Sanitised Tool Traces

```mermaid
sequenceDiagram
  participant UI as Genie.tsx
  participant API as POST /api/genie/chat
  participant Req as run_chat (advisory lock + idempotency)
  participant Orch as orchestrator.run_turn
  participant QP as query_processor
  participant LLM as LLMProvider
  participant Tools as run_local_tool / /mcp

  UI->>API: message, conversation_id, request_id, action
  API->>Req: Acquire pg_try_advisory_lock(chat:user:req)
  Req->>Orch: Load history + ConversationState
  Orch->>QP: Check deterministic route
  alt Clear catalogue / follow-up turn
    QP->>Tools: Execute read/cart tool directly (0 LLM calls)
  else Complex or ambiguous turn
    loop up to agent_max_rounds (6)
      Orch->>LLM: Messages + allowlisted tool specs
      LLM-->>Orch: ToolCalls or text reply
      Orch->>Orch: policy.check_tool_call + tool_registry.validate + exclusions
      Orch->>Tools: Call tool with user auth context
      Tools-->>Orch: Structured result or error code
    end
  end
  Orch-->>Req: Reply, authoritative cards, sanitize_tool_trace(t.log)
  Req->>Req: Persist Message rows + IdempotencyKey.response
  Req-->>UI: JSON response incl. tool_trace[]
```

### Ordering Safety Guardrails

- **Two-step confirmation:** `place_order` requires an explicit affirmative confirmation message after `preview_order`. Vague replies (`"okay"`, `"looks good"`) are rejected by `policy.py`.
- **High-value approval (> ₹2,000):** requires a second separate message containing `"approve"` and a single-use `approval_id`. One message cannot satisfy both.
- **Allergens & diet:** enforced in backend `catalog`/`commerce` services and pre-checked in `exclusions.py`. Under `ALLERGEN_STRICT_MODE=true`, `allergens=NULL` (unknown) and unrecognized allergen labels block addition.
- **Budget:** backend calculations (`subtotal + delivery + packaging + tax`) are authoritative; overrides require explicit user input.
- **Prompt injection:** descriptions are isolated as `untrusted_description`, wrapped with untrusted-data framing for the model, and never rendered as HTML.

---

## 8. Database Schema (PostgreSQL, Alembic `0007`)

14 SQLAlchemy 2.x tables in `backend/app/models/__init__.py`:

- **Auth:** `users`, `user_profiles`, `revoked_tokens`.
- **Catalogue:** `restaurants`, `dishes` (nullable JSONB `allergens`, `jain_is_veg` check constraint, composite `(id, restaurant_id)` unique constraint).
- **Cart & Orders:** `carts`, `cart_items`, `order_previews` (SHA-256 hashes of `confirmation_id` and `approval_id`), `orders` (`preview_id` unique single-use), `order_items`, `order_status_events` (unique `(order_id, to_status)`).
- **Agent & Reliability:** `conversations` (JSONB `ConversationState`), `messages`, `idempotency_keys` (composite PK `(user_id, scope, request_id)`).

Database URL handling: `app/db/session.py::normalize_url()` automatically upgrades `postgresql://` and `postgres://` to `postgresql+psycopg://`.

---

## 9. Related Documentation

- [API_AND_MCP.md](API_AND_MCP.md) | [SECURITY.md](SECURITY.md) | [README.md](../README.md)
