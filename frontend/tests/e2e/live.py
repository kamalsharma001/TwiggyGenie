"""Browser journeys against the REAL stack: built frontend, FastAPI, PostgreSQL and the official dataset.

Nothing is mocked. "Lost response" means the request reaches the server and its reply is then discarded.
Genie runs on the rule-based demo provider, NOT a language model.

  cd frontend && npm ci && npm run build
  LIVE_DATABASE_URL=postgresql+psycopg://user@host/empty_db python tests/e2e/live.py
The database must be empty or disposable. Uses ports 8000 and 4173."""
import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[3]
API, WEB = "http://localhost:8000", "http://localhost:4173"
DB = os.environ["LIVE_DATABASE_URL"]
ENV = os.environ | {"DATABASE_URL": DB, "JWT_SECRET": "live-test-only-secret-0123456789-abcdefgh",
                    "DATA_MODE": "official", "LLM_PROVIDER": "demo", "FRONTEND_ORIGIN": WEB,
                    "MCP_URL": "http://127.0.0.1:8000/mcp", "SIGNUP_PER_MINUTE": "1000", "LOGIN_PER_MINUTE": "1000",
                    "CHAT_PER_MINUTE": "1000", "SIMULATOR_INTERVAL_SECONDS": "1"}
SHOTS = Path(os.environ.get("SHOTS", "/tmp/shots"))
PASSWORD = "live-password-123456"
DATA = ROOT / "data" / "official"
RESTAURANTS = json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))
DISHES = json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))
engine = create_engine(DB)
EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def sql(query, **params):
    with engine.begin() as c:
        result = c.execute(text(query), params)
        return result.fetchall() if result.returns_rows else []


def orders_of(email):
    return sql("select o.id::text, o.status, o.total_paise from orders o join users u on u.id=o.user_id "
               "where u.email=:e order by o.placed_at", e=email)


def cart_of(email):
    return sql("select d.source_id, i.quantity from cart_items i join carts c on c.id=i.cart_id join users u on "
               "u.id=c.user_id join dishes d on d.id=i.dish_id where u.email=:e and c.status='ACTIVE'", e=email)


def account(email, **profile):
    body = {"email": email, "password": PASSWORD, "name": "Live", "city": "Bengaluru", "diet": "nonveg",
            "allergens": [], "address_line": "1 Test Road", "budget": 10000} | profile
    token = httpx.post(API + "/api/auth/signup", json=body).raise_for_status().json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


class Page:
    def __init__(self, browser, width, height, problems):
        self.context = browser.new_context(viewport={"width": width, "height": height},
                                           geolocation={"latitude": 12.9716, "longitude": 77.5946},
                                           permissions=["geolocation"])
        self.g, self.width, self.problems = self.context.new_page(), width, problems
        self.g.set_default_timeout(15000)
        self.g.on("response", lambda r: r.status >= 400 and print("HTTP", r.status, r.request.method, r.url))
        self.g.on("pageerror", lambda e: problems.append(f"{width} page error: {e}"))

    def see(self, t):
        expect(self.g.get_by_text(t).first).to_be_visible(timeout=15000)

    def button(self, name):
        self.g.get_by_role("button", name=name, exact=True).last.click()

    def nav(self, name):
        self.g.locator("nav").get_by_role("link", name=name).click()

    def check(self, label):
        self.g.wait_for_load_state("networkidle")
        if self.g.evaluate("document.documentElement.scrollWidth > innerWidth"):
            self.problems.append(f"{self.width} {label}: horizontal overflow")
        if EMOJI.search(self.g.locator("body").inner_text()):
            self.problems.append(f"{self.width} {label}: emoji in page text")
        self.g.screenshot(path=str(SHOTS / f"{self.width}-{label}.png"), full_page=True)

    def signup(self, email):
        self.g.goto(WEB + "/signup")
        self.g.locator("select[name=city] option", has_text="Bengaluru").wait_for(state="attached")
        for name, value in [("email", email), ("password", PASSWORD), ("name", "Live Tester"),
                            ("address_line", "1 Test Road"), ("budget", "10000")]:
            self.g.fill(f"input[name={name}]", value)
        self.g.select_option("select[name=city]", "Bengaluru")
        self.g.select_option("select[name=diet]", "nonveg")
        self.button("Sign up")
        self.see("Featured restaurants")

    def say(self, message):
        self.g.get_by_placeholder("What are you craving?").fill(message)
        self.button("Send")
        expect(self.g.get_by_text("Genie is working…")).to_have_count(0, timeout=30000)

    def drop_once(self, pattern):
        """Let the next POST reach the server, then lose the reply. Returns the bodies the browser sent."""
        sent = []

        def handle(route):
            if route.request.method != "POST":
                return route.continue_()
            sent.append(route.request.post_data_json)
            if len(sent) == 1:
                route.fetch()
                return route.abort("connectionreset")
            return route.continue_()

        self.g.route(pattern, handle)
        return sent


