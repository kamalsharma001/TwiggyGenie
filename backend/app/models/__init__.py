"""Schema only; business operations belong to later phases."""
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base

Base.metadata.naming_convention = MetaData(naming_convention={
    "pk": "pk_%(table_name)s", "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ix": "ix_%(table_name)s_%(column_0_N_name)s", "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s"}).naming_convention

def pk() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)

def fk(target: str, ondelete: str = "RESTRICT", **kw: Any) -> Mapped[Any]:
    return mapped_column(ForeignKey(target, ondelete=ondelete), **kw)

def now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())

def when() -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True))

def choice(name: str, *values: str) -> Enum:
    return Enum(*values, name=name, native_enum=False, create_constraint=True, length=20)

def check(sql: str, name: str) -> CheckConstraint:
    return CheckConstraint(sql, name=name)

DIET = ("veg", "jain", "eggetarian", "nonveg")
STATUS = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED")
NullableJSON = JSONB(none_as_null=True)  # None is SQL NULL (unknown), [] is "none declared"

class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = pk()
    email: Mapped[str | None] = mapped_column(String(320))
    password_hash: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    is_eval: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = now()
    updated_at: Mapped[datetime] = now()
    profile: Mapped["UserProfile | None"] = relationship(passive_deletes=True)
    carts: Mapped[list["Cart"]] = relationship(passive_deletes=True)
    __table_args__ = (Index("uq_users_email_lower", func.lower(email), unique=True),)

class UserProfile(Base):
    __tablename__ = "user_profiles"
    user_id: Mapped[uuid.UUID] = fk("users.id", "CASCADE", primary_key=True)
    name: Mapped[str | None]
    diet: Mapped[str] = mapped_column(choice("diet", *DIET))
    allergens: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    city: Mapped[str]
    address_line: Mapped[str | None]
    postal_code: Mapped[str | None]
    latitude: Mapped[float | None]
    longitude: Mapped[float | None]
    default_budget_paise: Mapped[int | None] = mapped_column(BigInteger)
    updated_at: Mapped[datetime] = now()
    __table_args__ = (check("default_budget_paise > 0", "budget_positive"),
                      check("jsonb_typeof(allergens) = 'array'", "allergens_array"))

class Restaurant(Base):
    __tablename__ = "restaurants"
    id: Mapped[uuid.UUID] = pk()
    source: Mapped[str]
    source_id: Mapped[str]
    name: Mapped[str]
    city: Mapped[str]
    cuisine: Mapped[str | None]
    description: Mapped[str | None] = mapped_column(Text)  # untrusted
    latitude: Mapped[float | None]
    longitude: Mapped[float | None]
    rating: Mapped[Decimal | None] = mapped_column(Numeric(2, 1))
    is_open: Mapped[bool | None]
    price_band: Mapped[int | None] = mapped_column(SmallInteger)
    open_hours: Mapped[str | None] = mapped_column(String(11))
    is_synthetic: Mapped[bool]
    source_payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    dishes: Mapped[list["Dish"]] = relationship(back_populates="restaurant", passive_deletes="all")
    __table_args__ = (UniqueConstraint("source", "source_id"), Index(None, "city", "rating"),
                      check("rating BETWEEN 0 AND 5", "rating_range"),
                      check("price_band BETWEEN 1 AND 4", "price_band"))

