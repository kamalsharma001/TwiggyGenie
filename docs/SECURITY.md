# Security & Authentication

## 1. Authentication

- **Password hashing:** Argon2id via `argon2-cffi` (`DUMMY_HASH` timing equalisation on unknown users). Login returns a generic `401` for unknown, wrong, or inactive accounts.
- **Access tokens:** HS256 JWT issued with `JWT_SECRET` (minimum 32 bytes; returns `503` if missing/short in dev and refuses startup in production).
- **Required claims:** `sub` (user UUID), `jti` (unique token ID), `iat`, `exp` (`ACCESS_TOKEN_MINUTES`, default `30`), `iss="twiggy-genie"`, `aud="twiggy-genie"`.
- **Verification:** Checked on every REST and `/mcp` request against `users.is_active` and `revoked_tokens`.
- **Logout:** `POST /api/auth/logout` inserts the token's `jti` into `revoked_tokens`.
- **Frontend storage:** Per-tab `sessionStorage` (`tg:token`) — never `localStorage`, never URL query strings. Any `401` with an active token dispatches `tg:expired` and clears session state.
- **Not currently implemented:** OAuth/social sign-in, email-verified password reset, refresh tokens, and signing-key rotation.

---

## 2. Ordering & AI Safety Controls

- **Model cannot place orders:** `place_order` is excluded from the LLM tool allowlist. The application places orders only after explicit affirmative user confirmation following `preview_order`.
- **High-value approval (`> ₹2,000`):** Requires a second separate user message containing `"approve"` and a single-use `approval_id`.
- **Allergen & dietary enforcement:** Server-side in `catalog`/`commerce` services and pre-checked in `exclusions.py`. Under `ALLERGEN_STRICT_MODE=true`, `allergens=NULL` (unknown) and unrecognized labels (`ALLERGEN_LABEL_UNRECOGNIZED`) block addition.
- **Budget & availability:** Computed authoritatively on the backend (`subtotal + delivery + packaging + tax`); closed restaurants and exceeding ETAs are rejected.
- **Prompt injection defense:** Catalogue text is isolated as `untrusted_description`, framed as untrusted data for the model, and escaped by the UI (never rendered as raw HTML).
- **Secrets handling:** Confirmation/approval IDs, bearer tokens, and LLM keys never reach the model or browser logs. Never place server secrets in `VITE_*` variables.
- **Production startup guard:** When `APP_ENV=production`, FastAPI refuses startup if `LLM_PROVIDER=demo`, `LLM_MODEL`/API key is missing, `DATABASE_URL` is empty, `JWT_SECRET` is `< 32` bytes, or `FRONTEND_ORIGIN` is non-HTTPS/localhost.

---

## 3. Rate Limiting & Known Limitations

- Per-client sliding window in `backend/app/api/limit.py` (in-memory per process; resets on restart): `login` 10/min, `signup` 10/min, `eval` 300/min. Behind a proxy, configure `--proxy-headers` and trusted `--forwarded-allow-ips`.
- `/mcp` sessions are in memory (clients re-initialise after restart); no OAuth discovery endpoint, so hosted clients requiring OAuth need a bridge.
- `approval_id` and `max_total_paise` are client-supplied on direct REST/MCP calls; external MCP clients must enforce human consent.
- With `EVAL_MODE=true`, unlimited eval users can be created (must stay `false` in production).
- Signup `409` indicates whether an email is already registered.
- No limit on concurrent SSE order streams per user; each polls PostgreSQL once per second.
