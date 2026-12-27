"""Live check: real API and simulator processes over HTTP. Needs a migrated, seeded database."""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8766"
env = os.environ | {"EVAL_MODE": "true", "SIMULATOR_INTERVAL_SECONDS": "2", "SSE_MAX_SECONDS": "3"}

def start(*args):
    return subprocess.Popen([sys.executable, "-m", *args], env=env)

def call(method, path, token=None, body=None, raw=False, headers=None):
    request = urllib.request.Request(BASE + path, method=method, headers={
        "Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {}),
        **(headers or {})}, data=None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(request, timeout=15) as response:
        text = response.read().decode()
    return text if raw else json.loads(text)

def status(token, order):
    return call("GET", f"/api/orders/{order}", token)["status"]

def wait(token, order, wanted):
    for _ in range(60):
        if status(token, order) == wanted:
            return
        time.sleep(0.5)
    raise AssertionError(f"never reached {wanted}")

api = start("uvicorn", "app.main:app", "--port", "8766", "--log-level", "warning")
simulator = None
try:
    for _ in range(50):
        try:
            call("GET", "/health/live")
            break
        except urllib.error.URLError:
            time.sleep(0.2)
    token = call("POST", "/api/eval/token", body={"diet": "veg", "allergens": ["peanuts"],
                                                 "city": "Bengaluru", "budget": 500})["token"]
    assert call("GET", "/api/me", token)["diet"] == "veg"
    place_ = call("GET", "/api/restaurants?sort=price", token)["items"][0]
    menu = call("GET", f"/api/restaurants/{place_['id']}/menu", token)["dishes"]
    dish = min((d for d in menu if d["eligible"]), key=lambda d: d["price_paise"])
    print("search and menu ok:", place_["name"], "/", dish["name"])

    def order():
        call("POST", "/api/cart/items", token, {"dish_id": dish["id"]})
        cart = call("GET", "/api/cart", token)
        shown = call("POST", "/api/orders/preview", token, {})
        placed = call("POST", "/api/orders", token, {"confirmation_id": shown["confirmation_id"]})
        assert cart["total_paise"] == shown["total_paise"] == placed["total_paise"]
        print("placed, total paise", placed["total_paise"])
        return placed["order_id"]

    first = order()
    simulator = start("app.simulator")
    wait(token, first, "ACCEPTED")
    simulator.kill()
    simulator.wait()
    held = status(token, first)
    time.sleep(3)
    assert status(token, first) == held
    seen = call("GET", f"/api/orders/{first}/stream", token, raw=True)  # ends after 3 s
    last = [line[4:] for line in seen.splitlines() if line.startswith("id: ")][-1]
    print("simulator stopped, progress persisted at", held)
    simulator = start("app.simulator")
    wait(token, first, "DELIVERED")
    missed = call("GET", f"/api/orders/{first}/stream", token, raw=True, headers={"Last-Event-ID": last})
    assert "DELIVERED" in missed and f"id: {last}\n" not in missed
    print("restart recovered to DELIVERED; reconnect replayed only missed events")
    second = order()
    assert call("POST", f"/api/orders/{second}/cancel", token)["status"] == "CANCELLED"
    for target in (first, second):
        try:
            call("POST", f"/api/orders/{target}/cancel", token)
            raise AssertionError("cancel should fail")
        except urllib.error.HTTPError as error:
            assert error.code == 409
    time.sleep(3)
    assert status(token, second) == "CANCELLED"
    print("E2E PASSED")
finally:
    for process in (api, simulator):
        if process:
            process.kill()
