"""Resolve a reply from private, versioned evidence. No assistant prose is parsed."""

import re
from dataclasses import dataclass, field
from datetime import date

from agent_core.contracts import Fault, fingerprint

from ..context import MEALS
from ..domain.journal import recorded
from ..tools import Session, records


def reference(row):
    return {"id": row["id"], "day": row["day"], "digest": fingerprint(row)}


def stable_rows(refs, state, ctx):
    by_day = {}
    for ref in refs:
        d = ref["day"]
        if d not in by_day:
            by_day[d] = {
                row["id"]: (reference(row), public)
                for row, public in zip(
                    recorded(state, d), records(ctx, date.fromisoformat(d)), strict=True
                )
            }
        found = by_day[d].get(ref["id"])
        if not found or found[0] != ref:
            raise Fault("resource_changed")
        yield found


def bind_edit(state, command, rows):
    """Only a single grams resize can be continued as a quantity correction."""
    if len(rows) != 1 or not rows[0]["after"]:
        return {}
    a, b = rows[0]["before"], rows[0]["after"]
    if (
        any(a[k] != b[k] for k in ("name", "day", "meal", "unit"))
        or a["unit"] != "g"
        or a["amount"] == b["amount"]
    ):
        return {}
    if (
        command["revision"]["op"] not in ("batch", "grams")
        or len(command["entryIds"]) != 1
    ):
        return {}
    old = next(
        e for e in recorded(state, a["day"]) if e["id"] == command["entryIds"][0]
    )
    return {"targets": [reference(old)], "proposedGrams": b["amount"]}


NO_ACTION = re.compile(
    r"如果|假如|假设|不改|不要改|不用改|先不|别改|不记|不用记|别记|不要记|不需要|取消|算了|只算|不想|试算|新的一餐|另外一餐"
)
PREVIEW = re.compile(
    r"(?:需要|好[的啊]?|可以|行|确认|确认直接改|确定|就这样|继续改|那就改吧|直接改吧?|(?:给你|授予你|已开启)(?:修改|改账)?权限|授权给你|同意|你来估|你自己估|你估一下)"
)
QUANTITY = re.compile(
    r"(?:(?:确认|确定),?)?(?:(?:不过|但是|但|其实|我|一共|这次|刚才|那就|那碗|只|还|直接|请|帮我),?)*"
    r"(?:现在|目前)?(?:想要?|要)?"
    r"(?P<mode>剩下了?|剩余|剩了?|没吃|吃了?|吃下了?|实际吃了?|改为|改到|改成|调(?:整)?[为到]|实际)"
    r"(?:是|约|大概|大约)?(?P<grams>\d{1,6}(?:\.\d{1,3})?)(?:克|g)(?:吧|了)?",
    re.IGNORECASE,
)
AMOUNT_ONLY = re.compile(r"(\d{1,6}(?:\.\d{1,3})?)(?:克|g)", re.IGNORECASE)


@dataclass
class Continuation:
    target: dict | None = None
    result: dict | None = None
    waiting: dict = field(default_factory=dict)
    path: str = "continuity"
    end_context: bool = False

    def ask(self, message, **fields):
        self.result = {"action": "keep", "reply": message, "foods": []}
        self.waiting = fields
        return self


def option_label(row):
    amount = f" {row['amount']:g} {row['unit']}" if row["amount"] else ""
    return f"{MEALS[row['meal']]}的{row['name']}{amount}"


def clarify(pairs):
    labels = [option_label(row) for _, row in pairs]
    return (
        "要调整哪一份？"
        + "、".join(f"{i}. {s}" for i, s in enumerate(labels, 1))
        + "。"
    )


def relocate(ctx, state, refs, *, receipt_id, source, destination, text):
    """A date-only correction refers to the visible receipt, never its wording."""
    from ..tools import Batch

    if not receipt_id or not ctx.saved or ctx.saved[-1].id != receipt_id:
        raise Fault("resource_changed")
    if not refs or len(refs) > 20 or any(r["day"] != source for r in refs):
        return (
            Continuation()
            .ask("最近一条消息没有对应的入账记录。请说要调整哪一项。")
            .result
        )
    origin = date.fromisoformat(source)
    destination = date.fromisoformat(destination)
    if not 0 < (origin - destination).days <= 365 or NO_ACTION.search(text):
        raise Fault("invalid_request", 400)
    rows = [row for _, row in stable_rows(refs, state, ctx)]
    requested = {key for key, meal in MEALS.items() if meal in text}
    if requested and any(row["meal"] not in requested for row in rows):
        return (
            Continuation()
            .ask("指定的餐次与上一次入账不同，请选中要调整的记录。")
            .result
        )
    batch = Batch.model_validate(
        {
            "changes": [
                {"day": origin, "row": row["row"], "toDay": destination} for row in rows
            ]
        }
    )
    preview = Session(ctx, origin, True).plan(batch, direct=True)
    return {
        "action": "revise",
        "foods": [],
        "reply": "请核对日期。",
        "preview": preview,
    }
