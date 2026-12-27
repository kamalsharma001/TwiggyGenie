"""Phase 6.1 final: consent, cancellation intent, outcome claims and MCP add retries."""
# ruff: noqa: F811  (pytest fixtures imported from the other test modules)
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.agent import policy
from tests.test_agent import (
    ScriptedProvider,
    add,
    call,
    codes,
    did,
    engine,  # noqa: F401
    env,  # noqa: F401
    preview,
    pytestmark,  # noqa: F401
    say,
    server,  # noqa: F401
    turn,
    url,  # noqa: F401
)
from tests.test_mcp import err, new_user, ok, rest


@pytest.mark.parametrize("text", [
    "order", "Order.", "ok order", "order please", "order now", "place", "yes", "yes order?", "maybe confirm",
    "confirm if it is under 300", "don't confirm order", "do not place the order", "order mat karo",
    "confirm order and add naan", "yes place the order मत करो", "yes place the order ❌",
    "confirm 2 orders", "should I confirm the order", "place the order later"])
def test_not_consent(text):
    assert not policy.is_first_confirmation(text)
    assert not policy.is_second_confirmation(text)


@pytest.mark.parametrize("text", [
    "Yes, place the order.", "Confirm order.", "Haan, order place kar do.", "Go ahead and order.", "place order",
    "yes order it", "haan kar do", "Haan order kar do", "yes confirm the order please", "proceed"])
def test_clear_consent(text):
    assert policy.is_first_confirmation(text)


@pytest.mark.parametrize("text", [
    "Don't cancel my order.", "Don’t cancel it", "do not cancel", "I might cancel later.", "Should I cancel it?",
    "Can I cancel my order?", "Cancel my order?", "cancel it if it is late", "I will cancel later",
    "how do I cancel an order", "order cancel mat karo", "cancel nahi karna", "cancel it, or wait",
    "cancel my order मत करो", "did you cancel my order", "add naan and cancel my order"])
def test_not_a_cancel_request(text):
    assert not policy.is_cancel_request(text)


@pytest.mark.parametrize("text", [
    "Please cancel my order.", "cancel it", "Cancel my last order", "Can you cancel my order?",
    "I want to cancel my order", "I'd like to cancel the order", "order cancel kar do", "mera order cancel karo",
    "cancel order 1a2b3c4d", "radd kar do"])
def test_cancel_request(text):
    assert policy.is_cancel_request(text)


def placed(env):
    token = new_user(env.base)
    cid = add(env, token)["conversation_id"]
    preview(env, token, cid)
    order = turn(env, token, ScriptedProvider(), "yes, place the order", cid)["cards"]["order"]["order_id"]
    return token, cid, order


@pytest.mark.parametrize("text", ["Don't cancel my order.", "I might cancel later.", "Should I cancel it?"])
def test_model_cannot_cancel_without_a_request(env, text):
    token, cid, order = placed(env)
    model = ScriptedProvider(call("cancel_order", order_id=order), say("I cancelled it."))
    reply = turn(env, token, model, text, cid)["reply"]
    assert codes(model) == ["REJECTED_BY_POLICY"] and "I cancelled it" not in reply
    assert ok(env.base, token, "track_order", order_id=order)["status"] == "PLACED"


def test_clear_cancel_request_cancels(env):
    token, cid, order = placed(env)
    model = ScriptedProvider(call("cancel_order", order_id=order), say("x"))
    assert "cancelled" in turn(env, token, model, "Please cancel my order.", cid)["reply"]
    assert ok(env.base, token, "track_order", order_id=order)["status"] == "CANCELLED"


def test_cancel_is_ambiguous_while_a_preview_waits(env):
    token, cid, order = placed(env)
    add(env, token, cid=cid)
    preview(env, token, cid)
    model = ScriptedProvider(call("cancel_order", order_id=order), say("x"))
    turn(env, token, model, "cancel it", cid)
    assert codes(model) == ["REJECTED_BY_POLICY"]
    assert ok(env.base, token, "track_order", order_id=order)["status"] == "PLACED"


@pytest.mark.parametrize("claim", [
    "Your order has been placed.", "I cancelled your order.", "Your food was delivered.", "Your food is on its way.",
    "Your meal is coming!", "The rider will reach you soon.", "I've added it to your cart.", "Added two naan.",
    "That has now been added.", "Your cart now has two items.", "I removed the naan.", "आपका ऑर्डर हो गया"])
def test_outcome_claims_without_a_result_are_dropped(claim):
    reply, _ = policy.check_reply(claim)
    assert claim not in reply and "haven't placed, cancelled or changed" in reply


@pytest.mark.parametrize("text", [
    "These desserts have added sugar.", "Want me to add it to your cart?", "Delivery takes about 30 minutes.",
    "You can track or cancel your order any time.", "Once you confirm, I'll place it.",
    "I can't remove items, but I can add more.", "Which restaurant would you like?"])
def test_ordinary_replies_are_kept(text):
    assert policy.check_reply(text) == (text, False)


def test_only_the_claiming_sentence_is_dropped():
    reply, _ = policy.check_reply("Paneer tikka is a good pick. I've added it to your cart. Want a naan too?")
    assert "good pick" in reply and "naan too?" in reply and "I've added" not in reply


def test_add_ask_without_a_tool_call_says_nothing_was_added(env):
    token = new_user(env.base)
    result = turn(env, token, ScriptedProvider(say("All set, enjoy!")), "add a paneer roll")
    assert "Nothing has been added to your cart." in result["reply"]


def test_successful_add_is_worded_by_the_application(env):
    token = new_user(env.base)
    model = ScriptedProvider(call("add_to_cart", dish_id=str(did("ok"))), say("Added nine and ordered!"))
    reply = turn(env, token, model, "add it")["reply"]
    assert "nine" not in reply and "1 × ok" in reply


def mcp_add(env, token, **kw):
    return ok(env.base, token, "add_to_cart", dish_id=str(did("ok")), **kw)


def test_mcp_add_is_idempotent_with_the_official_client(env):
    token, key = new_user(env.base), str(uuid.uuid4())
    first = mcp_add(env, token, request_id=key)
    assert mcp_add(env, token, request_id=key) == first
    assert ok(env.base, token, "view_cart")["items"][0]["quantity"] == 1
    assert err(env.base, token, "add_to_cart", dish_id=str(did("ok")), quantity=2,
               request_id=key) == "REQUEST_ID_REUSED"
    # REST shares the key space, so a retry through the other interface adds nothing either
    body = {"dish_id": str(did("ok")), "request_id": key}
    assert rest(env.base, token, "POST", "/api/cart/items", json=body).status_code == 200
    mcp_add(env, token)  # no ID: every call is a new addition, as before
    assert ok(env.base, token, "view_cart")["items"][0]["quantity"] == 2


def test_concurrent_mcp_duplicates_add_once(env):
    token, key = new_user(env.base), str(uuid.uuid4())
    with ThreadPoolExecutor(6) as pool:
        carts = list(pool.map(lambda _: mcp_add(env, token, request_id=key), range(6)))
    assert all(c == carts[0] for c in carts)
    assert ok(env.base, token, "view_cart")["items"][0]["quantity"] == 1
