from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import Config, Current, Db, unauthorized
from app.api.limit import limit
from app.auth import schemas as s
from app.auth.security import hasher, issue_token, secret, verify_password
from app.models import RevokedToken, User, UserProfile
from app.services.commerce import invalidate, lock_user

router = APIRouter(prefix="/api")

def save(session: Session) -> None:
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        if "uq_users_email_lower" in str(exc.orig):
            raise HTTPException(409, "email already registered") from None
        raise

def view(user: User) -> s.Profile:
    p = user.profile
    if p is None:
        raise HTTPException(404, "profile not found")
    budget = None if p.default_budget_paise is None else p.default_budget_paise // 100
    return s.Profile(email=user.email, name=p.name, city=p.city, diet=p.diet, allergens=p.allergens,
                     address_line=p.address_line, postal_code=p.postal_code, budget=budget,
                     latitude=p.latitude, longitude=p.longitude)

@router.post("/auth/signup", status_code=201, dependencies=[Depends(limit("signup"))])
def signup(body: s.Signup, session: Db, settings: Config) -> s.TokenResponse:
    secret(settings)  # fail before creating a user
    user = User(email=body.email.casefold(), password_hash=hasher.hash(body.password))
    user.profile = UserProfile(
        name=body.name, city=body.city, diet=body.diet, allergens=body.allergens,
        address_line=body.address_line, postal_code=body.postal_code,
        default_budget_paise=None if body.budget is None else body.budget * 100)
    session.add(user)
    save(session)
    return s.TokenResponse(access_token=issue_token(user.id, settings, settings.access_token_minutes))

@router.post("/auth/login", dependencies=[Depends(limit("login"))])
def login(body: s.Login, session: Db, settings: Config) -> s.TokenResponse:
    user = session.scalar(select(User).where(func.lower(User.email) == body.email.casefold()))
    valid = verify_password(user.password_hash if user else None, body.password)
    if user is None or not valid or not user.is_active:
        raise unauthorized()
    return s.TokenResponse(access_token=issue_token(user.id, settings, settings.access_token_minutes))

@router.post("/auth/logout", status_code=204)
def logout(principal: Current, session: Db) -> Response:
    session.execute(insert(RevokedToken).values(
        jti=principal.jti, user_id=principal.user.id, expires_at=principal.expires_at
    ).on_conflict_do_nothing())
    session.commit()
    return Response(status_code=204)

@router.get("/cities")
def cities(settings: Config) -> dict[str, object]:
    """Public: the sign-up form needs the cities of the live data mode."""
    return {"data_mode": settings.data_mode, "cities": settings.cities}

@router.get("/me")
def me(principal: Current) -> s.Profile:
    return view(principal.user)

@router.patch("/me/profile")
def update(body: s.ProfileUpdate, principal: Current, session: Db) -> s.Profile:
    user = principal.user
    profile = lock_user(session, user)
    view(user)  # 404 if there is no profile
    changes = body.model_dump(exclude_unset=True)
    if "email" in changes:
        user.email = changes.pop("email").casefold()
    if "budget" in changes:
        rupees = changes.pop("budget")
        changes["default_budget_paise"] = None if rupees is None else rupees * 100
    if "city" in changes and changes["city"] != profile.city:  # old coordinates no longer apply
        changes.setdefault("latitude", None)
        changes.setdefault("longitude", None)
    if "address_line" in changes and changes["address_line"] != profile.address_line:
        changes.setdefault("latitude", None)  # a saved point belongs to the old address
        changes.setdefault("longitude", None)
    invalidate(session, user.id, datetime.now(UTC))
    for key, value in changes.items():
        setattr(user.profile, key, value)
    if user.profile is not None:
        user.profile.updated_at = func.now()
    user.updated_at = func.now()
    save(session)
    return view(user)

@router.post("/eval/token", dependencies=[Depends(limit("eval"))])
def eval_token(body: s.EvalRequest, session: Db, settings: Config) -> s.EvalResponse:
    if not settings.eval_mode:
        raise HTTPException(404, "Not Found")
    secret(settings)
    places = settings.places
    place = next(c for c in places if c["name"] == body.city)
    user = User(is_eval=True)
    user.profile = UserProfile(
        city=body.city, diet=body.diet, allergens=body.allergens,
        address_line=f"Evaluation address, {body.city}", latitude=place["latitude"],
        longitude=place["longitude"], default_budget_paise=body.budget * 100)
    session.add(user)
    session.commit()
    return s.EvalResponse(token=issue_token(user.id, settings, settings.eval_token_minutes))