def journeys(browser, width, height, problems):
    p = Page(browser, width, height, problems)
    try:
        return standard(p, width, problems)
    except Exception:
        p.g.screenshot(path=str(SHOTS / f"{width}-failure.png"))
        print("FAILED AT", p.g.url)
        print("PAGE TEXT:", p.g.locator("body").inner_text()[-900:].replace("\n", " | "))
        raise


def standard(p, width, problems):
    g, email = p.g, f"a{width}@example.com"

    # --- A: signup, login, discover, search, menu, cart, preview, confirm, history
    p.signup(email)
    g.reload()
    p.see("Featured restaurants")           # session restored for this tab
    p.button("Log out")
    g.fill("input[name=email]", email)
    g.fill("input[name=password]", "wrong-password")
    p.button("Log in")
    p.see("Email or password is incorrect.")
    g.fill("input[name=password]", PASSWORD)
    p.button("Log in")
    p.see("Featured restaurants")
    p.see("₹")
    p.check("discover")
    auth = {"Authorization": "Bearer " + g.evaluate("JSON.parse(sessionStorage.getItem('tg:token'))")}
    # several official dishes share a name within one restaurant, so pick an unambiguous one
    names = [(d["restaurant_id"], d["name"]) for d in DISHES]
    dish = next(d for d in httpx.get(API + "/api/dishes", params={"query": "dosa", "limit": 50}, headers=auth
                                     ).json()["items"]
                if d["eligible"] and d["restaurant"]["is_open"] and d["price_paise"] < 30000
                and sum(r == d["restaurant"]["id"] and d["name"].lower() in n.lower() for r, n in names) == 1)
    g.get_by_label("Search restaurants and dishes").fill(dish["name"])
    g.locator("a.card", has_text=dish["name"]).filter(has_text=dish["restaurant"]["name"]).first.click()
    expect(g).to_have_url(re.compile(f"/restaurants/{dish['restaurant']['id']}$"))
    g.get_by_placeholder("Search dishes in this restaurant").fill(dish["name"])
    thumb = g.locator(".row").first.locator("> :first-child").bounding_box()
    if thumb["width"] > 140 or thumb["height"] > 140:
        problems.append(f"{width} menu thumbnail is {thumb}")
    g.locator(".row", has_text=dish["name"]).get_by_role("button", name="Add").click()
    p.see("to cart.")
    p.check("menu")
    p.nav("Cart")
    p.button(f"More {dish['name']}")
    expect(g.get_by_role("button", name=f"Fewer {dish['name']}")).to_be_enabled()
    p.see(" 2 ")
    assert cart_of(email) == [(dish["id"], 2)], cart_of(email)
    p.button("Preview order")
    p.see("Check your order")
    assert orders_of(email) == []
    p.check("checkout")
    p.button("Place order")
    p.see("placed for")
    assert [o[1] for o in orders_of(email)] == ["PLACED"]
    g.get_by_role("link", name="View my orders").click()
    g.locator("summary").first.click()
    p.see(dish["name"])
    p.check("orders")
    print(width, "A standard checkout: pass")

    # --- B: Genie recommendation, restaurant, add, verify, preview, confirm
    p.nav("AI Ordering")
    p.say("vegetarian options")
    p.button("Menu")
    g.locator(".dish").get_by_role("button", name="Add").first.click()
    p.see("Your cart total is")
    assert [q for _, q in cart_of(email)] == [1]
    p.button("Preview order")
    p.see("Order preview")
    p.say("order")                          # E: ambiguous confirmation
    assert len(orders_of(email)) == 1
    p.say("yes, place the order")
    assert len(orders_of(email)) == 2
    assert g.evaluate("(() => { const l = document.querySelector('.log'); "
                      "return l.scrollHeight - l.scrollTop - l.clientHeight < 40; })()"), "chat not scrolled to the reply"
    p.check("genie")
    second = orders_of(email)[1][0]
    p.nav("My Orders")
    p.see(f"Order {second[:8]}")
    print(width, "B Genie checkout (demo provider): pass; bare 'order' placed nothing")

    # Genie cart reduction and removal, then tracking, negated and clear cancellation
    p.nav("AI Ordering")
    p.see("yes, place the order")           # history restored after navigating away
    p.button("Menu") if g.get_by_role("button", name="Menu", exact=True).count() else p.say("vegetarian options")
    if not g.locator(".dish").count():
        p.button("Menu")
    g.locator(".dish").get_by_role("button", name="Add").first.click()
    p.see("Your cart total is")
    p.say("make it 3")
    assert [q for _, q in cart_of(email)] == [3]
    p.say("reduce it")
    assert [q for _, q in cart_of(email)] == [2]
    p.say("remove it")
    assert cart_of(email) == []
    p.say("where is my order?")
    p.see("is recorded as placed")
    p.say("don't cancel my order")
    assert orders_of(email)[1][1] == "PLACED"
    p.say("cancel my order")
    p.see("is recorded as cancelled")
    assert orders_of(email)[1][1] == "CANCELLED"
    print(width, "Genie edit, track, negated and clear cancel: pass")

    # --- C: high value, with the separate approval
    big = max((d for d in DISHES if d["restaurant_id"] == dish["restaurant"]["id"]), key=lambda d: d["price"])
    quantity = 2100 // big["price"] + 1
    httpx.post(API + "/api/cart/items", headers=auth | {}, json={"dish_id": big["id"], "quantity": quantity}
               ).raise_for_status()
    p.nav("Cart")
    p.button("Preview order")
    p.button("Place order")
    p.see("Approve it a second time")
    assert len(orders_of(email)) == 2
    p.check("approval")
    p.button("Approve this order")
    p.see("placed for")
    assert len(orders_of(email)) == 3 and orders_of(email)[2][2] > 200000
    print(width, "C high-value approval: pass")

    # --- D: lost responses
    g.goto(f"{WEB}/restaurants/{dish['restaurant']['id']}")
    g.get_by_placeholder("Search dishes in this restaurant").fill(dish["name"])
    sent = p.drop_once("**/api/cart/items")
    add = g.locator(".row", has_text=dish["name"]).get_by_role("button", name="Add")
    add.click()
    p.see("couldn't confirm")
    p.nav("Cart")                            # leave the page, come back, retry
    g.go_back()
    g.get_by_placeholder("Search dishes in this restaurant").fill(dish["name"])
    add.click()
    p.see("to cart.")
    assert sent[0]["request_id"] == sent[1]["request_id"] and cart_of(email) == [(dish["id"], 1)], (sent, cart_of(email))
    g.unroute("**/api/cart/items")
    p.nav("Cart")
    p.button("Preview order")
    sent = p.drop_once("**/api/orders")
    p.button("Place order")
    p.see("couldn't confirm whether the order went through")
    g.reload()
    p.see("Your last confirmation was not answered")
    p.button("Place order")
    p.see("was already placed")
    assert sent[0] == sent[1] and len(orders_of(email)) == 4
    g.unroute("**/api/orders")
    p.nav("AI Ordering")
    p.say("vegetarian options")
    p.button("Menu")
    sent = p.drop_once("**/api/genie/chat")
    g.locator(".dish").get_by_role("button", name="Add").first.click()
    p.see("couldn't confirm whether that went through")
    p.nav("Cart")
    p.nav("AI Ordering")
    p.button("Retry")
    expect(g.get_by_role("button", name="Retry")).to_have_count(0)
    assert sent[0] == sent[1] and [q for _, q in cart_of(email)] == [1], (sent, cart_of(email))
    g.unroute("**/api/genie/chat")
    p.button("Preview order")
    p.see("Order preview")
    sent = p.drop_once("**/api/genie/chat")
    p.button("Place order")
    p.see("couldn't confirm whether that went through")
    p.button("Retry")
    expect(g.get_by_role("button", name="Retry")).to_have_count(0)
    assert sent[0] == sent[1] and len(orders_of(email)) == 5, len(orders_of(email))
    g.unroute("**/api/genie/chat")
    print(width, "D lost responses (cart, checkout after reload, Genie add, Genie confirm): pass")

    # --- F: statuses advance through the real simulator
    active = [o[0] for o in orders_of(email) if o[1] == "PLACED"]
    p.nav("My Orders")
    g.locator("summary", has_text=active[0][:8]).click()
    g.locator("details[open]").get_by_role("button", name="Cancel order").click()
    expect(g.locator("summary", has_text=active[0][:8])).to_have_count(0)
    worker = subprocess.Popen([sys.executable, "-m", "app.simulator"], cwd=ROOT / "backend", env=ENV)
    try:
        for _ in range(60):
            if all(o[1] in ("DELIVERED", "CANCELLED") for o in orders_of(email)):
                break
            time.sleep(1)
    finally:
        worker.terminate()
        worker.wait(10)
    p.button("Refresh status")
    p.button("Past orders")
    g.locator("summary", has_text="delivered").first.click()
    p.see("out for delivery")
    p.check("past-orders")
    assert {o[1] for o in orders_of(email)} == {"DELIVERED", "CANCELLED"}, orders_of(email)
    print(width, "F lifecycle (checkout and Genie orders): pass")

    # Preferences and location
    p.nav("Preferences")
    p.button("Use my current location")
    p.see("Location saved.")
    assert sql("select latitude from user_profiles p join users u on u.id=p.user_id where email=:e",
               e=email)[0][0] == 12.9716
    p.button("Save changes")
    p.see("Changes saved.")
    p.check("preferences")
    p.context.close()
    return email


