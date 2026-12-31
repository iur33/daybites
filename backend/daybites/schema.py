"""The lab receives a single, caller-supplied snapshot. No account selectors."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Meal = Literal["breakfast", "lunch", "dinner", "snack"]
Number = Annotated[float, Field(strict=True, ge=0, le=100000, allow_inf_nan=False)]
Amount = Annotated[float, Field(strict=True, gt=0, le=50000, allow_inf_nan=False)]
Name = Annotated[str, Field(min_length=1, max_length=100)]
Percent = Literal[25, 50, 75]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Nutrition(Input):
    kcal: Number | None = None
    carbs: Number | None = None
    protein: Number | None = None
    fat: Number | None = None
    sodiumMg: Number | None = None
    fiberG: Number | None = None


class Food(Input):
    name: Name
    amount: Amount | None
    unit: str = Field(min_length=1, max_length=8)
    nutrition: Nutrition


class Entry(Food):
    note: str = Field(default="", max_length=300)
    id: Name | None = None
    explicitAmount: bool = False
    fromLibrary: bool = False
    official: bool = False
    source: str | None = None
    day: date
    meal: Meal
    status: Literal["recorded", "trial"]


class Draft(Food):
    mealHint: Meal | None = None
    note: str = Field(default="", max_length=300)
    partialSoup: bool | None = None


class Turn(Input):
    id: str | None = None
    day: date
    ask: str = Field(max_length=1200)
    answer: str = Field(max_length=32000)
    photoText: str | None = Field(None, max_length=2000)
    snapshot: str | None = Field(None, max_length=18000)


class Basis(Input):
    amount: Amount
    unit: Literal["g", "mL"]
    nutrition: Nutrition
    portionUnit: str | None = None
    portionSize: Amount | None = None


class Product(Input):
    basis: Basis | None = None
    name: Name
    aliases: list[Name] = Field(default_factory=list, max_length=10)
    source: Literal["label", "estimate"]


class Measure(Input):
    name: Name
    scoops: Amount
    grams: Amount


class Serving(Input):
    amount: Amount
    unit: str
    grams: Amount


class Dish(Input):
    name: Name
    fixed: Nutrition | None = None
    recipe: str | None = None
    serving: Serving | None = None


class Snapshot(Input):
    entries: list[Entry] = Field(default_factory=list)
    saved: list[Turn] = Field(default_factory=list)
    habits: list[str] = Field(default_factory=list, max_length=30)
    products: list[Product] = Field(default_factory=list)
    dishes: list[Dish] = Field(default_factory=list)
    measures: list[Measure] = Field(default_factory=list)
    goals: dict[
        Literal["kcal", "protein", "carbs", "fat", "sodiumLimitMg", "fiberMinimumG"],
        Number | None,
    ] = Field(default_factory=dict)
    kcalPercent: Percent = 50
    proteinPercent: Percent = 50


class Request(Input):
    day: date
    windowDay: date
    text: str = Field(max_length=2400)
    draft: list[Draft] = Field(default_factory=list, max_length=20)
    recent: list[Turn] = Field(default_factory=list, max_length=120)
    pendingEdit: str | None = Field(None, max_length=4000)
    newMeal: bool = False
    draftDay: date | None = None
    draftMeal: Meal | None = None
    localTime: str | None = Field(None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    photos: list[str] = Field(default_factory=list, max_length=3)

    @property
    def photo_draft(self):
        return self.newMeal and bool(self.photos)

    @model_validator(mode="after")
    def validate_turn(self):
        if not self.text.strip() and not self.photos:
            raise ValueError("empty turn")
        if self.newMeal and self.draft:
            raise ValueError("new meal cannot inherit draft")
        return self
