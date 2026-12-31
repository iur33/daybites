"""Read-only serving comparisons. A hypothetical never creates an edit."""

import re

from ..domain.draft import with_amount
from ..domain.mentions import mentions, normalized
from ..tools import resize
from .legacy_followup import keep
from .utterance import READ, compute, quantity


def comparison(row, amount, start, kcal, *, draft=False):
    if start is None or kcal is None:
        return None
    label = "草稿中的" if draft else ""
    unit = "克" if row["unit"] == "g" else "毫升"
    return keep(
        f"只试算，账本未变。{label}{row['name']}从 {row['amount']:g} {unit}到 {amount:g} {unit}，"
        f"热量约从 {start:g} 到 {kcal:g} kcal（{kcal - start:+g} kcal）。"
    )


def draft_trial(row, text):
    try:
        amount = compute(quantity(text), row)
        if amount:
            changed = with_amount(row, amount)
            return comparison(
                row,
                amount,
                row["nutrition"].get("kcal"),
                changed["nutrition"].get("kcal"),
                draft=True,
            )
    except ValueError:
        return None
    return None


def trial(route, draft=None):
    """Use only an unambiguous serving with an existing nutrition basis."""
    text = route.text
    if route.restriction == "declined" and not (
        READ.search(text) or re.search("试算|影响|比较|看看|按.*算|[?]", text)
    ):
        return keep("好的，账本没有改动。")
    if not re.search(
        "试算|如果|要是|假设|差多少|的影响|会怎样|按.*算|[少多][吃喝].*多少", text
    ) or re.search(
        "额外|另加|配料|换成|另外|加上|蛋白|碳水|脂肪|纤维|钠|单价|价格", text
    ):
        return None
    if draft and not route.plan.record:
        foods = draft["foods"]
        hits = {m.name for m in mentions(normalized(text), (r["name"] for r in foods))}
        selected = [r for r in foods if normalized(r["name"]) in hits]
        if selected and route.candidates and "草稿" not in text:
            return keep("想试算草稿，还是已入账的那一份？两边都没有改动。")
        if selected or "草稿" in text:
            if (
                len(selected) != 1
                or len(route.days) != 1
                or (draft.get("day") and draft["day"] != route.days[0].isoformat())
            ):
                return None
            return draft_trial(selected[0], text)
    if len(route.candidates) != 1:
        return None
    row = route.candidates[0]
    base = route.quantity_base(row)
    amount = compute(quantity(text), base)
    if amount is None or row["kcal"] is None:
        return None
    start = resize(row, base["amount"])["kcal"]
    return comparison(base, amount, start, resize(row, amount)["kcal"])
