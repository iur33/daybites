"""Use a source only when it describes the serving. Never infer a ledger row here."""

import re
import unicodedata

from ..context import MEALS
from ..domain.catalog import Portion
from ..domain.journal import convert
from ..domain.mentions import MEAL_ALIASES
from ..domain.rice import is_plain_rice, reference_answer
from ..domain.units import key
from ..domain.variants import described_poultry, poultry
from ..infrastructure.catalog import catalog
from ..schema import Nutrition

QUESTION = re.compile(
    r"(?:请问|查一下|查查|查)?(.{1,100}?)(?:的?热量(?:是|有)?多少|(?:是|有)?多少(?:热量|大卡|千卡|卡路里|卡|kcal)|的?热量)"
)
GRAMS = re.compile(r"(\d{1,5}(?:\.\d{1,3})?)(?:克|g)")
EXTRA = re.compile(
    r"蜜汁|酱|裹粉|照烧|油炸|红烧|刷油|淋油|加油|加糖|腌制|带骨|含骨|皮没吃|没吃皮|不确定|看不清|假设|可能|猜测"
)
STATED = re.compile(
    r"\d\s*(?:千卡|大卡|千焦|kcal|kj|克蛋白|克脂肪|克碳水)", re.IGNORECASE
)


def split_size(text):
    if re.search(r"[-+~～至到负或]|\d\s*[/－–—]\s*\d", text):
        return "", None
    match = GRAMS.search(text)
    if not match:
        return text, None
    name = text[: match.start()] + text[match.end() :]
    if (
        (match.start() and text[match.start() - 1] in ".0123456789")
        or GRAMS.search(name)
        or not 0 < float(match[1]) <= 50000
    ):
        return "", None
    return name, float(match[1])


def personal(state, name):
    products = [
        p
        for p in state["products"]
        if key(name) in {key(n) for n in (p["name"], *p["aliases"])}
    ]
    if products:
        return products
    return [
        {
            "name": d["name"],
            "source": "estimate",
            "category": "food",
            "basis": {"amount": 100, "unit": "g", "nutrition": d["fixed"]},
        }
        for d in state["dishes"]
        if key(name) == key(d["name"]) and d.get("fixed")
    ]


def serving(name, grams, state):
    if hits := personal(state, name):
        if len(hits) != 1 or hits[0]["basis"]["unit"] != "g":
            return None
        item = hits[0]
        return {
            "name": item["name"],
            "basis": item["basis"],
            "source": item["source"],
            "category": item["category"],
            "amount": grams,
            "unit": "g",
            "explicitAmount": True,
            "weight": "unknown",
            "fromLibrary": True,
            "nutrition": convert(item["basis"], grams, "g"),
            "note": "按个人食品库或固定做法换算。",
        }
    if any(key(d["name"]) == key(name) and d.get("recipe") for d in state["dishes"]):
        return None
    if ref := catalog().match(name):
        return Portion(code=ref.code, gross=grams).food(catalog().items, name=name)


def reference_query(text, state):
    """Answers are read-only, even when a quantity is supplied."""
    text = key(unicodedata.normalize("NFKC", text)).rstrip("?。!")
    match = QUESTION.fullmatch(text)
    if not match or re.search("今天|刚才|吃了|记录|账本|这顿|昨天|我|草稿|上次", text):
        return None
    name, grams = split_size(match[1])
    if grams:
        name = name.removeprefix("的")
    if not name or len(name) > 100:
        return None
    if (
        is_plain_rice(name)
        and not personal(state, name)
        and (reply := reference_answer(text))
    ):
        return reply
    if "碗" in name:
        return reference_answer(text)
    grams = grams or 100
    try:
        food = serving(name, grams, state)
    except ValueError:
        return "请核对份量是否合适。"
    if food:
        kcal = food["nutrition"].get("kcal")
        if kcal is not None:
            return f"{food['name']} {grams:g} 克约 {kcal:g} 千卡。{food['note']}"
        return "这条个人食品记录没有热量数据。"
    if personal(state, name):
        return "请按个人食品库的单位和标签换算。"
    alternatives = catalog().alternatives(name)
    parsed = poultry(name)
    if len(name) >= 2 and not parsed and not alternatives:
        # Full sample names can answer questions outside the curated set.
        # A fuzzy search hit never becomes an automatic meal entry.
        alternatives = [r for r in catalog().search(name) if key(r.title) == key(name)]
    if alternatives:
        values = "，".join(
            f"{r.title}约 {r.values['kcal'] * grams / 100:g} 千卡（{r.source}）"
            for r in alternatives[:3]
        )
        return f"按可食部分 {grams:g} 克列出参考做法，{values}。请核对具体条目和配料。"
    if parsed:
        method, rest = parsed.method, parsed.remainder
        if rest and not re.fullmatch("带骨|含骨|蜜汁|刷油|加油", rest):
            return None
        if "骨" in rest:
            return "请扣除骨头和剩下没吃的部分，再按可食重量计算。可以在草稿里分别填总重和扣除重量。"
        if not method:
            return (
                "请补充是烤、炖、炸还是生重，以及是否吃皮。也可以在草稿里直接选择做法。"
            )
        options = catalog().search(name)
        values = "，".join(
            f"{r.title}约 {r.values['kcal'] * grams / 100:g} 千卡" for r in options
        )
        if values:
            return f"按可食部分 {grams:g} 克估算，{values}。按 USDA 参考做法换算，未另加油和酱料。"
    return None


