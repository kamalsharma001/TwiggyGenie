# Twiggy Genie frontend
React, TypeScript and Vite. Node 22.

## Install and run
    npm ci
    cp .env.example .env.local    # optional
    npm run dev                   # http://localhost:5173

| Variable | Default | Meaning |
|---|---|---|
| `VITE_API_BASE_URL` | `http://localhost:8000` | Backend address. Public, so no secrets. |

The backend's `FRONTEND_ORIGIN` must match the address the frontend is served from.

## Commands
    npm run lint
    npm run typecheck
    npm test                      # unit tests, next to the code in src/
    npm run build                 # output in dist/
    npx vite preview --port 4173

## Browser tests (Python Playwright with Chromium)
    python tests/e2e/smoke.py     # mocked API, needs the preview server
    python tests/e2e/flows.py     # mocked API, needs the preview server
    LIVE_DATABASE_URL=postgresql+psycopg://USER:PASS@HOST/EMPTY_DB python tests/e2e/live.py

`live.py` starts the real stack (build first; ports 8000 and 4173) and needs the backend requirements.

Screens and endpoints: [API_AND_MCP](../docs/API_AND_MCP.md).
