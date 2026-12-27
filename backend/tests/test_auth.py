import uuid
from concurrent.futures import ThreadPoolExecutor

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.auth.security import issue_token
from app.core.config import Settings, get_settings
from app.main import app
from app.models import Cart, User
from tests.test_database import pytestmark, url  # noqa: F401  (migrated temporary database)

KEY = "test-only-signing-key-0123456789abcdef"
EVAL = {"diet": " VEG ", "allergens": ["Peanut", "moongfali"], "city": "bengaluru", "budget": 500}
SIGNUP = {"email": "A@example.com", "password": "correct horse battery", "name": "Asha",
          "city": "Delhi", "diet": "jain", "allergens": ["Cashew", "kiwi"]}

@pytest.fixture
def settings(url):  # noqa: F811
    return Settings(_env_file=None, database_url=url, jwt_secret=KEY, eval_mode=True)

@pytest.fixture
def client(settings):
    app.dependency_overrides[get_settings] = lambda: settings
    yield TestClient(app)
    app.dependency_overrides.clear()

@pytest.fixture
def db(url):  # noqa: F811
    engine = create_engine(url)
    with Session(engine) as session:
        yield session
    engine.dispose()

def auth(token):
    return {"Authorization": f"Bearer {token}"}

def evaluate(client, **changes):
    response = client.post("/api/eval/token", json=EVAL | changes)
    assert response.status_code == 200 and list(response.json()) == ["token"]
    return response.json()["token"]

def user_id(token):
    return uuid.UUID(jwt.decode(token, options={"verify_signature": False})["sub"])

def test_register_login_profile_logout(client, db):
    assert client.post("/api/auth/signup", json=SIGNUP).status_code == 201
    assert client.post("/api/auth/signup", json=SIGNUP | {"email": "a@EXAMPLE.com"}).status_code == 409
    creds = {"email": "a@example.com", "password": SIGNUP["password"]}
    assert client.post("/api/auth/login", json=creds | {"password": "wrong-password"}).status_code == 401
    assert client.post("/api/auth/login", json=creds | {"email": "no@example.com"}).status_code == 401
    token, second = (client.post("/api/auth/login", json=creds).json()["access_token"] for _ in "ab")
    stored = db.scalar(select(User.password_hash).where(User.email == "a@example.com"))
    assert stored.startswith("$argon2id$") and SIGNUP["password"] not in stored
    assert client.get("/api/me", headers=auth(token)).json()["allergens"] == ["kiwi", "tree_nuts"]
    patch = {"diet": " NonVeg", "allergens": ["milk", "nuts"], "budget": 750}
    assert client.patch("/api/me/profile", json=patch, headers=auth(token)).status_code == 200
    saved = client.get("/api/me", headers=auth(token)).json()
    assert (saved["diet"], saved["budget"], saved["name"]) == ("nonveg", 750, "Asha")
    assert saved["allergens"] == ["dairy", "peanuts", "tree_nuts"]
    for bad in ({"diet": "vegan"}, {"allergens": None}, {"user_id": str(uuid.uuid4())}):
        assert client.patch("/api/me/profile", json=bad, headers=auth(token)).status_code == 422
    assert client.post("/api/auth/logout", headers=auth(token)).status_code == 204
    assert client.get("/api/me", headers=auth(token)).status_code == 401
    assert client.get("/api/me", headers=auth(second)).status_code == 200

@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_eval_diets_and_empty_allergens(client, diet):
    profile = client.get("/api/me", headers=auth(evaluate(client, diet=diet, allergens=[]))).json()
    assert (profile["diet"], profile["allergens"], profile["city"]) == (diet, [], "Bengaluru")

@pytest.mark.parametrize("change", [{"diet": "vegan"}, {"diet": None}, {"city": "  "}, {"city": "Atlantis"},
                                    {"budget": 0}, {"budget": -1}, {"budget": "500"}, {"budget": True},
                                    {"allergens": "peanuts"}, {"allergens": [""]}, {"extra": 1}])
def test_eval_rejects(client, change):
    assert client.post("/api/eval/token", json=EVAL | change).status_code == 422

def test_eval_rejects_missing_and_malformed(client):
    for field in EVAL:
        body = {k: v for k, v in EVAL.items() if k != field}
        assert client.post("/api/eval/token", json=body).status_code == 422
    assert client.post("/api/eval/token", content="{").status_code == 422
    short = client.post("/api/auth/signup", json=SIGNUP | {"password": "hunter2"})
    assert short.status_code == 422 and "hunter2" not in short.text

def test_parallel_eval_users_are_isolated(client, db):
    with ThreadPoolExecutor(8) as pool:
        tokens = list(pool.map(lambda _: evaluate(client), range(16)))
    ids = {user_id(t) for t in tokens}
    assert len(ids) == 16
    assert db.scalars(select(Cart).where(Cart.user_id.in_(ids))).all() == []
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda t: client.post("/api/auth/logout", headers=auth(t)).status_code,
                              tokens[:1] * 8))
    assert set(codes) <= {204, 401}
    assert client.get("/api/me", headers=auth(tokens[0])).status_code == 401
    assert client.get("/api/me", headers=auth(tokens[1])).status_code == 200

def test_bad_tokens_never_fall_back(client, settings, db):
    good = evaluate(client)
    claims = jwt.decode(good, options={"verify_signature": False})
    bad = [
        "garbage",
        issue_token(user_id(good), settings, -1),
        issue_token(uuid.uuid4(), settings, 5),
        jwt.encode(claims, "another-key-another-key-another-key!", algorithm="HS256"),
        jwt.encode(claims, "", algorithm="none"),
        jwt.encode({k: v for k, v in claims.items() if k != "exp"}, KEY, algorithm="HS256"),
    ]
    assert client.get("/api/me").status_code == 401
    for token in bad:
        assert client.get("/api/me", headers=auth(token)).status_code == 401
    db.get(User, user_id(good)).is_active = False
    db.commit()
    assert client.get("/api/me", headers=auth(good)).status_code == 401

def test_disabled_and_unconfigured(client, settings):
    settings.eval_mode = False
    assert client.post("/api/eval/token", json=EVAL).status_code == 404
    settings.eval_mode, settings.jwt_secret = True, None
    assert client.post("/api/eval/token", json=EVAL).status_code == 503