def needs_choice(name):
    if catalog().alternatives(name):
        return True
    if data := poultry(name):
        method, rest = data.method, data.remainder
        return bool(method and rest in ("", "含骨", "带骨", "带骨重", "蜜汁", "刷油"))
    return False


def pending_food(name, grams):
    bone = bool(re.search("带骨|含骨", name))
    return {
        "name": name,
        "unit": "g",
        "amount": grams,
        "category": "food",
        "weight": "bone_in" if bone else "unknown",
        "source": "estimate",
        "nutrition": Nutrition().model_dump(),
        "explicitAmount": True,
        "note": "有多种参考做法。请核对部位、做法和可食部分，再换算营养。",
    }


def relevant_habit(text, habits):
    """Only bypass a saved preference when its meal scope is disjoint."""

    def meals(raw):
        for word, label in MEAL_ALIASES.items():
            raw = raw.replace(word, label)
        return {meal for meal in MEALS.values() if meal in raw}

    requested = meals(text)
    return any(
        not requested or not (scope := meals(h)) or scope & requested for h in habits
    )


def catalog_meal(req, state):
    """A single meal with explicit gram weights. Never accept a partial list."""
    if (
        req.draft
        or req.photos
        or req.pendingEdit
        or relevant_habit(req.text, state.get("habits", []))
    ):
        return None
    text = key(unicodedata.normalize("NFKC", req.text)).rstrip("。!")
    text = re.sub(
        r"^(?:今天)?(?:(?:早餐|午餐|晚餐|加餐):?)?(?:我?吃了|我?喝了)?", "", text
    )
    if re.search(r"[?！!]|不要|别记|查询|试算|如果|假设|确认", text):
        return None
    parts = re.split("[,、+]|还有|以及|和", text)
    if not 1 <= len(parts) <= 20:
        return None
    foods = []
    pending = []
    for part in parts:
        name, grams = split_size(part)
        if not grams or not name or len(name) > 100:
            return None
        try:
            food = serving(name, grams, state)
        except ValueError:
            return None
        if not food:
            if (
                personal(state, name)
                or any(key(d["name"]) == key(name) for d in state["dishes"])
                or not needs_choice(name)
            ):
                return None
            food = pending_food(name, grams)
            pending.append(name)
        foods.append(food)
    return {
        "action": "update",
        "foods": foods,
        "offers": [],
        "reply": (
            "请点「核对做法」补充"
            + "、".join(pending[:3])
            + "的营养。没有确定的条目先留空。"
            if pending
            else "已按食品参考值换算，请核对草稿的做法和可食重量。"
        ),
    }


def apply_catalog(food, state, text, has_label):
    """Resolve precisely described estimates after photo net-weight and personal rules."""
    name = food["name"]
    if (
        has_label
        or is_plain_rice(name)
        or food.get("fromLibrary")
        or food.get("differentRecipe")
        or food.get("basis")
        or food.get("partialSoup")
        or food.get("estimateRange")
        or food.get("weight") == "bone_in"
        or food["source"] != "estimate"
        or food["unit"] != "g"
        or not food.get("amount")
        or STATED.search(text)
        or EXTRA.search(text + " " + food["note"])
        or any(key(name) == key(d.name) and (d.fixed or d.recipe) for d in state.dishes)
        or any(
            key(name) in {key(n) for n in (p.name, *p.aliases)} for p in state.products
        )
    ):
        return False
    ref = catalog().match(described_poultry(name, food["note"]))
    if not ref:
        return False
    if food.get("weight") in {"raw", "cooked"} and ref.state not in (
        "unknown",
        food["weight"],
    ):
        return False
    try:
        calculated = Portion(code=ref.code, gross=food["amount"]).food(catalog().items)
    except ValueError:
        return False
    for field in ("weight", "basis", "nutrition", "catalog"):
        food[field] = calculated[field]
    food["note"] = (calculated["note"] + "。" + food["note"])[:300]
    return True
