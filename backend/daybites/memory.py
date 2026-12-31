"""Apply confirmed references and return consent candidates without saving them."""

import re
from typing import Literal

from pydantic import BaseModel, StrictBool, StrictInt

from .domain.draft_evidence import serving_units
from .portion import rescale
from .schema import Amount, Basis, Name, Number, Nutrition
from .tools import key, scaled


class Label(BaseModel):
    status: Literal["label"]
    name: Name
    amount: Amount
    unit: Literal["g", "mL"]
    energy: Number
    energyUnit: Literal["kJ", "kcal"]
    carbs: Number
    fat: Number
    protein: Number
    sodiumMg: Number | None = None
    fiberG: Number | None = None
    portionSize: Amount | None = None
    portionUnit: str | None = None
    intake: Amount | None = None
    intakeUnit: Literal["g", "mL", "份"] | None = None
    item: StrictInt | None = None
    partialSoup: StrictBool = False
    modified: StrictBool = False

    def basis(self, req):
        kcal = self.energy / (4.184 if self.energyUnit == "kJ" else 1)
        macros = self.carbs + self.protein + self.fat
        expected = 4 * macros + 5 * self.fat
        if (
            not self.name.strip()
            or (
                self.unit == "g"
                and (macros > 1.05 * self.amount or kcal > 9.5 * self.amount)
            )
            or abs(expected - kcal) > max(15, 0.3 * kcal)
        ):
            raise ValueError
        if not req.photos:
            text = key(req.text).replace("每百", "每100")
            if key(self.name) not in text or not re.search(
                r"每"
                + re.escape(format(self.amount, "g"))
                + (r"(?:克|g)" if self.unit == "g" else r"(?:毫升|ml)"),
                text,
            ):
                raise ValueError
            for field, value in [
                ("蛋白质", self.protein),
                ("脂肪", self.fat),
                ("碳水(?:化合物)?", self.carbs),
                ("钠", self.sodiumMg),
                ("膳食纤维", self.fiberG),
            ]:
                if value is not None and not any(
                    float(x) == value
                    for x in re.findall(field + r"[:：]?(\d+(?:\.\d+)?)", text)
                ):
                    raise ValueError
            units = "千焦|kj" if self.energyUnit == "kJ" else "千卡|大卡|kcal"
            if not any(
                float(x) == self.energy
                for x in re.findall(r"(\d+(?:\.\d+)?)(?:" + units + ")", text)
            ):
                raise ValueError
        return Basis(
            amount=self.amount,
            unit=self.unit,
            portionSize=self.portionSize,
            portionUnit=self.portionUnit,
            nutrition=Nutrition(
                kcal=round(kcal, 4),
                carbs=self.carbs,
                protein=self.protein,
                fat=self.fat,
                sodiumMg=self.sodiumMg,
                fiberG=self.fiberG,
            ),
        )


def products(state, name):
    return [p for p in state.products if key(name) in map(key, [p.name, *p.aliases])]


def apply(food, basis, source):
    if basis.unit != food["unit"] or basis.nutrition.kcal is None:
        return
    food.update(
        nutrition=scaled(basis.nutrition.model_dump(), food["amount"] / basis.amount),
        source=source,
        note=f"按{basis.amount:g}{basis.unit}基准换算。",
    )


def verify_label(req, state, pred, foods, raw, offers):
    label = Label.model_validate(raw)
    basis = label.basis(req)
    if not products(state, label.name):
        offers.append(
            {"kind": "label", "name": label.name, "basis": basis.model_dump()}
        )
    if label.modified or not label.item or not 1 <= label.item <= len(foods):
        return
    food = foods[label.item - 1]
    if pred.foods[label.item - 1].differentRecipe or key(food["name"]) != key(
        label.name
    ):
        return
    if (
        label.intake
        and label.intakeUnit
        and not pred.foods[label.item - 1].explicitAmount
        and not pred.foods[label.item - 1].portion
        and food["name"] not in serving_units(req.text, [f["name"] for f in foods])
    ):
        if label.intakeUnit == "份" and basis.portionSize:
            amount = label.intake * basis.portionSize
        elif label.intakeUnit == basis.unit:
            amount = label.intake
        else:
            return
        if not 0 < amount <= 50000:
            raise ValueError
        food.update(amount=amount, unit=basis.unit)
    apply(food, basis, "label")
    if label.partialSoup:
        food["nutrition"]["sodiumMg"] = None
        food["partialSoup"] = True


