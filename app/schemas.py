"""The public API and MCP share these wire types. Money is integer INR."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
Amount = Annotated[int, Field(strict=True, ge=0, le=1_000_000)]
Spice = Annotated[int, Field(strict=True, ge=0, le=5)]
Rating = Annotated[float, Field(ge=0, le=5)]
ShortText = Annotated[str, Field(max_length=160)]
RestaurantId = Annotated[str, Field(pattern=r"^R\d{3}$")]
DishId = Annotated[str, Field(pattern=r"^D\d{4}$")]
Count = Annotated[int, Field(strict=True, ge=1, le=99)]
NewCount = Annotated[int, Field(strict=True, ge=0, le=99)]
Allergens = Annotated[list[ShortText], Field(max_length=32)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Profile(Input):
    city: ShortText = "Bengaluru"
    diet: Diet = "veg"
    allergens: Allergens = Field(default_factory=list)
    budget: Amount = 2000
    address: Annotated[str, Field(max_length=300)] = ""
    lat: Annotated[float, Field(ge=-90, le=90)] | None = None
    lng: Annotated[float, Field(ge=-180, le=180)] | None = None


class ProfileUpdate(Input):
    city: ShortText | None = None
    diet: Diet | None = None
    allergens: Allergens | None = None
    budget: Amount | None = None
    address: Annotated[str, Field(max_length=300)] | None = None
    lat: Annotated[float, Field(ge=-90, le=90)] | None = None
    lng: Annotated[float, Field(ge=-180, le=180)] | None = None


class Login(Input):
    email: Annotated[str, Field(max_length=254)]
    password: SecretStr = Field(max_length=256)


class Signup(Login):
    profile: Profile


class Constraints(Input):
    diet: Diet | None = None
    allergens: Allergens | None = None
    max_total: Amount | None = None
    max_price: Amount | None = None
    max_eta_minutes: Amount | None = None
    min_spice: Spice | None = None
    max_spice: Spice | None = None


class AddItem(Input):
    dish_id: DishId
    quantity: Count = 1
    constraints: Constraints | None = None


class EditItem(Input):
    quantity: NewCount
    constraints: Constraints | None = None


class Checkout(Input):
    confirmation_id: Annotated[str, Field(min_length=1, max_length=128)]
    confirm_high_value: bool = Field(default=False, strict=True)


class GroupJoin(Input):
    invite_token: Annotated[str, Field(min_length=1, max_length=128)]


class ChatInput(Input):
    seen_revision: Annotated[str, Field(max_length=64)] | None = None
    message: Annotated[str, Field(min_length=1, max_length=2000)]


class Restaurant(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    price_band: int
    is_open: bool
    open_hours: str
    lat: float
    lng: float


class Dish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    eta_minutes: int
    rating: float


class Match(Restaurant):
    matching_dishes: list[Dish]
    min_price: int
    eta_minutes: int


class SearchResult(BaseModel):
    restaurants: list[Match]


class Menu(BaseModel):
    restaurant: Restaurant
    dishes: list[Dish]


class CatalogueRestaurant(Restaurant):
    dish_count: int
    min_price: int
    eta_minutes: int | None


class Catalogue(BaseModel):
    restaurants: list[CatalogueRestaurant]


class CatalogueDish(Dish):
    eta_minutes: int | None
    unavailable_reason: str | None


class CatalogueMenu(BaseModel):
    restaurant: Restaurant
    dishes: list[CatalogueDish]


class Line(Dish):
    dish_id: str
    quantity: int
    line_total: int


class Cart(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[Line]
    total: int
    eta_minutes: int


class Address(BaseModel):
    address: str
    city: str
    lat: float
    lng: float


class Preview(Cart):
    confirmation_id: str
    expires_at: int
    requires_extra_confirmation: bool
    delivery_address: Address


class Order(Cart):
    order_id: str
    created_at: int
    delivery_address: Address
    status: Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]


class Orders(BaseModel):
    orders: list[Order]
