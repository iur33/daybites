"""Client-facing ledger protocol and deterministic mutations on a private copy."""

import json
import re
import unicodedata
from copy import deepcopy
from datetime import UTC, date, datetime
from hashlib import sha256
from uuid import UUID, uuid4

from pydantic import StrictBool, TypeAdapter

from ..context import encode
from ..schema import (
    Amount,
    Meal,
    Measure,
    Name,
    Nutrition,
    Percent,
    Serving,
    Snapshot,
)
from .catalog import Portion
from .units import (
    AMOUNT_FIELD,
    BATCH_OPS,
    batch_operation,
    key,
    requested_amount,
    scaled,
)

UNITS = [
    "g",
    "mL",
    "份",
    "杯",
    "瓶",
    "个",
    "碗",
    "颗",
    "勺",
    "片",
    "块",
    "袋",
    "包",
    "根",
    "条",
    "盒",
    "粒",
    "罐",
]
FIELDS = list(Nutrition.model_fields)


class LedgerError(ValueError):
    """Validation conflict translated to an HTTP response by the web adapter."""

    def __init__(self, status_code, detail):
        self.status_code = status_code
        self.detail = detail
        super().__init__("ledger validation")


def uid():
    return str(uuid4())


def require(condition, message="参数无效", status=400):
    if not condition:
        raise LedgerError(status, message)


def valid_day(day):
    require(isinstance(day, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day))
    return date.fromisoformat(day).isoformat()


def meal(m):
    return TypeAdapter(Meal).validate_python(m)


def uuid(v):
    require(isinstance(v, str))
    return str(UUID(v))


def name(v):
    require(isinstance(v, str) and v.strip())
    return TypeAdapter(Name).validate_python(v.strip())


def empty():
    return {
        "entries": [],
        "skipped": [],
        "goals": {"kcal": None, "carbs": None, "protein": None, "fat": None},
        "products": [],
        "suggestions": [],
        "dishes": [],
        "habits": [],
        "measures": [],
        "estimateSettings": {"protein": 50, "kcal": 50},
    }


def find(items, identity):
    found = next((e for e in items if e["id"] == identity), None)
    require(found, "记录已变化，请刷新", 409)
    return found


def nutrition(value):
    require(all(k in value for k in FIELDS[:4]))
    return Nutrition.model_validate(value).model_dump(exclude_unset=True)


def basis(b):
    require(b["unit"] in UNITS)
    out = {
        "amount": TypeAdapter(Amount).validate_python(b["amount"]),
        "unit": b["unit"],
        "nutrition": nutrition(b["nutrition"]),
    }
    if p := b.get("portion"):
        require(b["unit"] in UNITS[:2] and p["unit"] in UNITS[2:])
        out["portion"] = {
            "unit": p["unit"],
            "size": TypeAdapter(Amount).validate_python(p["size"]),
            "estimated": p.get("estimated") is True,
        }
    return out


def product(p):
    require(
        p["source"] in ("estimate", "label")
        and p["category"] in ("snack", "food", "drink", "supplement")
    )
    aliases = TypeAdapter(list[Name]).validate_python(p["aliases"])
    require(len(aliases) <= 10)
    b = basis(p["basis"])
    require(any(x is not None for x in b["nutrition"].values()))
    return {
        "id": uid(),
        "name": name(p["name"]),
        "aliases": aliases,
        "category": p["category"],
        "source": p["source"],
        "basis": b,
    }


def convert(b, amount, unit):
    if unit != b["unit"]:
        require(unit == b.get("portion", {}).get("unit"), "换算单位不匹配")
        amount *= b["portion"]["size"]
    return scaled(b["nutrition"], amount / b["amount"])


