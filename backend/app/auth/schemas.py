from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, EmailStr, Field, StrictInt, model_validator

from app.core.config import get_settings

SYNONYMS = {name: [canonical] for canonical, names in {
    "peanuts": ["peanut", "peanuts", "groundnut", "groundnuts", "moongfali"],
    "tree_nuts": ["tree nut", "tree nuts", "tree_nut", "tree_nuts", "cashew", "almond", "walnut", "pistachio"],
    "dairy": ["dairy", "milk", "lactose", "paneer", "ghee", "whey", "curd"],
    "gluten": ["gluten", "wheat"], "soy": ["soy", "soya", "tofu"], "egg": ["egg", "eggs"],
    "fish": ["fish"], "shellfish": ["shellfish", "prawn", "shrimp", "crab"], "sesame": ["sesame", "til"],
}.items() for name in names} | {"nut": ["peanuts", "tree_nuts"], "nuts": ["peanuts", "tree_nuts"]}
CITY_ALIASES = {"bangalore": "bengaluru", "new delhi": "delhi"}

def normalize_label(label: object) -> list[str] | None:
    """Canonical allergens for a label (case and whitespace insensitive); None when unrecognised."""
    return SYNONYMS.get(" ".join(str(label).split()).casefold())

def clean(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("must be a non-empty string")
    return " ".join(value.split())

def diet(value: object) -> str:
    result = clean(value).casefold()
    if result not in ("veg", "jain", "eggetarian", "nonveg"):
        raise ValueError("must be one of veg, jain, eggetarian, nonveg")
    return result

def city(value: object) -> str:
    key = clean(value).casefold()
    supported = get_settings().cities
    for name in supported:
        if name.casefold() == CITY_ALIASES.get(key, key):
            return name
    raise ValueError(f"unsupported city; supported: {', '.join(supported)}")

def allergens(value: object) -> list[str]:
    """Unrecognised names are kept, never dropped. Commerce must treat them as unverifiable."""
    if not isinstance(value, list) or len(value) > 30:
        raise ValueError("must be a list of at most 30 names")
    result: set[str] = set()
    for item in value:
        name = clean(item).casefold()
        if len(name) > 50:
            raise ValueError("allergen name is too long")
        result.update(SYNONYMS.get(name, [name]))
    return sorted(result)

Diet = Annotated[str, BeforeValidator(diet)]
City = Annotated[str, BeforeValidator(city)]
Allergens = Annotated[list[str], BeforeValidator(allergens)]
Text = Annotated[str, BeforeValidator(clean), Field(max_length=200)]
Budget = Annotated[StrictInt, Field(gt=0, le=1_000_000)]  # whole rupees
Password = Annotated[str, Field(min_length=10, max_length=128)]

class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")

class EvalRequest(Strict):
    diet: Diet
    allergens: Allergens
    city: City
    budget: Budget

class EvalResponse(BaseModel):
    token: str

class Signup(Strict):
    email: EmailStr
    password: Password
    name: Text
    city: City
    diet: Diet
    allergens: Allergens  # required: send [] to declare none
    address_line: Text | None = None
    postal_code: Text | None = None
    budget: Budget | None = None

class Login(Strict):
    email: EmailStr
    password: Annotated[str, Field(max_length=128)]

class ProfileUpdate(Strict):
    """Omitted fields are unchanged."""
    email: EmailStr | None = None
    name: Text | None = None
    city: City | None = None
    diet: Diet | None = None
    allergens: Allergens | None = None
    address_line: Text | None = None
    postal_code: Text | None = None
    budget: Budget | None = None
    latitude: Annotated[float, Field(ge=-90, le=90)] | None = None
    longitude: Annotated[float, Field(ge=-180, le=180)] | None = None

    @model_validator(mode="after")
    def no_nulls(self) -> "ProfileUpdate":
        for field in ("email", "city", "diet", "allergens"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        if ("latitude" in self.model_fields_set) != ("longitude" in self.model_fields_set) or (
                (self.latitude is None) != (self.longitude is None)):
            raise ValueError("latitude and longitude must be set or cleared together")
        return self

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"

class Profile(BaseModel):
    email: str | None
    name: str | None
    city: str
    diet: str
    allergens: list[str]
    address_line: str | None
    postal_code: str | None
    budget: int | None
    latitude: float | None = None
    longitude: float | None = None