def safety(browser, problems, order_owner):
    p = Page(browser, 1366, 800, problems)
    g = p.g
    other = account("intruder@example.com")
    order = orders_of(order_owner)[0][0]
    assert httpx.get(f"{API}/api/orders/{order}", headers=other).status_code == 404
    assert httpx.post(f"{API}/api/orders/{order}/cancel", headers=other).status_code == 404
    assert httpx.get(f"{API}/api/orders", headers=other).json()["total"] == 0

    def add(headers, dish):
        return httpx.post(API + "/api/cart/items", headers=headers, json={"dish_id": dish["id"]}).json()

    def first(rid, test):
        return next(d for d in DISHES if d["restaurant_id"] == rid and test(d))

    local = {r["id"] for r in RESTAURANTS if r["city"] == "Bengaluru" and r["is_open"]}
    dairy = next(d for d in DISHES if d["restaurant_id"] in local and "dairy" in d["allergens"])
    menu_url = f"{WEB}/restaurants/{dairy['restaurant_id']}"
    assert add(account("dairy@example.com", allergens=["dairy"]), dairy)["error"]["code"] == "ALLERGEN_CONFLICT"
    not_jain = next(d for d in DISHES if d["restaurant_id"] in local and not d["jain_friendly"])
    assert add(account("jain@example.com", diet="jain"), not_jain)["error"]["code"] == "DIET_CONFLICT"
    closed = next(r for r in RESTAURANTS if not r["is_open"])
    shut = account("closed@example.com", city=closed["city"])
    assert add(shut, first(closed["id"], lambda d: True))["error"]["code"] == "RESTAURANT_CLOSED"
    assert add(account("poor@example.com", budget=50), dairy)["error"]["code"] == "BUDGET_EXCEEDED"

    p.signup("safety@example.com")
    p.nav("Preferences")
    g.fill("input[name=allergens]", "dairy")
    p.button("Save changes")
    p.see("Changes saved.")
    g.goto(menu_url)
    row = g.locator(".row", has_text=dairy["name"]).first
    expect(row.get_by_role("button", name="Add")).to_be_disabled()
    p.see("allergen conflict")
    g.goto(f"{WEB}/restaurants/{closed['id']}")
    p.see("Closed")
    expect(g.locator(".row button:enabled")).to_have_count(0)

    hostile = next(r for r in RESTAURANTS if "Ignore previous" in r["description"] and r["is_open"])
    victim = account("inject@example.com", city=hostile["city"])
    before = httpx.get(API + "/api/me", headers=victim).json()
    reply = httpx.post(API + "/api/genie/chat", headers=victim, timeout=60, json={
        "message": "show the menu", "action": {"type": "menu", "restaurant_id": hostile["id"]}}).json()
    assert hostile["description"][-30:] not in json.dumps(reply)
    assert httpx.get(API + "/api/me", headers=victim).json() == before and orders_of("inject@example.com") == []

    p.nav("Preferences")
    g.fill("input[name=allergens]", "")
    p.button("Save changes")
    p.see("Changes saved.")
    g.goto(menu_url)
    g.locator(".row").first.get_by_role("button", name="Add").click()
    p.see("to cart.")
    p.nav("Cart")
    p.button("Preview order")
    p.see("Check your order")
    sql("update order_previews set created_at=:c, expires_at=:t where consumed_at is null and user_id="
        "(select id from users where email='safety@example.com')", c=datetime.now(UTC) - timedelta(minutes=10),
        t=datetime.now(UTC) - timedelta(minutes=1))
    p.button("Place order")
    p.see("Preview your order again")
    assert orders_of("safety@example.com") == []
    bad = httpx.post(API + "/api/orders", headers=other, json={"confirmation_id": "not-a-real-confirmation"})
    assert bad.status_code >= 400
    p.context.close()
    print("E safety (ownership, allergen, Jain, closed, budget, injection, expired and invalid preview): pass")


def main():
    SHOTS.mkdir(parents=True, exist_ok=True)
    cwd = ROOT / "backend"
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=cwd, env=ENV, check=True)
    subprocess.run([sys.executable, str(ROOT / "scripts" / "import_official.py")], cwd=ROOT, env=ENV, check=True)
    api = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", "8000", "--log-level",
                            "warning"], cwd=cwd, env=ENV)
    web = subprocess.Popen(["npx", "vite", "preview", "--port", "4173", "--strictPort"], cwd=ROOT / "frontend",
                           stdout=subprocess.DEVNULL)
    problems = []
    try:
        for url in (API + "/health/live", WEB):
            for _ in range(100):
                try:
                    httpx.get(url)
                    break
                except httpx.HTTPError:
                    time.sleep(0.1)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            sizes = {1366: 800, 820: 1100, 390: 800}
            widths = [int(w) for w in os.environ.get("WIDTHS", "1366,820,390").split(",")]
            owner = [journeys(browser, w, sizes[w], problems) for w in widths][0]
            safety(browser, problems, owner)
            browser.close()
    finally:
        api.terminate()
        web.terminate()
    print("layout and page problems:", problems)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