def food(f):
    require(
        f["unit"] in UNITS
        and f["category"] in ("food", "drink", "supplement", "snack")
        and f["weight"] in ("unknown", "cooked", "raw", "bone_in")
        and f["source"] in ("manual", "estimate", "label", "official")
    )
    require(isinstance(f["note"], str) and len(f["note"]) <= 300)
    out = {k: f[k] for k in ("unit", "category", "weight", "source", "note")}
    out.update(
        name=name(f["name"]),
        amount=TypeAdapter(Amount | None).validate_python(f["amount"]),
        nutrition=nutrition(f["nutrition"]),
    )
    for k in (
        "explicitAmount",
        "fromLibrary",
        "partialSoup",
        "skipDish",
        "differentRecipe",
    ):
        if k in f:
            out[k] = TypeAdapter(StrictBool).validate_python(f[k])
    out.setdefault("explicitAmount", False)
    if f.get("basis"):
        require(out["amount"])
        out["basis"] = basis(f["basis"])
        adjusted = convert(out["basis"], out["amount"], out["unit"])
        out["nutrition"] = {
            k: v if v is not None else out["nutrition"].get(k)
            for k, v in adjusted.items()
        }
    if f.get("catalog"):
        portion = Portion.model_validate(f["catalog"])
        require(
            out.get("basis")
            and out["unit"] == out["basis"]["unit"] == "g"
            and out["basis"]["amount"] == portion.total
            and out["source"] == "estimate",
            "食物与参考份量不一致，请重新选择做法",
        )
        out["catalog"] = portion.model_dump(exclude_defaults=True)
    if out.get("partialSoup"):
        out["nutrition"]["sodiumMg"] = None
    for k in ("research", "estimateRange", "official"):
        if f.get(k):
            if k == "official":
                require(f[k]["url"].startswith("https://"))
            out[k] = f[k]
    return out


def recorded(state, d):
    return [e for e in state["entries"] if e["day"] == d and e["status"] == "recorded"]


def snapshot(rows):
    return [
        [
            e["id"],
            e["meal"],
            e["name"],
            e["amount"],
            e["unit"],
            *[e["nutrition"].get(k) for k in FIELDS],
        ]
        for e in rows
    ]


def context_state(s):
    items = []
    for e in s["entries"]:
        items.append(
            {
                **{
                    k: e[k]
                    for k in (
                        "name",
                        "day",
                        "id",
                        "meal",
                        "amount",
                        "unit",
                        "nutrition",
                        "status",
                        "explicitAmount",
                        "note",
                        "source",
                        "fromLibrary",
                    )
                    if k in e
                },
                "official": bool(e.get("official")),
            }
        )
    products = []
    for p in s["products"]:
        b = p["basis"]
        spec = {k: b[k] for k in ("nutrition", "amount", "unit")}
        if portion := b.get("portion"):
            spec.update(portionUnit=portion["unit"], portionSize=portion["size"])
        products.append(
            {
                **{k: p[k] for k in ("name", "source", "aliases")},
                "basis": spec if b["unit"] in ("g", "mL") else None,
            }
        )
    return Snapshot(
        entries=items,
        products=products,
        measures=s["measures"],
        habits=s["habits"],
        goals=s["goals"],
        dishes=[
            {k: v for k, v in d.items() if k in ("name", "recipe", "serving", "fixed")}
            for d in s["dishes"]
        ],
        kcalPercent=s["estimateSettings"]["kcal"],
        proteinPercent=s["estimateSettings"]["protein"],
    )


def view(state, day):
    v = deepcopy(state)
    for field in ("entries", "skipped"):
        v[field] = [e for e in v[field] if e["day"] == day]
    for d in v["dishes"]:
        for e in reversed(state["entries"]):
            if (
                e["status"] == "recorded"
                and e["unit"] == "g"
                and e["amount"]
                and e["nutrition"]["kcal"] is not None
                and not e.get("fromLibrary")
                and e["source"] not in ("label", "official")
                and (key(e["name"]) == key(d["name"]) or d.get("sampleId") == e["id"])
            ) and e["nutrition"]["kcal"] <= 9.5 * e["amount"]:
                d["sample"] = {
                    "day": e["day"],
                    "id": e["id"],
                    "grams": e["amount"],
                    "nutrition": scaled(e["nutrition"], 100 / e["amount"]),
                }
                break
    return {**v, "day": day}