FREQUENCY = re.compile(
    "平时|习惯|通常|一般|每次|一直|从来|以后|向来|一向|总是|长期|长久以来|经常"
)
PREFERENCE = re.compile(
    "去皮|去骨|去冰|只[吃喝]|[不无少多][吃喝加放]|[无少多低高][糖盐油脂辣冰]|"
    "(?:油|盐|糖|冰|辣|酱料).{0,6}(?:很少|少放|多放|很少放|不用|不放|多一点|少一点)"
)


def habit_offer(req, state, habit):
    """Quote the user. A generated paraphrase must never invert a preference."""
    if not isinstance(habit, dict):
        return None
    quote = habit.get("quote")
    if not isinstance(quote, str) or not quote.strip() or quote not in req.text:
        return None
    if not FREQUENCY.search(quote) or not PREFERENCE.search(quote):
        return None
    if re.search(
        "今天|这次|这顿|刚才|他|她|朋友|同事|同桌|勺|克|[？?]|没(?:有)?说|不是|"
        "(?:别|不要|无需|不用|不想)(?:再)?(?:记|保存|入库)",
        req.text,
    ):
        return None
    text = quote.strip().removeprefix("记住").removeprefix("我").strip()
    # Retain an older client's compact wording only for the unambiguous
    # subject + food + preparation form. Preserve every negative qualifier.
    preparation = re.fullmatch(r"(?:平时|通常|每次)吃(.+?)都(去皮|去骨|去冰)", text)
    if preparation and habit.get("text") == "".join(preparation.groups()):
        text = habit["text"]
    if not 1 <= len(text) <= 100 or text in state.habits:
        return None
    return {"kind": "habit", "text": text, "quote": quote}


SCOOP = r"(\d+(?:\.\d+)?)\s*勺"
RATIO = SCOOP + r"\s*(?:是|等于|约|=)?\s*(\d+(?:\.\d+)?)\s*(?:克|g)"


def scoops(req, state, food, offers):
    if food["unit"] != "g":
        return
    name = food["name"]
    ratio = re.search(RATIO, req.text, re.IGNORECASE)
    count = re.search(SCOOP, re.sub(RATIO, "", req.text, flags=re.IGNORECASE))
    if not ratio and re.search(r"\d\s*(克|g)", req.text, re.IGNORECASE):
        return
    if ratio and not count and len(req.draft) == 1 and req.draft[0].name == name:
        count = next(
            (
                m
                for t in reversed(req.recent)
                if t.day == req.windowDay
                and name in t.ask
                and (m := re.search(SCOOP, t.ask))
            ),
            None,
        )
    saved = next((m for m in state.measures if m.name == name), None)
    if ratio:
        n, g = map(float, ratio.groups())
        if not (0 < n <= 50000 and 0 < g <= 50000):
            return
        if not saved or abs(saved.grams / saved.scoops - g / n) > 0.01:
            offers.append({"kind": "measure", "name": name, "scoops": n, "grams": g})
    elif saved:
        n, g = saved.scoops, saved.grams
    else:
        return
    if count:
        amount = round(float(count[1]) * g / n, 1)
        rescale(food, amount, f"按{n:g}勺{g:g}g换算。")


def personalize(req, state, pred, foods, offers):
    habit = habit_offer(req, state, pred.habit)
    if habit:
        offers.append(habit)
    for item, food in zip(pred.foods if foods else [], foods, strict=True):
        if item.differentRecipe or pred.hasLabel:
            continue
        if len(foods) == 1:
            scoops(req, state, food, offers)
        matches = products(state, item.name)
        dishes = [d for d in state.dishes if d.name == item.name]
        if len(matches) == 1 and matches[0].source == "label" and matches[0].basis:
            apply(food, matches[0].basis, "library")
        elif not matches and len(dishes) == 1 and dishes[0].fixed:
            dish = dishes[0]
            if (
                dish.serving
                and not req.photos
                and not req.draft
                and len(foods) == 1
                and not item.explicitAmount
                and not re.search(r"\d|半|一份|两份", req.text)
            ):
                rescale(food, dish.serving.amount * dish.serving.grams, "默认份量")
            apply(food, Basis(unit="g", amount=100, nutrition=dish.fixed), "fixed")
        elif (
            not matches
            and not dishes
            and item.dish == "new"
            and not re.search(r"\d+\s*(克|g|毫升)", item.name)
        ):
            offers.append({"kind": "dish", "name": item.name})
