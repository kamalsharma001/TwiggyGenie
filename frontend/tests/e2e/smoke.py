"""Browser smoke test with a MOCKED API. Run `npm run build && npx vite preview --port 4173`, then this file."""
import json, sys
from playwright.sync_api import sync_playwright
R = {"id": "r1", "name": "Sample Kitchen", "city": "Pune", "cuisine": "North Indian", "rating": "4.2", "is_open": True, "from_price_paise": 18000, "eta_minutes": 30}
D = {"id": "d1", "name": "Sample Paneer", "price_paise": 18000, "diet": "veg", "jain_friendly": False, "allergens": ["dairy"], "prep_minutes": 15, "eligible": True, "block_reason": None}
C = {"items": [{"item_id": "i1", "name": "Sample Paneer", "quantity": 1, "unit_price_paise": 18000, "block_reason": None}], "subtotal_paise": 18000, "delivery_fee_paise": 3000, "packaging_fee_paise": 1000, "tax_paise": 900, "total_paise": 22900}
ME = {"email": "a@b.co", "name": "Test User", "city": "Pune", "diet": "veg", "allergens": [], "address_line": "1 Test Road", "postal_code": None, "budget": 500}
ids, errors = [], []
def api(route):
    req = route.request; path = req.url.split(":8000")[1].split("?")[0]
    cors = {"access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "*"}
    if req.method == "OPTIONS": return route.fulfill(status=204, headers=cors)
    status, body = 200, {"/api/auth/login": {"access_token": "t"}, "/api/me": ME, "/api/restaurants": {"items": [R]}, "/api/restaurants/r1/menu": {"restaurant": R, "dishes": [D]}, "/api/cart": C, "/api/cart/items": C, "/api/cities": {"cities": ["Pune"]}, "/api/dishes": {"total": 0, "items": []}}.get(path, {})
    if path == "/api/genie/chat":
        ids.append(req.post_data_json["request_id"])
        status, body = (500, {}) if len(ids) == 1 else (200, {"conversation_id": "c", "reply": "Here you go.", "phase": "IDLE", "cards": {}, "error": None})
    route.fulfill(status=status, headers=cors, content_type="application/json", body=json.dumps(body))
with sync_playwright() as p:
    b = p.chromium.launch()
    for name, w, h in [("desktop", 1366, 800), ("tablet", 820, 1100), ("mobile", 390, 800)]:
        ids.clear(); g = b.new_page(viewport={"width": w, "height": h}); g.on("pageerror", lambda e: errors.append(str(e)))
        g.route("http://localhost:8000/**", api)
        def shot(s):
            g.wait_for_timeout(300); g.screenshot(path=f"/tmp/{name}-{s}.png")
            if g.evaluate("document.documentElement.scrollWidth > innerWidth"): errors.append(f"overflow {name} {s}")
        g.goto("http://localhost:4173/cart"); g.wait_for_url("**/login"); shot("login")
        g.fill("input[name=email]", "a@b.co"); g.fill("#password", "password123"); g.click("button.primary"); g.wait_for_url("**/discover"); shot("discover")
        g.click("text=Sample Kitchen"); g.click("button:text-is('Add')"); g.wait_for_selector("text=Added Sample Paneer"); shot("menu")
        g.click("nav >> text=Cart"); g.wait_for_selector("text=Preview order"); shot("cart")
        g.click("nav >> text=AI Ordering"); g.fill(".composer input", "dinner"); g.click("text=Send"); g.click("text=Retry"); g.wait_for_selector("text=Here you go."); shot("chat")
        assert len(ids) == 2 and ids[0] == ids[1], ids
        g.click("nav >> text=Preferences"); g.wait_for_selector("text=Save changes"); shot("prefs"); print("pass", name)
    b.close()
print("errors:", errors); sys.exit(bool(errors))
