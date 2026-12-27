# Twiggy Genie backend
FastAPI, SQLAlchemy, Alembic, PostgreSQL, the MCP server and the Genie agent. Python 3.12.

Commands run from `backend/` unless noted. Settings come from the repository-root `.env` and
`config/`, and data from `data/`, so keep the backend inside the repository checkout.

## Layout
    app/api        REST routes
    app/agent      Genie orchestration and guardrails
    app/providers  demo, Gemini, Anthropic and OpenAI-compatible adapters
    app/mcp        MCP server (server.py) and the agent's MCP client (client.py)
    app/services   catalogue and commerce rules
    app/models     database models
    app/auth, app/core, app/db   authentication, settings, sessions and seeding
    alembic/       migrations 0001-0007
    evaluation/    runner, grader and result files
    tests/         pytest suite

## Install and run
    python -m venv .venv && . .venv/bin/activate
    pip install -r requirements.txt
    cp ../.env.example ../.env    # set DATABASE_URL and JWT_SECRET
    docker compose -f ../docker-compose.yml up -d db
    alembic upgrade head
    uvicorn app.main:app --reload --port 8000
    python -m app.simulator       # second terminal: advances order statuses

Health: `/health/live`, `/health/ready` (503 if the database is not ready). API & MCP docs: [API_AND_MCP](../docs/API_AND_MCP.md),
architecture & commerce rules: [ARCHITECTURE](../docs/ARCHITECTURE.md).

## Database and data
    alembic upgrade head          # `alembic downgrade base` drops all tables and data
    python -m app.db.seed                                 # imports official dataset, safe to repeat
    python ../scripts/import_official.py --check          # validate only
    python ../scripts/import_official.py                  # import official dataset, safe to repeat

The official competition dataset is the sole application catalogue (`DATA_MODE=official` is the only supported mode). See `../data/official/README.md`.

## Authentication
Set JWT_SECRET (and EVAL_MODE=true for the eval route) in .env, then `alembic upgrade head`.
curl examples: ../docs/API_AND_MCP.md. Security notes: ../docs/SECURITY.md.

## MCP server
URL: `http://localhost:8000/mcp` (Streamable HTTP; `https://<host>/mcp` when deployed). Every request needs
`Authorization: Bearer <token>`; session IDs are not credentials. Get a token:

    curl -X POST http://localhost:8000/api/eval/token -H 'Content-Type: application/json' \
      -d '{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}'      # needs EVAL_MODE=true

Or sign up / log in (../docs/API_AND_MCP.md). Tokens expire (eval 120 min) and logout revokes them.

Tools: `search_restaurants` (city, cuisine, vegetarian_only, max_price_paise, min_rating, max_eta_minutes, sort...),
`get_menu(restaurant_id)`, `add_to_cart(dish_id, quantity, replace_cart?, max_total_paise?)`, `view_cart`,
`preview_order(max_total_paise?)`, `place_order(confirmation_id, approval_id?)`, `track_order(order_id, after?)`,
`cancel_order(order_id)`. Unknown arguments are rejected; there is no user argument. Errors come back with
isError=true and `{"error":{"code":...}}` (codes: ../docs/API_AND_MCP.md). Catalogue text is in `untrusted_description`.

Flow: search -> get_menu -> add_to_cart -> preview_order (show the user everything) -> user says yes ->
place_order(confirmation_id). If it returns HIGH_VALUE_APPROVAL_REQUIRED, tell the user the total, get a second
explicit yes, call place_order again with the returned approval_id. Clients must obtain consent themselves:
the server cannot prove a human approved anything.

Clients (token in an environment variable, not in files you commit):
- MCP Inspector (tested, CLI): `npx @modelcontextprotocol/inspector --cli http://localhost:8000/mcp --transport http --header "Authorization: Bearer $TOKEN" --method tools/list`
  (UI: `npx @modelcontextprotocol/inspector`, choose Streamable HTTP, add the header.)
- Claude Desktop (app itself NOT tested): `claude_desktop_config.json`, via the mcp-remote bridge:
  `{"mcpServers":{"twiggy":{"command":"npx","args":["mcp-remote","http://localhost:8000/mcp","--allow-http","--header","Authorization:${AUTH_HEADER}"],"env":{"AUTH_HEADER":"Bearer <token>"}}}}`
  The bridge command was tested through the Inspector. Claude's built-in connector screen expects OAuth, which this server does not offer.
- Cursor (NOT tested): `.cursor/mcp.json`: `{"mcpServers":{"twiggy":{"url":"http://localhost:8000/mcp","headers":{"Authorization":"Bearer <token>"}}}}`

Troubleshooting: 401 = missing, malformed, expired, revoked or wrong-key token, or deactivated user (the body
never says which). 503 = JWT_SECRET or DATABASE_URL missing. 404 with a session ID = the session ended, never
existed or belongs to another credential: initialise again. Remote clients that insist on OAuth discovery cannot
connect without a bridge.

## Genie agent
Design, state machine and limits: ../docs/ARCHITECTURE.md. The browser talks only to POST /api/genie/chat; the backend holds the
LLM key and calls MCP with the user's token. Without a key `LLM_PROVIDER=demo` runs a rule-based stand-in (not a language
model): you can search, open menus, add dishes, preview and confirm with the buttons. For a real model set
`LLM_PROVIDER=gemini`, `anthropic` or `openai_compatible` in the server environment; none is
**verified with a real model** in this README. `MCP_URL` must be this server's own /mcp URL.

## Evaluation
    export EVAL_DATABASE_URL=postgresql://...        # disposable database
    python -m evaluation.run --providers demo        # rule-based, no key
    python -m evaluation.smoke                       # short real-model check, needs a key
    python -m evaluation.run --providers llm         # full real-model run

A run rewrites `evaluation/results/` and `../reports/evaluation_report.md` (not committed).

## Checks
    ruff check . && mypy
    TEST_DATABASE_URL=postgresql://USER:PASS@127.0.0.1:5432/postgres pytest -q   # role needs CREATEDB
    python e2e.py             # needs a migrated, seeded DATABASE_URL, JWT_SECRET, EVAL_MODE=true

Without `TEST_DATABASE_URL` the PostgreSQL tests are skipped, not passed.