def canonical(text):
    x = unicodedata.normalize("NFKC", text).lower()
    x = re.sub(
        r"\d+(?:\.\d+)?\s*(kg|ml|克|毫升|g|大卡|千卡|kcal)|[\W_]|去皮|带皮|去骨|带骨|可食部|熟重|生重|大份|小份|大碗|小碗",
        "",
        x,
    )
    x = re.sub(r"^(一|半|两|\d+)(大|小|中)?(碗|份|杯|个|盒|盘)", "", x)
    x = re.sub("^(白米饭|熟米饭|白饭)$", "米饭", x)
    return re.sub("^(水煮蛋|水煮鸡蛋|煮鸡蛋)$", "鸡蛋", x).replace("水饺", "饺子")


def similar(a, b):
    a, b = sorted((canonical(a), canonical(b)), key=len)
    if a == b:
        return True
    if len(a) < 2:
        return False
    if b.endswith(a) and (len(a) >= 3 or len(b) <= len(a) + 3):
        return True
    if len(a) < 4 or a[-1] != b[-1] or len(b) - len(a) > 2:
        return False
    n = 0
    while n < len(a) and a[n] == b[n]:
        n += 1
    m = 0
    while m < len(a) - n and a[-1 - m] == b[-1 - m]:
        m += 1
    return n + m == len(a) or (n > 0 and len(a) >= 5 and n + m == len(a) - 1)