class Dish(Base):
    __tablename__ = "dishes"
    id: Mapped[uuid.UUID] = pk()
    restaurant_id: Mapped[uuid.UUID] = fk("restaurants.id")
    source: Mapped[str]
    source_id: Mapped[str]
    name: Mapped[str]
    description: Mapped[str | None] = mapped_column(Text)  # untrusted
    diet: Mapped[str | None] = mapped_column(choice("dish_diet", "veg", "egg", "nonveg"))
    jain_friendly: Mapped[bool | None]
    allergens: Mapped[list[str] | None] = mapped_column(NullableJSON)
    spice_level: Mapped[int | None]
    price_paise: Mapped[int] = mapped_column(BigInteger)
    prep_minutes: Mapped[int | None]
    rating: Mapped[Decimal | None] = mapped_column(Numeric(2, 1))
    is_available: Mapped[bool]
    is_synthetic: Mapped[bool]
    source_payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    restaurant: Mapped[Restaurant] = relationship(back_populates="dishes")
    __table_args__ = (
        UniqueConstraint("source", "source_id"), UniqueConstraint("id", "restaurant_id"),
        Index(None, "restaurant_id", "is_available"), Index(None, "diet", "price_paise"),
        Index(None, "price_paise"), Index(None, "rating"),
        check("price_paise >= 0", "price"), check("prep_minutes >= 0", "prep"),
        check("spice_level BETWEEN 0 AND 5", "spice"), check("rating BETWEEN 0 AND 5", "rating_range"),
        check("jsonb_typeof(allergens) = 'array'", "allergens_array"),
        check("NOT coalesce(jain_friendly, false) OR coalesce(diet = 'veg', false)", "jain_is_veg"))

class Cart(Base):
    __tablename__ = "carts"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id", "CASCADE", index=True)
    restaurant_id: Mapped[uuid.UUID | None] = fk("restaurants.id")
    status: Mapped[str] = mapped_column(choice("cart_status", "ACTIVE", "CHECKED_OUT", "ABANDONED"),
                                        server_default="ACTIVE")
    version: Mapped[int] = mapped_column(server_default=text("1"))
    created_at: Mapped[datetime] = now()
    updated_at: Mapped[datetime] = now()
    items: Mapped[list["CartItem"]] = relationship(passive_deletes=True)
    __table_args__ = (UniqueConstraint("id", "user_id"), UniqueConstraint("id", "restaurant_id"),
                      check("version >= 1", "version"),
                      Index("uq_carts_one_active", "user_id", unique=True,
                            postgresql_where=text("status = 'ACTIVE'")))

class CartItem(Base):
    __tablename__ = "cart_items"
    id: Mapped[uuid.UUID] = pk()
    cart_id: Mapped[uuid.UUID]
    restaurant_id: Mapped[uuid.UUID]
    dish_id: Mapped[uuid.UUID]
    quantity: Mapped[int]
    unit_price_paise: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = now()
    updated_at: Mapped[datetime] = now()
    # Both composite keys share restaurant_id, so a cart cannot mix restaurants.
    __table_args__ = (
        ForeignKeyConstraint(["cart_id", "restaurant_id"], ["carts.id", "carts.restaurant_id"],
                             ondelete="CASCADE"),
        ForeignKeyConstraint(["dish_id", "restaurant_id"], ["dishes.id", "dishes.restaurant_id"]),
        UniqueConstraint("cart_id", "dish_id"), check("quantity > 0", "quantity"),
        check("unit_price_paise >= 0", "price"))

class OrderPreview(Base):
    """Confirmation record. Only a hash of the confirmation ID is stored."""
    __tablename__ = "order_previews"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID]
    cart_id: Mapped[uuid.UUID]
    cart_version: Mapped[int]
    cart_fingerprint: Mapped[str] = mapped_column(String(64))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    total_paise: Mapped[int] = mapped_column(BigInteger)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    approval_hash: Mapped[str | None] = mapped_column(String(64))
    consumed_at: Mapped[datetime | None] = when()
    invalidated_at: Mapped[datetime | None] = when()
    __table_args__ = (
        ForeignKeyConstraint(["cart_id", "user_id"], ["carts.id", "carts.user_id"], ondelete="CASCADE"),
        UniqueConstraint("id", "user_id"), Index(None, "cart_id"),
        check("expires_at > created_at", "expiry"), check("total_paise >= 0", "total"),
        check("cart_version >= 1", "version"),
        check("consumed_at IS NULL OR invalidated_at IS NULL", "one_outcome"))

