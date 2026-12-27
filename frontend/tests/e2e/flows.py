"""Interaction tests against a MOCKED API. Needs `vite preview --port 4173`."""
import json, sys
from playwright.sync_api import sync_playwright, expect
R = {"id": "r1", "name": "Sample Kitchen", "city": "Pune", "cuisine": "North Indian", "rating": "4.2", "is_open": True, "from_price_paise": 18000, "eta_minutes": 30}
D = {"id": "d1", "name": "Sample Paneer", "price_paise": 18000, "diet": "veg", "jain_friendly": False, "allergens": [], "prep_minutes": 15, "eligible": True, "block_reason": None}
ME = {"email": "a@b.co", "name": "Test User", "city": "Pune", "diet": "veg", "allergens": [], "address_line": "1 Test Road", "postal_code": None, "budget": 5000}
S = {"qty": 1, "place": [], "status": "PLACED", "cities": []}
def money(): t = 120000 * S["qty"]; return {"subtotal_paise": t, "delivery_fee_paise": 0, "packaging_fee_paise": 0, "tax_paise": 0, "total_paise": t}
def cart(): return {"items": [{"item_id": "i1", "name": "Sample Paneer", "quantity": S["qty"], "unit_price_paise": 120000, "block_reason": None}], **money()}
def api(route):
    q = route.request; url = q.url.split(":8000")[1]; path = url.split("?")[0]
    h = {"access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "*"}
    def send(body, status=200): route.fulfill(status=status, headers=h, content_type="application/json", body=json.dumps(body))
    if q.method == "OPTIONS": return route.fulfill(status=204, headers=h)
    if path == "/api/cities": return send({"cities": ["Pune", "Mumbai"]})
    if path == "/api/dishes":
        found = [] if "query=zzz" in url else [{**D, "restaurant": R}]
        return send({"total": len(found), "items": found})
    if path == "/api/orders" and q.method == "GET":
        cancelled = S["status"] == "CANCELLED"
        shown = cancelled == ("state=past" in url)
        row = {**money(), "order_id": "order-123456", "status": S["status"], "restaurant": "Sample Kitchen", "address": "1 Test Road",
               "placed_at": "2026-01-01T10:00:00Z", "eta_minutes": 30, "can_cancel": not cancelled, "items": [], "events": []}
        return send({"total": int(shown), "items": [row] if shown else []})
    if path == "/api/orders":
        S["place"].append(q.post_data_json); step = S["script"].pop(0)
        if step == "drop": return route.abort()
        if step == "approve": return send({"status": "HIGH_VALUE_APPROVAL_REQUIRED", "approval_id": "ap"})
        if step == "ok": return send({"status": "PLACED", "order_id": "order-123456", "total_paise": 240000})
        return send({"error": {"code": step}}, 409)
    if path == "/api/cart/items/i1": S["qty"] = q.post_data_json["quantity"]; return send(cart())
    if path == "/api/orders/order-123456/cancel": S["status"] = "CANCELLED"; return send({})
    if path == "/api/restaurants": S["cities"].append(url)
    send({"/api/auth/signup": {"access_token": "t"}, "/api/me": ME, "/api/me/profile": ME, "/api/restaurants": {"items": [R]},
          "/api/restaurants/r1/menu": {"restaurant": R, "dishes": [D]}, "/api/cart": cart(),
          "/api/orders/preview": {**money(), "confirmation_id": "cf", "restaurant": "Sample Kitchen", "address": "1 Test Road", "eta_minutes": 30, "applied_budget_paise": 500000, "requires_high_value_approval": True},
          "/api/orders/order-123456": {"order_id": "order-123456", "status": S["status"], "total_paise": 240000, "eta_minutes": 30, "events": []}}.get(path, {}))
errors = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for w, h in [(1366, 800), (820, 1100), (390, 800)]:
        S.update(qty=1, place=[], status="PLACED", cities=[], script=["CONFIRMATION_EXPIRED", "CART_EMPTY", "approve", "drop", "ok"])
        g = b.new_page(viewport={"width": w, "height": h}); g.on("pageerror", lambda e: errors.append(str(e))); g.route("http://localhost:8000/**", api)
        see = lambda t: expect(g.get_by_text(t).first).to_be_visible()
        btn = lambda n: g.get_by_role("button", name=n, exact=True).click()
        nav = lambda n: g.locator("nav").get_by_text(n).click()
        def fits():
            if g.evaluate("document.documentElement.scrollWidth > innerWidth"): errors.append(f"overflow {w} {g.url}")
        g.goto("http://localhost:4173/signup")
        for k, v in [("email", "a@b.co"), ("password", "password1234"), ("name", "Test"), ("address_line", "1 Test Road")]: g.fill(f"input[name={k}]", v)
        btn("Sign up"); see("Featured restaurants"); fits()
        search = g.get_by_label("Search restaurants and dishes"); search.fill("paneer"); see("Matching dishes"); see("No restaurants match")
        search.fill("zzz"); see("No dishes match"); search.fill("")
        g.get_by_label("Browsing restaurants in").select_option("Mumbai"); see("Delivery still uses"); see("Featured restaurants")
        assert any("city=Mumbai" in u for u in S["cities"])
        nav("Cart"); btn("More Sample Paneer"); see("₹2,400")
        btn("Preview order"); see("Check your order"); assert not S["place"], "preview must not place"
        btn("Back to cart"); btn("Preview order"); btn("More Sample Paneer"); expect(g.get_by_text("Check your order")).to_have_count(0)
        btn("Preview order"); btn("Place order"); see("Preview your order again")
        btn("Preview order"); btn("Place order"); see("cart empty")
        btn("Place order"); see("Approve it a second time"); fits()
        btn("Approve this order"); see("couldn't confirm whether the order went through"); btn("Approve this order"); see("placed for")
        assert S["place"][-1] == S["place"][-2] == {"confirmation_id": "cf", "approval_id": "ap"}, S["place"]
        g.get_by_role("link", name="View my orders").click(); see("Order order-12"); g.locator("summary").first.click(); btn("Cancel order"); see("No active orders")
        btn("Past orders"); see("cancelled"); fits()
        nav("Preferences"); btn("Save changes"); see("Changes saved"); fits(); print("pass", w); g.close()
    b.close()
print("errors:", errors); sys.exit(bool(errors))
