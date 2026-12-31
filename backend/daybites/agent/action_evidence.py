"""Tie each requested record field to an utterance and a candidate row.

The optional model annotations only constrain a preview. Server-side checks
of the source snapshot, target, direction and amounts always run separately.
"""

import re
from typing import Literal

from pydantic import BaseModel, Field

from ..context import MEALS
from ..domain.amounts import METRIC, normalize_amounts
from ..domain.mentions import mentions, normalized
from ..domain.units import AMOUNT_FIELD
from .utterance import (
    CORRECTION,
    REMOVE,
    compact,
    ingredient_change,
    meal_text,
    quantity,
    requested_meal,
)


class Action(BaseModel):
    field: Literal["portion", "meal", "day", "replace", "remove", "summary"]
    quote: str = Field(min_length=1, max_length=300)
    target: str | None = Field(None, pattern=r"^r[1-9]\d{0,4}$")


def row_instructions(text, rows):
    """Split only distinct named edits. Keep shared requests intact."""
    if len(rows) < 2 or len({r["name"] for r in rows}) != len(rows):
        return {}
    names = [r["name"] for r in rows]
    instructions = {}
    for part in re.split("[,;。]", text):
        hits = {m.name for m in mentions(normalized(part), names)}
        if len(hits) != 1:
            return {}
        name = next(iter(hits))
        if name in instructions or not (
            CORRECTION.search(part)
            or REMOVE.search(part)
            or METRIC.search(normalize_amounts(part))
            or requested_meal(part)
        ):
            return {}
        instructions[name] = part
    return instructions if len(instructions) == len(rows) else {}


def explicit_resizes(route, rows, revision):
    """Recover full, named assignments after an incomplete single-row answer.

    Compile independently from the user clauses. A model-supplied value can
    veto the result, but can never add to it. The normal read, proposal and
    version checks still have to succeed.
    """
    instructions = route.instructions
    if (
        not instructions
        or len(instructions) > 20
        or route.linked
        or len(route.days) != 1
    ):
        return None
    changes = []
    agrees = False
    for row in route.candidates:
        name = normalized(row["name"])
        part = normalize_amounts(meal_text(normalized(instructions[name])))
        subject = rf"(?:{MEALS[row['meal']]}的?)?{re.escape(name)}"
        if not re.fullmatch(
            rf"(?:请|帮我|麻烦|将|把)*(?:{subject}(?:则|也)?(?:改|调|调整|更正)|(?:改|调整|更正){subject})"
            r"[为成到至]\d+(?:\.\d+)?(?:克|g|毫升|ml)",
            part,
        ):
            return None
        q = quantity(part)
        if (
            not q
            or q["kind"] != "amount"
            or q.get("unit") != row["unit"]
            or row["amount"] == q["value"]
        ):
            return None
        op = AMOUNT_FIELD[row["unit"]]
        changes.append({"day": row["day"], "row": row["row"], op: q["value"]})
        if rows == [row["row"]] and revision == {"op": op, "amount": q["value"]}:
            agrees = True
    return changes if agrees else None


def changed_fields(change, replacement):
    before, after = change["before"], change["after"]
    if not after:
        return {"remove"}
    if replacement:
        return {"replace"}
    fields = {k for k in ("meal", "day") if before[k] != after[k]}
    if before["amount"] != after["amount"]:
        fields.add("portion")
    return fields


def explains(action, old, new):
    quote = normalize_amounts(compact(action.quote))
    if action.field == "portion":
        return quantity(quote) is not None
    if action.field == "meal":
        return requested_meal(quote) == new["meal"]
    if action.field == "day":
        return bool(re.search(r"今|昨|前天|\d{4}-\d\d-\d\d", quote))
    if action.field == "remove":
        return bool(REMOVE.search(quote))
    return ingredient_change(quote, old) or new["name"] in quote


def covers(actions, preview, plan, candidates, instructions):
    """Every supplied action must match the actual diff, exactly once."""
    changes = {f"r{c['before']['row']}": c for c in preview["changes"]}
    needed = {
        (ref, field)
        for ref, change in changes.items()
        for field in changed_fields(change, preview.get("replacement"))
    }
    if plan.followup:
        needed.add((None, "summary"))
    names = [r["name"] for r in candidates]
    for action in actions:
        pair = action.target, action.field
        quote = compact(action.quote)
        if pair not in needed or not quote or quote not in (plan.original or plan.text):
            return False
        needed.remove(pair)
        if action.field == "summary":
            if quote not in plan.followup and plan.followup not in quote:
                return False
            continue
        change = changes[action.target]
        old = change["before"]
        target = normalized(old["name"])
        if quote not in instructions.get(target, plan.text):
            return False
        hits = {m.name for m in mentions(normalized(quote), names)}
        if hits and target not in hits:
            return False
        if not explains(action, old, change["after"]):
            return False
    return not needed
