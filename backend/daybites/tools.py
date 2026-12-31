"""Tools have only the current request's snapshot. There is no mutation operation."""

from datetime import date, timedelta
from hashlib import sha256

from pydantic import Field, StrictBool, StrictInt

from .context import encode, summary
from .domain.rice import apply_reference
from .domain.units import AMOUNT_FIELD, key, requested_amount, scaled
from .infrastructure.catalog import catalog
from .model import Call
from .schema import Amount, Input, Meal, Nutrition, Snapshot


class Lookup(Input):
    day: date
    meal: Meal | None = None


class Search(Input):
    query: str = Field(max_length=60)


class History(Search):
    days: StrictInt = Field(ge=1, le=31)


class MeasuredEdit(Input):
    grams: Amount | None = None
    milliliters: Amount | None = None

    def amount_for(self, row):
        return requested_amount(self.model_dump(), row["unit"])


class Scale(MeasuredEdit):
    day: date
    row: StrictInt = Field(gt=0)


class Patch(Lookup, MeasuredEdit):
    row: StrictInt = Field(gt=0)
    toDay: date | None = None
    toMeal: Meal | None = None
    remove: StrictBool = False


class Batch(Input):
    changes: list[Patch] = Field(min_length=1, max_length=20)


TOOLS = {
    "get_records": ("按日查询，保留全天行号。仅此工具可授权对应行的改账预览。", Lookup),
    "get_goals": ("查询目标和已确认习惯。", Input),
    "get_week": ("最近七天已知合计和缺失项。", Input),
    "search_history": ("按名称查历史，空查询取最近记录。", History),
    "search_food_library": (
        "按食物名、部位、做法和带皮情况查个人食品与本地食物库，参考项按可食部分每 100 克列出。",
        Search,
    ),
    "calculate_nutrition": (
        "按原单位换算已记食物。克用 grams，毫升用 milliliters，只提供一项。",
        Scale,
    ),
    "propose_changes": (
        "一次预览所有改动，必须先查原行，不写账。按原单位提供 grams 或 milliliters。",
        Batch,
    ),
}


def specs(edit=False):
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": desc,
                "parameters": cls.model_json_schema(),
            },
        }
        for name, (desc, cls) in TOOLS.items()
        if edit or name != "propose_changes"
    ]


def records(state, day):
    return [
        {
            "row": i,
            "day": day.isoformat(),
            "meal": e.meal,
            "name": e.name,
            "amount": e.amount,
            "unit": e.unit,
            **e.nutrition.model_dump(),
        }
        for i, e in enumerate(
            (e for e in state.entries if e.day == day and e.status == "recorded"), 1
        )
    ]


def resize(row, amount):
    """Scale a verified amount in the row's own unit."""
    if row["unit"] not in AMOUNT_FIELD or not row["amount"] or not amount:
        raise ValueError
    return {
        **row,
        "amount": amount,
        **scaled({k: row[k] for k in Nutrition.model_fields}, amount / row["amount"]),
    }


def fingerprint(state, day):
    rows = [
        entry.model_dump(mode="json")
        for entry in state.entries
        if entry.status == "recorded" and entry.day == day
    ]
    return sha256(encode(rows).encode()).hexdigest()


