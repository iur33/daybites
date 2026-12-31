"""An edible-food reference is a candidate, never evidence of what someone ate."""

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from pydantic import model_validator

from ..schema import Amount, Input, Name, Number, Nutrition
from .units import scaled

State = Literal["raw", "cooked", "unknown"]


def normalize(name: str) -> str:
    text = unicodedata.normalize("NFKC", name).casefold()
    return re.sub(r"[\s()、,.，·/，_-]+", "", text)


@dataclass(frozen=True)
class Reference:
    code: str
    title: str
    values: dict
    state: State = "unknown"
    waste: float | None = None
    detail: str = ""
    additions: bool = False

    @property
    def source(self):
        return {
            "us": "USDA",
            "tw": "食药署",
            "db": "食迹参考",
            "recipe": "家常示例",
        }[self.code.split(":")[0]]

    def public(self):
        return {
            "id": self.code,
            "name": self.title,
            "source": self.source,
            "state": self.state,
            "waste": self.waste,
            "detail": self.detail,
            "per100": self.values,
            "additions": self.additions,
        }


# User-entered weights are always for this person's share, never the whole pan.
SEASONINGS = {
    "oil": ("食用油", "us:172336"),
    "sugar": ("白糖", "us:169655"),
    "honey": ("蜂蜜", "us:169640"),
    "soy": ("酱油", "us:174277"),
    "salt": ("盐", "us:173468"),
}


def combine(parts):
    """A missing nutrient in any non-zero ingredient makes that total unknown."""
    totals = dict.fromkeys(Nutrition.model_fields, 0.0)
    for ref, grams in parts:
        for key, value in ref.values.items():
            contribution = None if value is None else value * grams / 100
            if contribution is not None and contribution > 100000:
                raise ValueError("单项配料超过营养上限")
            if totals[key] is not None:
                totals[key] = (
                    None if contribution is None else totals[key] + contribution
                )
    return scaled(totals, 1)


class Portion(Input):
    code: Name
    gross: Amount
    discard: Number = 0
    oil: Number = 0
    sugar: Number = 0
    honey: Number = 0
    soy: Number = 0
    salt: Number = 0

    @model_validator(mode="after")
    def edible(self):
        if self.discard >= self.gross or self.total > 50000:
            raise ValueError("请核对总重和不可食部分")
        return self

    @property
    def total(self):
        return round(
            self.gross - self.discard + sum(getattr(self, k) for k in SEASONINGS), 3
        )

    def food(self, library, *, name=None):
        ref = library[self.code]
        base = round(self.gross - self.discard, 3)
        if base <= 0:
            raise ValueError("可食重量无效")
        parts = [(ref, base)]
        explanation = [f"{ref.source} {ref.code.split(':')[1]} · {ref.title}"]
        if ref.detail and self.code.startswith("recipe:"):
            explanation.append(ref.detail)
        if self.discard:
            explanation.append(f"原份 {self.gross:g} g，扣除 {self.discard:g} g")
        explanation.append(f"可食部分每 100 g 约 {ref.values['kcal']:g} 千卡")
        for field, (label, code) in SEASONINGS.items():
            if value := getattr(self, field):
                if not ref.additions:
                    raise ValueError("此项是成品，请勿重复计算调料")
                parts.append((library[code], value))
                explanation.append(f"另计{label} {value:g} g")
        nutrition = combine(parts)
        return {
            "name": (name or ref.title)[:100],
            "amount": self.total,
            "category": "food",
            "unit": "g",
            "weight": ref.state,
            "explicitAmount": True,
            "source": "estimate",
            "catalog": self.model_dump(exclude_defaults=True),
            "basis": {"amount": self.total, "unit": "g", "nutrition": nutrition},
            "nutrition": nutrition,
            "note": "。".join(explanation)[:300],
        }
