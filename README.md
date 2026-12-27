# Twiggy Genie

AI-powered food ordering platform built with the Model Context Protocol (MCP).

**Live Demo:** [https://twiggy-platform.vercel.app](https://twiggy-platform.vercel.app)  
**GitHub:** [kamalsharma001/TwiggyGenie](https://github.com/kamalsharma001/TwiggyGenie)

---

## Overview

Twiggy Genie lets users discover restaurants, browse menus, build carts, and place food orders through natural conversation or a modern web interface. The platform enforces strict separation between AI reasoning and commerce authority: the LLM interprets requests and selects tools, while FastAPI and PostgreSQL enforce diet, allergen, budget, availability, and confirmation rules. **The model can never directly place an order.**

## Core Capabilities

- Natural-language food discovery across **120 restaurants** and **3,000 dishes** in **6 cities** (Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune).
- Deterministic query routing and session context reuse for instant searches and follow-ups without unnecessary LLM calls.
- Remote **MCP server** (`/mcp`, Streamable HTTP) authenticated per user via Bearer JWT.
- Strict backend enforcement of dietary restrictions, allergens (blocking unknown labels), budgets, and closed restaurants.
- Explicit **order preview and confirmation** workflow, plus a **separate second approval** containing `approve` for orders above **₹2,000**.

## Key Features

| Feature | Description |
| --- | --- |
| Genie AI Assistant | Conversational search, dish selection, cart edits, order preview, and sanitised MCP tool traces |
| Public Discovery | Rotating vegetarian hero, city selection without GPS, cuisine filtering, and live menus |
| Cart & Checkout | Single-restaurant cart, quantity edits, idempotent additions, itemised pricing, and ETA estimates |
| Order Tracking | Animated lifecycle tracking (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) and cancellation |
| Smart Meal Composer | Build balanced multi-person meals within dietary and budget constraints |
| Genie Food Mood | Discover dishes by mood across Comfort, Spicy, Sweet, and Light & Healthy |
| Security & Auth | Argon2id password hashing, HS256 JWT sessions, server-side logout revocation, per-user isolation |
| In-Process Simulator | In-process order status progression backed by Neon PostgreSQL |

## System Architecture

```mermaid
flowchart LR
  User["User / Browser"] --> FE["React 19 + TypeScript + Vite\n(Vercel Hobby)"]
  FE -- "REST + Bearer JWT" --> API["FastAPI + MCP /mcp\n+ In-Process Simulator\n(Render)"]
  MCP["External MCP Client"] -- "Streamable HTTP + JWT" --> API
  API -- "Selective fallback" --> LLM["LLM Provider\n(Gemini / Anthropic / OpenAI-compat)"]
  API --> DB[("PostgreSQL\n(Neon)")]
```

## Technology Stack

| Layer | Technology |
| --- | --- |
| Frontend | React 19, TypeScript, Vite 8, React Router 7, Lucide Icons, Vitest |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2.x, Pydantic v2, Alembic |
| Database | PostgreSQL (`psycopg` 3) — Neon |
| AI & Protocol | Provider-agnostic LLM abstraction, Official Python MCP SDK (Streamable HTTP) |
| Auth & Security | Argon2id (`argon2-cffi`), HS256 JWT (`PyJWT`), server-side token revocation |
| Hosting | Vercel (frontend), Render with Docker (backend, MCP & simulator) |

## Project Structure

```text
twiggy-genie/
├── frontend/              # React + TypeScript + Vite web app + vercel.json
├── backend/               # FastAPI, MCP server, Genie agent, Alembic, tests
├── config/                # Canonical city metadata (cities.official.json)
├── data/official/         # Official dataset (120 restaurants, 3,000 dishes, 40 intents)
├── docs/                  # Architecture, API, MCP, security, testing & deployment guides
├── scripts/               # Dataset import & validation utilities
├── tests/                 # Root repository checks
├── render.yaml            # Render Blueprint (Docker API + MCP + in-process simulator)
├── Dockerfile             # Production backend container (python:3.12.9-slim)
├── .dockerignore          # Excludes secrets, frontend, caches & local files
└── docker-compose.yml     # Optional local PostgreSQL only (not production)
```

## Getting Started

```powershell
# 1. Configure environment
Copy-Item .env.example .env
# Set DATABASE_URL and JWT_SECRET in .env

# 2. Backend & database
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.lock
alembic upgrade head
python -m app.db.seed
uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3. Frontend (new terminal)
cd frontend
Copy-Item .env.example .env.local
npm ci
npm run dev
```

*(For local order progression, either run `python -m app.simulator` or set `ENABLE_IN_PROCESS_SIMULATOR=true`. On Windows, if Application Control blocks `psycopg_binary`, set `$env:PSYCOPG_IMPL='python'` and prepend PostgreSQL 18 `bin` to `PATH`. Optional local Postgres: `docker compose up -d db`.)*

### Verification
- **Backend** (from `backend/`): `ruff check app tests`, `mypy --config-file pyproject.toml app`, `pytest tests/test_mcp_client.py tests/test_discovery_intelligence.py tests/test_query_processor.py tests/test_production_config.py tests/test_in_process_simulator.py -v` (DB suites require isolated `TEST_DATABASE_URL`).
- **Frontend** (from `frontend/`): `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`.

## Environment Variables

See safe templates in [.env.example](.env.example), [backend/.env.example](backend/.env.example), and [frontend/.env.example](frontend/.env.example).

- **Backend (required in production):** `APP_ENV=production`, `DATA_MODE=official`, `DATABASE_URL`, `JWT_SECRET`, `FRONTEND_ORIGIN`, `MCP_URL`, `LLM_PROVIDER` (`gemini` / `anthropic` / `openai_compatible`; `demo` is rejected in production), `LLM_MODEL`, and the matching API key (`GEMINI_API_KEY` or `LLM_API_KEY`).
- **Frontend (required in production):** `VITE_API_BASE_URL` (exact Render HTTPS origin, no trailing slash). Never store secrets in `VITE_*` variables.

## MCP Tools / API Overview

Streamable HTTP endpoint at `/mcp` (Bearer JWT required on every request):

| Tool | Purpose | Exposed to LLM? |
| --- | --- | --- |
| `search_restaurants` | Search open restaurants and matching dishes by city, cuisine, diet, price, and ETA | Yes |
| `get_menu` | Retrieve restaurant menu with eligibility, allergens, spice level, and ETA | Yes |
| `add_to_cart` | Add or increment a dish with strict backend validation and `request_id` idempotency | Yes |
| `view_cart` | Return authoritative cart items, fees, tax, total, and version | Yes |
| `preview_order` | Create server-side order preview and single-use confirmation record | Yes |
| `place_order` | Place order with valid confirmation ID (and `approval_id` above ₹2,000) | **No** (app-only) |
| `track_order` | Fetch authoritative order status, ETA, and lifecycle events | Yes |
| `cancel_order` | Cancel an order before `OUT_FOR_DELIVERY` | Yes |

## Deployment

Configured for cloud deployment (Docker support implemented; live build/runtime verification pending):
- **Frontend:** Vercel (`frontend/vercel.json`, Root Directory `frontend`, set `VITE_API_BASE_URL`).
- **Backend + MCP + In-Process Simulator:** Render Web Service using the root-level `Dockerfile` (`render.yaml`, build context `.`, `ENABLE_IN_PROCESS_SIMULATOR=true`, health check `/health/ready`, `APP_ENV=production`).
- **Database:** Neon PostgreSQL (use the direct connection URL with `?sslmode=require` for `alembic upgrade head` and `python -m app.db.seed`; migrations do not run automatically on container startup).

`docker-compose.yml` is strictly for optional local PostgreSQL development, not production deployment.

*Operational notes:* Render sleeps after ~15 min idle (~30–60s cold start; the landing page wakes it via `GET /health/ready`), the in-process simulator pauses during sleep while Neon preserves pending orders, and in-memory rate limits reset on restart.

## Author

**Kamal Sharma**  
GitHub: [https://github.com/kamalsharma001](https://github.com/kamalsharma001)
