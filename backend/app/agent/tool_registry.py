"""The model's tool allowlist, with strict argument models. place_order is deliberately absent."""
import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, ValidationError

from app.agent.exceptions import PolicyViolation

Money = Annotated[StrictInt, Field(gt=0, le=100_000_000)]

UUID_TEXT = r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}"
RestaurantRef = Annotated[str, Field(pattern=rf"^(R\d{{3}}|{UUID_TEXT})$")]
DishRef = Annotated[str, Field(pattern=rf"^(D\d{{4}}|{UUID_TEXT})$")]

class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")

class Search(Args):
    city: Annotated[str | None, Field(max_length=100)] = None
    cuisine: Annotated[str | None, Field(max_length=100)] = None
    vegetarian_only: StrictBool = False
    max_price_paise: Annotated[StrictInt | None, Field(ge=0)] = None
    min_rating: Annotated[float | None, Field(ge=0, le=5, allow_inf_nan=False)] = None
    max_eta_minutes: Annotated[StrictInt | None, Field(ge=0)] = None
    sort: Literal["rating", "eta", "price"] = "rating"
    query: Annotated[str | None, Field(max_length=100)] = None
    limit: Annotated[StrictInt, Field(ge=1, le=10)] = 5

class Menu(Args):
    restaurant_id: RestaurantRef

class Add(Args):
    dish_id: DishRef
    quantity: Annotated[StrictInt, Field(ge=1, le=20)] = 1
    replace_cart: StrictBool = False
    max_total_paise: Money | None = None

class Nothing(Args):
    pass

class Preview(Args):
    max_total_paise: Money | None = None

class Order(Args):
    order_id: uuid.UUID

TOOLS: dict[str, tuple[type[Args], str]] = {
    "search_restaurants": (Search, "Search open restaurants with dishes this user may eat. "
                           "query finds a dish or restaurant by name."),
    "get_menu": (Menu, "Get a restaurant's menu with eligibility per dish."),
    "add_to_cart": (Add, "Add a dish to the cart (also increases quantity of an existing line). One restaurant per "
                    "cart. Cannot remove or replace lines."),
    "view_cart": (Nothing, "Show the current cart."),
    "preview_order": (Preview, "Ask the application to prepare an order preview. The application shows it to the "
                      "user and handles confirmation; never ask for or mention confirmation IDs."),
    "track_order": (Order, "Status of one of the user's orders."),
    "cancel_order": (Order, "Cancel an order, only when the user has asked to cancel it."),
}

def specs() -> list[dict[str, Any]]:
    return [{"name": n, "description": d, "parameters": m.model_json_schema()} for n, (m, d) in TOOLS.items()]

def validate(name: str, args: Any) -> dict[str, Any]:
    if name not in TOOLS:
        raise PolicyViolation(f"unknown tool {name[:40]!r}")
    try:
        model = TOOLS[name][0].model_validate(args if isinstance(args, dict) else None)
    except ValidationError as exc:
        raise PolicyViolation("invalid arguments: " + "; ".join(
            f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors(include_input=False)[:3])) from None
    return {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in model.model_dump(exclude_none=True).items()}
