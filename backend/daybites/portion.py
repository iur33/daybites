"""Portion evidence is local to one food. Never sum views of the same plate."""

import math
import re
import unicodedata
from statistics import mean, median
from typing import Annotated, Literal

from pydantic import Field, StrictInt, model_validator

from .domain.rice import BOWL_GRAMS
from .schema import Amount, Input, Number
from .tools import scaled

Fraction = Annotated[Amount, Field(le=1)]


class Price(Input):
    unit: Literal["两", "斤", "公斤", "g", "克"]
    perGrams: Amount | None = None
    paid: Amount
    rate: Amount

    @model_validator(mode="after")
    def check_rate(self):
        if (self.unit in ("g", "克")) != (self.perGrams is not None):
            raise ValueError("按克计价须明确计价克数")
        return self

    def gross(self):
        size = self.perGrams or {"两": 50, "斤": 500, "公斤": 1000}[self.unit]
        return round(self.paid * size / self.rate, 1)


class Portion(Input):
    before: Amount
    waste: Number
    left: Number
    price: Price | None = None
    remainingFraction: Number | None = Field(None, le=1)


class Plate(Input):
    diameterCm: Amount = Field(ge=5, le=80)
    coverage: Fraction
    meanHeightCm: Amount = Field(le=20)


class Vessel(Input):
    capacityMl: Amount = Field(le=10000)
    fill: Fraction


class Measures(Input):
    plate: Plate | None = None
    vessel: Vessel | None = None
    count: Amount | None = Field(None, le=100)


class Photo(Input):
    n: StrictInt
    role: Literal["before", "after", "angle", "label", "single"]


class Group(Input):
    photos: list[Photo] = Field(min_length=1, max_length=3)
    items: list[StrictInt] = Field(max_length=20)


def paired_rows(groups, n, size):
    if not groups:
        return set()
    numbers = [p.n for g in groups for p in g.photos]
    rows = [i for g in groups for i in g.items]
    if (
        sorted(numbers) != list(range(1, n + 1))
        or len(set(rows)) != len(rows)
        or any(not 1 <= i <= size for i in rows)
    ):
        raise ValueError("图片须按序号各出现一次，菜品序号不得重复或越界。")
    return {
        i for g in groups if any(p.role == "after" for p in g.photos) for i in g.items
    }


def photo_preview(pred, req, state):
    """Recover independently valid estimates, never invent a file or a portion."""
    if (
        not req.photos
        or req.draft
        or req.pendingEdit
        or pred.hasLabel
        or pred.action != "update"
    ):
        raise ValueError("not a standalone photo draft")
    groups = pred.photoGroups or []
    try:
        paired_rows(groups, len(req.photos), len(pred.foods))
    except ValueError:
        # A screenshot or collage may contain several panels but only one
        # uploaded file. Ignore the model's invalid associations for it.
        # With multiple files we cannot safely disambiguate them this way.
        panels = [p for g in groups for p in g.photos]
        if (
            len(req.photos) != 1
            or len(panels) < 2
            or not any(p.role in ("single", "before") for p in panels)
        ):
            raise
        # Only the file count may disagree. Broken row indices, duplicate
        # numbers and a photo showing leftovers alone are not recoverable.
        paired_rows(groups, len(panels), len(pred.foods))
        groups = []
        if req.text:
            # Recheck the entire meal in the caller. Isolating one row at a
            # time would allow a weight in the caption to bind to another food.
            return pred.model_copy(
                update={
                    "photoGroups": groups,
                    "safePhotos": False,
                    "question": None,
                    "habit": None,
                    "reply": "已按一张图片整理草稿，请核对各项实际吃下的份量。",
                }
            )
    if not req.photo_draft or req.text:
        raise ValueError("partial recovery requires an independent photo")
    accepted, omitted = [], []
    for row, item in enumerate(pred.foods, 1):
        # Keep the original image roles for each candidate. In particular,
        # a paired after-photo still requires evidence for the amount eaten.
        subset = [
            g.model_copy(update={"items": [1] if row in g.items else []})
            for g in groups
        ]
        one = pred.model_copy(update={"foods": [item], "photoGroups": subset})
        try:
            check_portions(one, [item.resolve(state)], req, state)
        except (ValueError, OverflowError):
            omitted.append(item.name)
        else:
            accepted.append(row)
    if not accepted:
        raise ValueError("no supported portion")
    positions = {row: i for i, row in enumerate(accepted, 1)}
    mapped = [
        g.model_copy(
            update={"items": [positions[i] for i in g.items if i in positions]}
        )
        for g in groups
    ]
    notice = "图片分组无法核对，已按图中食物预填估计量。请核对实际吃下的份量。"
    if omitted:
        notice = (
            "已预填能核对的食物。以下食物的份量不确定，暂未计入，请补充："
            + "、".join(omitted)
        )
    return pred.model_copy(
        update={
            "foods": [pred.foods[i - 1] for i in accepted],
            "photoGroups": mapped,
            "safePhotos": False,
            "question": None,
            "habit": None,
            "reply": notice[:400],
        }
    )


