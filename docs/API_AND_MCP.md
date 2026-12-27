# API & MCP Reference

Interactive OpenAPI schema: `/docs` (Swagger UI when FastAPI is running).

---

## 1. REST API

### Auth & Profile

| Route | Auth | Purpose |
| --- | --- | --- |
| `POST /api/auth/signup` | Public (rate-limited) | Creates `User` + `UserProfile`, returns `201` `{ access_token, token_type }`; `409` on duplicate email |
| `POST /api/auth/login` | Public (rate-limited) | Verifies Argon2id password, returns `{ access_token, token_type }`; `401` on invalid/inactive |
| `POST /api/auth/logout` | Bearer JWT | Revokes current token `jti` (`204`) |
| `GET /api/me` | Bearer JWT | Current user profile (incl. `latitude`, `longitude`) |
| `PATCH /api/me/profile` | Bearer JWT | Partial profile update; invalidates pending previews and clears stale coordinates |
| `POST /api/eval/token` | Public (`EVAL_MODE=true` only) | Returns `{"token"}`; `404` when `EVAL_MODE=false` (disabled in production) |

- Passwords: `10–128` chars. Budget: integer rupees (`1–1,000,000`).
- `allergens` is required on signup and eval (`[]` = none declared).
- Allergen synonyms (`backend/app/auth/schemas.py`): `groundnut`/`moongfali` → `peanuts`; `cashew`/`almond`/`walnut`/`pistachio` → `tree_nuts`; `nut(s)` → `peanuts` + `tree_nuts`; `milk`/`lactose`/`paneer`/`ghee`/`whey`/`curd` → `dairy`; `wheat` → `gluten`; `soya`/`tofu` → `soy`; `prawn`/`shrimp`/`crab` → `shellfish`; `til` → `sesame`.

### Catalogue, Cart, Orders & Genie

| Route | Auth | Purpose |
| --- | --- | --- |
| `GET /health/live`, `GET /health/ready` | Public | Liveness & DB-backed readiness (`503` if DB unavailable) |
| `GET /api/cities` | Public | `{ data_mode: "official", cities }` (6 official cities) |
| `GET /api/public/restaurants`, `GET /api/public/restaurants/{id}/menu`, `GET /api/public/dishes` | Public | Read-only city catalogue browsing |
| `GET /api/restaurants`, `GET /api/restaurants/{id}/menu`, `GET /api/dishes` | Bearer JWT | Personalized search/menu with eligibility, allergens, spice & ETA |
| `GET/DELETE /api/cart`, `POST /api/cart/items`, `PATCH/DELETE /api/cart/items/{id}` | Bearer JWT | Single-restaurant cart mutations (supports `request_id` idempotency) |
| `POST /api/orders/preview` | Bearer JWT | Server-side totals & single-use `confirmation_id` |
| `POST /api/orders` | Bearer JWT | Place order with `confirmation_id` (and `approval_id` above `₹2,000`) |
| `GET /api/orders?state=all\|active\|past`, `GET /api/orders/{id}` | Bearer JWT | User orders, line items, and status events |
| `GET /api/orders/{id}/stream` | Bearer JWT | SSE order status stream with `Last-Event-ID` replay |
| `POST /api/orders/{id}/cancel` | Bearer JWT | Cancel order prior to `OUT_FOR_DELIVERY` |
| `POST /api/genie/chat` | Bearer JWT | Conversational turn `{ message, conversation_id?, request_id?, action? }` → `{ conversation_id, turn_id, reply, phase, cards, notices, tool_trace, error }` |
| `GET /api/genie/conversations/{id}` | Bearer JWT | Conversation history, phase, and pending preview summary (no secret IDs); `404` for other users |
| `GET /api/moods`, `GET /api/public/moods/{mood_id}/dishes`, `POST /api/genie/mood` | Public / Bearer | Genie Food Mood discovery |

Genie error codes: `LLM_TIMEOUT`, `LLM_RATE_LIMITED`, `LLM_UNAVAILABLE`, `MCP_UNAVAILABLE`, `INTERRUPTED`, `INTERNAL`, or `null`. Database down returns `503 {"error":{"code":"DATABASE_UNAVAILABLE"}}`.

---

## 2. MCP Server (`/mcp`)

Streamable HTTP endpoint built with the official Python MCP SDK.

- **Auth:** `Authorization: Bearer <JWT>` required on every HTTP request (`McpAuth` checks signature, expiry, `is_active`, and `revoked_tokens`).
- **Session reuse:** `server.run()` reuses the `McpAuth`-verified user UUID (`verified.access_token.subject`), falling back to `authenticate()` if invoked without HTTP middleware.
- **Strict schemas:** Unknown fields rejected (`extra="forbid"`). IDs accept official string IDs (`R001`–`R120`, `D0001`–`D3000`) or UUIDs.
- **Untrusted text:** Restaurant/dish descriptions are returned under `untrusted_description` as data, never instructions.
- **Client timeout:** `backend/app/mcp/client.py` explicitly passes `httpx2.Timeout(timeout)` (`MCP_TIMEOUT`, default `20s`) to prevent `httpx2`'s default `5.0s` SSE read drop.

### Registered Tools

| Tool | Purpose | Exposed to LLM? |
| --- | --- | :---: |
| `search_restaurants` | Unified restaurant + dish search (`query`, `city`, `cuisine`, `vegetarian_only`, `max_price_paise`, `max_eta_minutes`, `sort`) | Yes |
| `get_menu` | Menu retrieval with per-dish eligibility, allergens, spice level, and computed `eta_minutes` | Yes |
| `add_to_cart` | Add/increment dish with strict backend validation, `request_id` idempotency, optional `max_total_paise` | Yes |
| `view_cart` | Authoritative cart items, fees, tax, total, and version | Yes |
| `preview_order` | Server-side order preview and single-use `confirmation_id` | Yes |
| `place_order` | Place order with `confirmation_id` (and `approval_id` above `₹2,000`) | **No** (app-only) |
| `track_order` | Authoritative order status, ETA, and lifecycle events | Yes |
| `cancel_order` | Cancel order prior to `OUT_FOR_DELIVERY` | Yes |

### External MCP Client Examples

```bash
# MCP Inspector (CLI)
npx @modelcontextprotocol/inspector --cli http://localhost:8000/mcp \
  --transport http --header "Authorization: Bearer $TOKEN" --method tools/list
```