class Session:
    def __init__(self, state: Snapshot, today: date, edit=False):
        self.state, self.today, self.edit = state, today, edit
        self.seen = set()
        self.preview = None
        self.attempted = False

    def check_day(self, day):
        if not 0 <= (self.today - day).days <= 365:
            raise ValueError

    def plan(self, batch, *, direct=False, replacement=None):
        changes = []
        touched = set()
        days = set()
        for p in batch.changes:
            self.check_day(p.day)
            ref = (p.day, p.row)
            if (
                not self.edit
                or ref in touched
                or (not direct and ref not in self.seen)
                or (direct and p.day != self.today)
            ):
                raise ValueError
            touched.add(ref)
            days.add(p.day)
            old = records(self.state, p.day)[p.row - 1]
            if p.meal and p.meal != old["meal"]:
                raise ValueError
            amount = p.amount_for(old)
            if p.remove:
                if p.toDay or p.toMeal or amount:
                    raise ValueError
                new = None
            else:
                target = p.toDay or p.day
                self.check_day(target)
                days.add(target)
                new = resize(old, amount) if amount else dict(old)
                new.update(day=target.isoformat(), meal=p.toMeal or old["meal"])
                if replacement:
                    new.update(
                        name=replacement["name"],
                        amount=replacement["amount"],
                        unit=replacement["unit"],
                        **replacement["nutrition"],
                    )
                if new == old:
                    raise ValueError
            changes.append({"before": old, "after": new})
        remaining = [
            r
            for d in sorted(days)
            for r in records(self.state, d)
            if (d, r["row"]) not in touched
        ]
        warnings = []
        for c in changes:
            r = c["after"]
            if r:
                a = key(r["name"])
                for other in remaining:
                    b = key(other["name"])
                    if (r["day"], r["meal"]) == (other["day"], other["meal"]) and (
                        a == b or min(len(a), len(b)) >= 2 and (a in b or b in a)
                    ):
                        warnings.append(r["name"] + " 可能重复")
                        break
                remaining.append(r)
        return {
            "snapshots": {
                d.isoformat(): fingerprint(self.state, d) for d in sorted(days)
            },
            "changes": changes,
            "warnings": warnings,
            **({"replacement": replacement} if replacement else {}),
            "requiresConfirmation": True,
        }

    def direct(self, rows, revision, foods, *, text="", has_label=False):
        if not isinstance(revision, dict) or not isinstance(rows, list):
            raise TypeError
        op = revision.get("op")
        replacement = None
        if op == "move" and set(revision) == {"op", "meal"}:
            patch = {"toMeal": revision["meal"]}
        elif op == "delete" and len(revision) == 1:
            patch = {"remove": True}
        elif (
            op in AMOUNT_FIELD.values()
            and len(rows) == 1
            and set(revision) == {"op", "amount"}
        ):
            patch = {op: revision["amount"]}
        elif op == "replace" and len(rows) == len(foods) == 1 and len(revision) == 1:
            patch = {}
            replacement = foods[0].resolve(self.state)
            apply_reference(replacement, self.state, text, has_label)
        else:
            raise ValueError
        batch = Batch.model_validate(
            {"changes": [{"day": self.today, "row": i, **patch} for i in rows]}
        )
        return self.plan(batch, direct=True, replacement=replacement)

    def execute(self, call: Call):
        name = call.function.name
        if name not in TOOLS or name == "propose_changes" and not self.edit:
            return encode({"error": "工具未开放"})
        if name == "propose_changes":
            self.attempted = True
            self.preview = None
        try:
            args = TOOLS[name][1].model_validate_json(call.function.arguments)
            return encode(self.query(name, args))
        except (ValueError, IndexError, OverflowError):
            if name == "propose_changes":
                return encode(
                    {
                        "error": "未生成预览。先用 get_records 核实原日期、餐次和行号，再单独提交合法改动。无法唯一定位时只追问缺少的一项。"
                    }
                )
            return encode(
                {
                    "error": "查询参数无效。核对工具要求和日期范围，缺少信息时只问缺少的一项。"
                }
            )

    def query(self, name, args):
        state, today = self.state, self.today
        if name == "get_goals":
            return {"goals": state.goals, "habits": state.habits}
        if name == "get_week":
            days = []
            for offset in range(min(7, today.toordinal())):
                item = summary(state, today - timedelta(days=offset))
                item.pop("已入账明细")
                days.append(
                    item
                    if item["已记食物数"]
                    else {"日期": item["日期"], "已知合计": None}
                )
            return days
        if name == "search_food_library":
            personal = [
                p.model_dump()
                for p in state.products
                if any(key(args.query) in key(n) for n in [p.name, *p.aliases])
            ]
            personal.extend(
                {
                    "name": d.name,
                    "source": "fixed",
                    "per100": d.fixed.model_dump(),
                    "recipe": d.recipe,
                }
                for d in state.dishes
                if d.fixed and key(args.query) in key(d.name)
            )
            if not args.query.strip() or len(personal) >= 10:
                return personal[:10]
            refs = catalog().search(args.query, min(6, 10 - len(personal)))
            return personal + [item.public() for item in refs]
        if name == "search_history":
            return [
                r
                for offset in range(min(args.days, today.toordinal()))
                for r in records(state, today - timedelta(days=offset))
                if key(args.query) in key(r["name"])
            ][:40]
        if name == "propose_changes":
            self.preview = self.plan(args)
            return {k: v for k, v in self.preview.items() if k != "snapshots"}
        self.check_day(args.day)
        rows = records(state, args.day)
        if name == "calculate_nutrition":
            original = rows[args.row - 1]
            row = resize(original, args.amount_for(original))
            return {field: row[field] for field in Nutrition.model_fields}
        items = [r for r in rows if not args.meal or r["meal"] == args.meal]
        self.seen.update((args.day, r["row"]) for r in items)
        return {
            "day": args.day.isoformat(),
            "items": items,
            "totals": summary(state, args.day)["已知合计"],
        }


def execute(call: Call, state: Snapshot, today: date):
    return Session(state, today).execute(call)