def rescale(food, grams, note):
    if food["unit"] != "g" or not 0 < grams <= 50000:
        raise ValueError("份量必须为有效克重。")
    food.update(
        nutrition=scaled(food["nutrition"], grams / food["amount"]),
        amount=grams,
        note=note,
    )


def net(portion, start=None, stated_left=None):
    price = portion.price
    before = start or (price.gross() if price else portion.before)
    left = portion.left
    if stated_left is not None:
        left = stated_left
    elif portion.remainingFraction is not None and (start or price):
        left = round((before - portion.waste) * portion.remainingFraction, 1)
    grams = round(before - portion.waste - left, 1)
    if (
        before > 50000
        or grams <= 0
        or left < 0
        or (left == 0 and portion.left > 0 and stated_left is None)
    ):
        raise ValueError("餐前重量扣除骨皮与剩余后必须为正，没吃的菜应移除并更新序号。")
    source = ""
    if price and not start:
        unit = f"{price.perGrams:g}克" if price.perGrams else "一" + price.unit
        source = f"实付{price.paid:g}元，每{unit}{price.rate:g}元。"
    return (
        grams,
        source
        + f"餐前约{before:g}g，扣除骨皮等{portion.waste:g}g、剩余{left:g}g，吃下约{grams:g}g。",
    )


def stated_weights(text: str, names: list[str]) -> list[dict[str, float]]:
    """Bind a stated weight to a single dish. Never borrow another dish's numbers."""
    result: list[dict[str, float]] = [{} for _ in names]
    current = None
    for clause in re.split(r"[，,、;；。\n]", text):
        hits = [
            i
            for i, name in enumerate(names)
            if name in clause
            or ("米饭" in clause and name in ("白米饭", "熟米饭", "熟白米饭"))
        ]
        if hits:
            current = hits[0] if len(hits) == 1 else None
        elif len(names) == 1 and re.fullmatch(
            r"\s*(?:餐前|一开始|原先|起初|最初|餐后剩下|剩下|还剩|剩了|剩|实际吃了|吃了|吃掉|吃下)\s*(?:约|大概)?\s*[0-9.]+\s*(?:克|g)\s*",
            clause,
            re.IGNORECASE,
        ):
            current = 0
        elif not re.match(r"\s*(?:餐后|剩|还剩|吃了|吃掉|实际吃)", clause):
            current = None
        if current is None:
            continue
        # Limit intervening words to this dish, never prices, negation or another food.
        dish = re.escape(names[current])
        if names[current] in ("白米饭", "熟米饭", "熟白米饭"):
            dish += "|米饭"
        for m in re.finditer(
            r"(餐前|最初|原先|起初|一开始|餐后剩下|还剩|剩下|剩了|剩|实际吃了|吃了|吃掉|吃下)"
            + rf"\s*(?:{dish})?\s*(?:约|大概|有)?\s*"
            + r"(\d+(?:\.\d+)?)\s*(?:克|g)",
            clause,
            re.IGNORECASE,
        ):
            if (
                clause[: m.start()]
                .rstrip()
                .endswith(("没", "不", "未", "没有", "不是"))
            ):
                continue
            key = "left" if "剩" in m[1] else "net" if "吃" in m[1] else "before"
            result[current][key] = float(m[2])
    return result


