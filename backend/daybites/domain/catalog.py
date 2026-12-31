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


# Poultry parts and cooking states are independent constraints. Missing evidence
# leaves multiple candidates. A flavored or composite dish is never an exact hit.
PARTS = {
    "鸡小腿": "鸡小腿|琵琶腿|鸡棒腿|棒棒腿|鸡腿棒",
    "鸡大腿": "鸡大腿|鸡上腿|大鸡腿肉",
    "鸡腿": "鸡全腿|全鸡腿|鸡腿",
    "鸡翅": "鸡翅膀|鸡翅",
    "鸡胸": "鸡胸脯|鸡胸",
}
COOKED = {
    "烤": r"空气炸锅|空气炸|烘烤|烤制|烤|烘焙",
    "炸": "油炸|炸制|炸",
    "炖": "炖煮|炖|水煮|白煮|煮",
    "生": "生重|生的|生",
}
SKIN = {
    "去皮": "去皮|剥皮|不带皮|不含皮|不吃皮|无皮|皮没吃|没吃皮|没皮",
    "带皮": "带皮|含皮|有皮|连皮|吃皮",
}
NEGATED_SKIN_REMOVAL = r"没(?:有)?去皮|未去皮|不去皮"


def poultry(text):
    text = normalize(text)
    negated_removal = re.search(NEGATED_SKIN_REMOVAL, text)
    attrs = []
    for group in (PARTS, COOKED, SKIN):
        label = next((k for k, pat in group.items() if re.search(pat, text)), "")
        if label:
            text = re.sub(group[label], "", text, count=1)
        attrs.append(label)
    if attrs[2] == "去皮" and negated_removal:
        # Keep the negation in the remainder so this hint never makes an exact match.
        attrs[2] = "带皮"
    if attrs[1] == "生" and "熟" in text:
        return None
    if not attrs[0] or re.search(
        r"菇|饭|堡|三明治|卷|披萨|面|沙拉|便当|套餐|粉|粥|串烧拼盘", text
    ):
        return None
    if any(
        re.search(p, text) for group in (PARTS, COOKED, SKIN) for p in group.values()
    ):
        return None
    remainder = re.sub(
        r"鸡肉|肉|熟重|熟制|熟|去骨|净重|可食部分|可食|的|无油|原味|清烤|只吃", "", text
    )
    return (*attrs, remainder)


def described_poultry(name, note):
    """Complete missing attributes from the same food's note, never from a neighboring dish."""
    parsed = poultry(name)
    if not parsed or parsed[3]:
        return name
    if re.search(
        rf"{NEGATED_SKIN_REMOVAL}|并非|不是|非油炸|煮|或|未知|不详|推测|疑似|看不出|看不清|可能|假设",
        name + " " + note,
    ):
        return ""
    # Ordered alternatives keep "不带皮" and "空气炸锅" as single, distinct cues.
    fields = []
    for current, vocabulary in zip(parsed[:3], (PARTS, COOKED, SKIN), strict=True):
        pattern = "|".join(
            f"(?P<{label}>{words})" for label, words in vocabulary.items()
        )
        cues = {hit.lastgroup for hit in re.finditer(pattern, note)}
        if current:
            cues.add(current)
        if len(cues) > 1:
            return ""
        fields.append(next(iter(cues), ""))
    return "".join(fields)


def poultry_matches(text, variants):
    parsed = poultry(text)
    if not parsed:
        return [], False
    cut, method, skin, rest = parsed
    found = []
    for (part, cook, cover), code in variants.items():
        if part != cut or (method and method != cook) or (skin and skin != cover):
            continue
        if cook == "生" and not method and "熟" in text:
            continue
        found.append(code)
    # Breaded fried chicken and non-specific boiled chicken are approximations.
    exact = bool(method and skin and not rest and len(found) == 1)
    return found, bool(exact and "水煮" not in text and method != "炸")