class Order(Base):
    __tablename__ = "orders"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id", index=True)
    restaurant_id: Mapped[uuid.UUID] = fk("restaurants.id")
    preview_id: Mapped[uuid.UUID] = mapped_column(unique=True)  # single use
    status: Mapped[str] = mapped_column(choice("order_status", *STATUS), server_default="PLACED")
    subtotal_paise: Mapped[int] = mapped_column(BigInteger)
    delivery_fee_paise: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    packaging_fee_paise: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    tax_paise: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    total_paise: Mapped[int] = mapped_column(BigInteger)
    address_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    prep_minutes: Mapped[int | None]
    travel_minutes: Mapped[int | None]
    placed_at: Mapped[datetime] = now()
    updated_at: Mapped[datetime] = now()
    delivered_at: Mapped[datetime | None] = when()
    cancelled_at: Mapped[datetime | None] = when()
    items: Mapped[list["OrderItem"]] = relationship(passive_deletes=True)
    events: Mapped[list["OrderStatusEvent"]] = relationship(passive_deletes="all")
    __table_args__ = (
        ForeignKeyConstraint(["preview_id", "user_id"], ["order_previews.id", "order_previews.user_id"]),
        check("least(subtotal_paise, delivery_fee_paise, packaging_fee_paise, tax_paise) >= 0", "amounts"),
        check("total_paise = subtotal_paise + delivery_fee_paise + packaging_fee_paise + tax_paise", "total"))

class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[uuid.UUID] = pk()
    order_id: Mapped[uuid.UUID] = fk("orders.id", "CASCADE", index=True)
    dish_id: Mapped[uuid.UUID | None] = fk("dishes.id", "SET NULL")
    dish_name: Mapped[str]
    quantity: Mapped[int]
    unit_price_paise: Mapped[int] = mapped_column(BigInteger)
    line_total_paise: Mapped[int] = mapped_column(BigInteger)
    diet: Mapped[str | None]
    allergens: Mapped[list[str] | None] = mapped_column(NullableJSON)
    __table_args__ = (check("quantity > 0", "quantity"), check("unit_price_paise >= 0", "price"),
                      check("line_total_paise = quantity * unit_price_paise", "line_total"))

class OrderStatusEvent(Base):
    __tablename__ = "order_status_events"
    id: Mapped[uuid.UUID] = pk()
    order_id: Mapped[uuid.UUID] = fk("orders.id")
    from_status: Mapped[str | None] = mapped_column(choice("event_from", *STATUS))
    to_status: Mapped[str] = mapped_column(choice("event_to", *STATUS))
    source: Mapped[str] = mapped_column(choice("event_source", "simulator", "user", "admin", "system"))
    occurred_at: Mapped[datetime] = now()
    __table_args__ = (Index(None, "order_id", "occurred_at"), UniqueConstraint("order_id", "to_status"))

class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id", "CASCADE", index=True)
    state: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = now()
    updated_at: Mapped[datetime] = now()

class Message(Base):
    __tablename__ = "messages"
    id: Mapped[uuid.UUID] = pk()
    conversation_id: Mapped[uuid.UUID] = fk("conversations.id", "CASCADE")
    role: Mapped[str] = mapped_column(choice("message_role", "user", "assistant", "tool"))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = now()
    __table_args__ = (Index(None, "conversation_id", "created_at"),)

class RevokedToken(Base):
    """Logged-out access tokens, by JWT ID. Rows are removable after expires_at."""
    __tablename__ = "revoked_tokens"
    jti: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = fk("users.id", "CASCADE", index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

class IdempotencyKey(Base):
    """One row per client request_id. response NULL means the request has not finished."""
    __tablename__ = "idempotency_keys"
    user_id: Mapped[uuid.UUID] = fk("users.id", "CASCADE", primary_key=True)
    scope: Mapped[str] = mapped_column(String(16), primary_key=True)
    request_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    payload_hash: Mapped[str] = mapped_column(String(64))
    conversation_id: Mapped[uuid.UUID | None]
    response: Mapped[dict[str, Any] | None] = mapped_column(NullableJSON)
    created_at: Mapped[datetime] = now()