DENSITY = {
    **dict.fromkeys(["米饭", "白米饭", "熟白米饭", "熟米饭"], 0.73),
    **dict.fromkeys(["水煮面条", "煮面条", "水煮意面"], 0.59),
    **dict.fromkeys(["牛奶", "纯牛奶", "全脂牛奶", "全脂纯牛奶"], 1.03),
    "蛋花汤": 1.017,
}
SIZE = {
    "鸡腿": 100,
    "鸡蛋": 50,
    "米饭": BOWL_GRAMS,
    "香蕉": 120,
    "苹果": 180,
    "美式": 250,
    "馒头": 100,
}


def estimate(item, text, state, day):
    m = item.measures
    votes = [item.amount]
    density = DENSITY.get(item.name)

    def stated(value, units):
        return any(
            float(x) == value
            for x in re.findall(
                r"(\d+(?:\.\d+)?)\s*(?:" + units + ")", text, re.IGNORECASE
            )
        )

    v, p = m.vessel, m.plate
    if density:
        if v and stated(v.capacityMl, "ml|毫升"):
            votes.append(v.capacityMl * v.fill * density)
        elif p and stated(p.diameterCm, "cm|厘米"):
            votes.append(
                math.pi
                * (p.diameterCm / 2) ** 2
                * p.coverage
                * p.meanHeightCm
                * density
            )
    size = SIZE.get(re.sub("^(熟白|熟|白)(?=米饭$)", "", item.name))
    if size and m.count:
        votes.append(size * m.count)
    if m.count == 1:
        weights = [
            e.amount
            for e in state.entries
            if e.day <= day
            and e.status == "recorded"
            and e.name == item.name
            and e.unit == "g"
            and e.amount
            and e.explicitAmount
            and not e.fromLibrary
            and not e.official
            and e.source != "label"
        ]
        if len(weights) >= 3:
            votes.append(median(weights))
    votes = [v for v in votes if 0 < v <= 50000]
    if len(votes) < 2:
        return None
    center = median(votes)
    if sum(abs(v - center) <= center * 0.25 for v in votes) >= 2:
        votes = [v for v in votes if center / 2 <= v <= center * 2]
    if max(votes) > 2 * min(votes):
        raise ValueError(
            "目测与件数或容器估重相差超过一倍，请核对数量与单位，不确定的 measures 省略。"
        )
    return math.floor((mean(votes) + median(votes)) * 5 + 0.5) / 10


def check_portions(pred, foods, req, state):
    groups = pred.photoGroups
    paired = paired_rows(groups, len(req.photos), len(foods))
    text = unicodedata.normalize("NFKC", req.text)
    weights = stated_weights(text, [f.name for f in pred.foods])
    estimated_left = []
    used_net = False
    allow = (
        req.photos
        and not req.draft
        and not pred.hasLabel
        and not re.search(r"\d\s*(?:g|克|两|斤)", text, re.IGNORECASE)
    )
    for i, (item, food) in enumerate(zip(pred.foods, foods, strict=True), 1):
        stated = weights[i - 1]
        start = stated.get("before")
        if (
            item.unit == "g"
            and "net" in stated
            and (start or i in paired or item.portion)
        ):
            used_net = True
            grams = stated["net"]
            rescale(food, grams, f"按你提供的实际食用量 {grams:g}g 计算。")
            food["explicitAmount"] = True
        elif (
            item.explicitAmount
            and not start
            and "left" not in stated
            and not (item.portion and item.portion.price)
        ):
            continue
        elif item.portion:
            rescale(food, *net(item.portion, start, stated.get("left")))
            food["explicitAmount"] = False
            if i in paired and "left" not in stated and item.portion.left > 0:
                estimated_left.append(f"{food['name'][:24]}约吃了{food['amount']:g}克")
        elif start and "left" in stated and item.unit == "g" and item.name in DENSITY:
            rescale(food, *net(Portion(before=start, waste=0, left=stated["left"])))
            food["explicitAmount"] = False
        elif i in paired or (
            start and ("left" in stated or (len(req.photos) > 1 and not groups))
        ):
            raise ValueError(
                f"第{i}项{item.name}餐前后对照缺少该菜的 portion，请补齐 before、waste、left。"
            )
        elif allow and item.measures and item.unit == "g" and not item.officialCount:
            grams = estimate(item, text, state, req.day)
            if grams is not None:
                rescale(food, grams, f"综合份量证据估计约{grams:g}g。")
    return estimated_left, used_net