def save(s, m):
    day = valid_day(m["day"])
    meal(m["meal"])
    require(m["status"] in ("recorded", "trial") and 1 <= len(m["changes"]) <= 20)
    groups = {}
    pairs = []
    added = []

    def compact(e):
        return {
            **{k: e[k] for k in ("name", "amount", "unit")},
            "kcal": e["nutrition"]["kcal"],
        }

    for i, c in enumerate(m["changes"]):
        f = food(c["food"])
        target = meal(c["food"].get("mealHint", m["meal"]))
        previous = find(s["entries"], uuid(c["entryId"])) if c["entryId"] else None
        require(
            not previous
            or previous["status"] == m["status"]
            and previous["id"] not in added
        )
        if not previous and m["status"] == "recorded" and "duplicateCheck" in m:
            for e in recorded(s, day):
                if target == e["meal"] and similar(f["name"], e["name"]):
                    pairs.append(
                        {
                            "meal": target,
                            "index": i,
                            "recorded": e["id"] not in added,
                            "incoming": compact(f),
                            "previous": compact(e),
                        }
                    )
        entry = {
            **f,
            "meal": target,
            "day": day,
            "status": m["status"],
            "groupId": groups.setdefault(target, uid()),
            "id": uid(),
            "createdAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        if previous:
            for k in ("id", "createdAt", "groupId"):
                if (
                    k != "groupId"
                    or previous["status"] != "trial"
                    or (previous["day"], previous["meal"]) == (day, target)
                ):
                    entry[k] = previous[k]
            s["entries"][s["entries"].index(previous)] = entry
        else:
            s["entries"].append(entry)
        added.append(entry["id"])
        if (
            (c.get("askToRemember") or f["source"] == "label")
            and m["status"] == "recorded"
            and not m.get("handledReferences")
            and f.get("basis")
            and not any(key(p["name"]) == key(f["name"]) for p in s["products"])
        ):
            s["suggestions"].append(
                {
                    "id": entry["id"],
                    "name": f["name"],
                    "aliases": c.get("aliases", []),
                    "basis": f["basis"],
                    "category": f["category"],
                    "source": "label" if f["source"] == "label" else "estimate",
                }
            )
    if pairs:
        token = sha256(encode([day, pairs]).encode()).hexdigest()
        if m.get("duplicateCheck") != token:
            raise LedgerError(
                409,
                {"duplicates": pairs, "token": token, "error": "可能重复计入，请核对"},
            )
    if m["status"] == "recorded":
        choices = m.get("dishChoices")
        if choices is None and m.get("collectDishes"):
            existing = {key(d["name"]) for d in s["dishes"] + s["products"]}
            choices = []
            for c in m["changes"]:
                f = c["food"]
                if not (
                    f.get("fromLibrary")
                    or f.get("skipDish")
                    or f["source"] in ("label", "official")
                    or key(f["name"]) in existing
                ):
                    choices.append({"name": f["name"], "fix": False})
                    existing.add(key(f["name"]))
        fresh = []
        for choice in choices or []:
            matches = [
                e
                for e in s["entries"]
                if e["id"] in added and key(e["name"]) == key(choice["name"])
            ]
            require(
                matches
                and not any(
                    key(d["name"]) == key(choice["name"])
                    for d in s["dishes"] + fresh + s["products"]
                ),
                "菜名已变更",
                409,
            )
            e = matches[0]
            d = {"name": e["name"]}
            if choice["fix"]:
                require(
                    len(matches) == 1
                    and e["unit"] == "g"
                    and e["amount"]
                    and e["nutrition"]["kcal"] is not None
                    and e["nutrition"]["kcal"] <= 9.5 * e["amount"]
                )
                d["fixed"] = scaled(e["nutrition"], 100 / e["amount"])
                if e.get("catalog") and e.get("note"):
                    d["recipe"] = e["note"][:120]
            fresh.append(d)
        s["dishes"] = fresh + s["dishes"]
    return added


def revision(s, m):
    op = m["revision"]
    ids = m["entryIds"]
    day = valid_day(m["day"])
    require(1 <= len(ids) <= 200 and len(ids) == len(set(ids)))
    if op["op"] in BATCH_OPS:
        edits = op["edits"]
        require(len(edits) == len(ids) <= 20 and {e["id"] for e in edits} == set(ids))
        require(op["op"] == batch_operation(edits), "批量修改的单位与操作类型不一致")
        snaps = op["snapshots"]
    else:
        require(op["op"] in ("move", "delete", "replace", *AMOUNT_FIELD.values()))
        resize = op["op"] in AMOUNT_FIELD.values()
        if resize or op["op"] == "replace":
            require(len(ids) == 1)
        require(resize == (op.get("amount") is not None))
        edits = [
            {
                "id": i,
                "remove": op["op"] == "delete",
                **({op["op"]: op["amount"]} if resize else {}),
                "meal": op.get("meal"),
            }
            for i in ids
        ]
        snaps = {day: m["snapshot"]}
    validated = set()
    for change in edits:
        e = find(s["entries"], change["id"])
        require(e["status"] == "recorded")
        target = valid_day(change.get("day", e["day"]))
        require(max(e["day"], target) <= day)
        for d in (e["day"], target):
            if d not in validated:
                require(
                    d in snaps and json.loads(snaps[d]) == snapshot(recorded(s, d)),
                    "账本已变动",
                    409,
                )
                validated.add(d)
        try:
            amount = requested_amount(change, e["unit"])
        except ValueError as exc:
            raise LedgerError(400, str(exc)) from exc
        if change.get("remove") is True:
            require(amount is None and not change.get("day") and not change.get("meal"))
            s["entries"].remove(e)
        elif op["op"] == "replace":
            s["entries"][s["entries"].index(e)] = {
                **{
                    k: e[k]
                    for k in ("id", "createdAt", "groupId", "meal", "day", "status")
                },
                **food(op["food"]),
            }
        else:
            e["day"] = target
            if change.get("meal") is not None:
                e["meal"] = meal(change["meal"])
            if amount is not None:
                amount = TypeAdapter(Amount).validate_python(amount)
                require(e["amount"])
                e.setdefault(
                    "basis",
                    {
                        "amount": e["amount"],
                        "unit": e["unit"],
                        "nutrition": e["nutrition"],
                    },
                )
                adjusted = convert(e["basis"], amount, e["unit"])
                extra = scaled(e["nutrition"], amount / e["amount"])
                e["nutrition"] = {
                    k: v if v is not None else extra.get(k) for k, v in adjusted.items()
                }
                if e.get("partialSoup"):
                    e["nutrition"]["sodiumMg"] = None
                e.update(amount=amount, explicitAmount=True)
    return ids


def memory(s, m):
    k = m["kind"]
    if k == "goals":
        require(all(k in m["goals"] for k in FIELDS[:4]))
        s["goals"] = Snapshot(goals=m["goals"]).goals
    elif k == "estimateSettings":
        s[k] = {
            field: TypeAdapter(Percent).validate_python(m["settings"][field])
            for field in ("kcal", "protein")
        }
    elif k == "habit":
        text = name(m["text"])
        old = m.get("previous", text)
        if "previous" in m:
            require(old in s["habits"], "习惯已更改", 409)
        s["habits"] = [v for v in s["habits"] if v not in (old, text)]
        if not TypeAdapter(StrictBool).validate_python(m["remove"]):
            s["habits"].append(text)
        require(len(s["habits"]) <= 30)
    elif k == "measure":
        value = Measure.model_validate(m["value"]).model_dump()
        prev = m.get("previous")
        current = next(
            (v for v in s["measures"] if key(v["name"]) == key(value["name"])), None
        )
        require(current == prev and (not m["remove"] or current), "换算已更改", 409)
        s["measures"] = [
            v for v in s["measures"] if v != prev and v["name"] != value["name"]
        ]
        if not TypeAdapter(StrictBool).validate_python(m["remove"]):
            s["measures"].append(value)
    elif k == "dish":
        d = next(v for v in s["dishes"] if v["name"] == m["name"])
        op = m["op"]
        if op == "forget":
            s["dishes"].remove(d)
        elif op == "unfix":
            for field in ("fixed", "serving", "recipe"):
                d.pop(field, None)
        elif op == "fix":
            sample = view(s, "")["dishes"][s["dishes"].index(d)].get("sample")
            require(
                sample
                and sample["id"] == m["sampleId"]
                and all(
                    m["expected"].get(k) == sample["nutrition"].get(k) for k in FIELDS
                ),
                "参考数据已变动",
                409,
            )
            d.update(sampleId=sample["id"], fixed=sample["nutrition"])
        elif op in ("rename", "edit"):
            previous = view(s, "")["dishes"][s["dishes"].index(d)].get("sample")
            if previous:
                d["sampleId"] = previous["id"]
            d["name"] = name(m["newName"])
            require(
                not re.search(r"[\r\n]|https?://", d["name"], re.IGNORECASE)
                and not any(
                    key(d["name"]) in map(key, [p["name"], *p["aliases"]])
                    for p in s["products"]
                )
            )
            s["dishes"].remove(d)
            s["dishes"].insert(0, d)
            require(sum(key(x["name"]) == key(d["name"]) for x in s["dishes"]) == 1)
            if op == "edit":
                for f in ("fixed", "serving", "recipe"):
                    d.pop(f, None)
                if m["fixed"]:
                    n = nutrition(m["fixed"])
                    require(
                        n["kcal"] is not None
                        and n["kcal"] <= 950
                        and all(
                            (n.get(k) or 0) <= 100
                            for k in ("protein", "fat", "carbs", "fiberG")
                        )
                    )
                    d["fixed"] = n
                if m.get("serving"):
                    v = Serving.model_validate(m["serving"])
                    require(
                        m["fixed"]
                        and v.amount * v.grams <= 50000
                        and v.unit in UNITS
                        and (v.unit != "g" or v.grams == 1)
                    )
                    d["serving"] = v.model_dump()
                if m.get("recipe"):
                    require(len(m["recipe"]) <= 120)
                    d["recipe"] = m["recipe"]
        else:
            require(False)
    elif k == "forget":
        s["products"].remove(find(s["products"], m["productId"]))
    elif k in ("remember", "acceptReference", "answerSuggestion"):
        if k == "answerSuggestion":
            p = find(s["suggestions"], m["entryId"])
            s["suggestions"].remove(p)
            if not TypeAdapter(StrictBool).validate_python(m["accept"]):
                return
            products = [p]
        else:
            products = m["products"] if k == "remember" else [m["product"]]
        require(1 <= len(products) <= 20)
        if m.get("productId"):
            require(len(products) == 1)
            s["products"].remove(find(s["products"], m["productId"]))
        for item in products:
            p = product(item)
            if m.get("productId"):
                p["id"] = m["productId"]
            if m.get("official"):
                require(m["official"]["url"].startswith("https://"))
                p["official"] = m["official"]
            old = next(
                (v for v in s["products"] if key(v["name"]) == key(p["name"])), None
            )
            if k == "acceptReference":
                require(
                    p["source"] == "label"
                    and not any(
                        key(p["name"]) in map(key, [x["name"], *x["aliases"]])
                        for x in s["products"]
                    ),
                    "已有同名食品",
                    409,
                )
            if old:
                p["aliases"] = list(dict.fromkeys(old["aliases"] + p["aliases"]))[:10]
                require(not m.get("productId"), "品名重复", 409)
                p["id"] = old["id"]
                s["products"].remove(old)
            s["products"].insert(0, p)
    else:
        require(False)


def mutate(s, m):
    k = m["kind"]
    changed = []
    if k == "save":
        changed = save(s, m)
    elif k == "reviseDay":
        changed = revision(s, m)
    elif k in ("delete", "confirm"):
        e = find(s["entries"], m["entryId"])
        if k == "delete":
            s["entries"].remove(e)
        elif e["status"] == "trial":
            for x in s["entries"]:
                if x["groupId"] == e["groupId"]:
                    x["status"] = "recorded"
    elif k in ("skip", "deleteMeal"):
        d, t = valid_day(m["day"]), meal(m["meal"])
        rows = [e for e in recorded(s, d) if e["meal"] == t]
        if k == "deleteMeal":
            require(
                rows and sorted(e["id"] for e in rows) == sorted(m["entryIds"]),
                "餐次已变化",
                409,
            )
            s["entries"] = [e for e in s["entries"] if e not in rows]
        else:
            flag = {"meal": t, "day": d}
            if flag in s["skipped"]:
                s["skipped"].remove(flag)
            if TypeAdapter(StrictBool).validate_python(m["skipped"]):
                require(not rows)
                s["skipped"].append(flag)
    else:
        memory(s, m)
    taken = {(e["day"], e["meal"]) for e in s["entries"] if e["status"] == "recorded"}
    s["skipped"] = [x for x in s["skipped"] if (x["day"], x["meal"]) not in taken]
    valid = {e["id"] for e in s["entries"]}
    s["suggestions"] = [
        p
        for p in s["suggestions"]
        if p["id"] in valid
        and not any(
            key(p["name"]) in map(key, [v["name"], *v["aliases"]])
            for v in s["products"]
        )
    ][-20:]
    return changed


def summarize_month(month, entries):
    groups = {}
    for e in entries:
        if e["day"][:7] == month and e["status"] == "recorded":
            groups.setdefault(e["day"], []).append(e["nutrition"]["kcal"])
    days = {}
    for d, values in groups.items():
        known = [v for v in values if v is not None]
        days[d] = {
            "kcal": sum(known) if known else None,
            "partial": bool(known and None in values),
        }
    return {"month": month, "days": days}
