"""Retain one visible reset point and reconcile only the active draft."""

import re
from copy import deepcopy

from .journal import convert
from .units import key, scaled


def visible(draft):
    # Scope by construction. Never expose sample text, images or task internals.
    return {k: deepcopy(draft[k]) for k in ("day", "meal", "foods", "choices")}


def pin_origin(workspace, current, private, display):
    first = workspace.get("originalDraft") or workspace.get("draft")
    if first and (original := visible(first)) != visible(current):
        private["originalDraft"] = original
        display["originalDraft"] = original


def with_amount(food, grams):
    """Always scale from the original basis. Keep unknowns and source evidence."""
    if not food["amount"] or food["unit"] != "g" or not 0 < grams <= 50000:
        raise ValueError("无效克重")
    ratio = grams / food["amount"]
    out = deepcopy(food)
    values = scaled(food["nutrition"], ratio)
    if basis := food.get("basis"):
        values.update(
            {k: v for k, v in convert(basis, grams, "g").items() if v is not None}
        )
    if food.get("partialSoup"):
        values["sodiumMg"] = None
    if interval := food.get("estimateRange"):
        out["estimateRange"] = [v * ratio for v in interval]
    out.update(explicitAmount=True, amount=grams, nutrition=values)
    return out


def _edit(old, new):
    if key(old["name"]) != key(new["name"]) or new.get("differentRecipe"):
        return new
    if old["unit"] == new["unit"] == "g" and old["amount"] and new["amount"]:
        edited = (
            with_amount(old, new["amount"]) if old["amount"] != new["amount"] else old
        )
        return {**edited, "mealHint": new.get("mealHint") or old.get("mealHint")}
    return new


def patch_rows(previous, proposed, links, text):
    """Resolve model references only against this revision. Omission never deletes."""
    result = list(previous)
    changed = set()
    if len(proposed) != len(links):
        raise ValueError("incomplete draft references")
    for food, (row, quote) in zip(proposed, links, strict=True):
        if row is None or not 0 <= row <= len(previous) or row in changed:
            raise ValueError("ambiguous draft reference")
        if row:
            changed.add(row)
        if not quote and row:
            continue
        if not quote or not quote.strip() or quote not in text:
            raise ValueError("unverified draft change")
        if row:
            result[row - 1] = _edit(previous[row - 1], food)
        else:
            result.append(food)
    return result


def preserve_edits(prior, proposed, text, links=None):
    """Model outputs omit metadata. Copy unmentioned edits from the bound version."""
    previous = prior["foods"]
    if links:
        return patch_rows(previous, proposed, links, text)
    mentioned = {key(f["name"]) for f in previous if key(f["name"]) in key(text)}
    adding = bool(re.match(r"^(?:再加|还有|另外|加上|补充|漏了|再来)", text.strip()))
    result = list(proposed)
    # Some models return just the replacement. Only substitute a single
    # unambiguous row when the user actually named both sides of the change.
    if len(mentioned) == len(proposed) == 1 and len(previous) > 1:
        target = next(iter(mentioned))
        replacement = key(proposed[0]["name"])
        names = [key(item["name"]) for item in previous]
        if (
            names.count(target) == 1
            and replacement not in names
            and replacement in key(text)
            and re.search("换成|改成|改为|换为|不是", text)
            and not re.search("全部|整餐|只留|只要|其他|其余|重来", text)
        ):
            result = list(previous)
            result[names.index(target)] = proposed[0]
            return result
    # Older model responses contain names only. Retain every unaddressed row
    # including same-name servings. Never guess which of two rows was edited.
    old_names = [key(f["name"]) for f in previous]
    new_names = [key(f["name"]) for f in proposed]
    if not mentioned and set(old_names).isdisjoint(new_names):
        return [*previous, *proposed]
    for old in previous:
        name = key(old["name"])
        if old_names.count(name) > 1:
            if name in new_names:
                raise ValueError("ambiguous draft name")
            result.append(old)
            continue
        positions = [i for i, f in enumerate(proposed) if key(f["name"]) == name]
        if not positions:
            # Only allow a verifiable one-for-one substitution, keeping every
            # other row even when a partial model answer omits it.
            unmatched = [n for n in new_names if n not in old_names]
            if (
                name in mentioned
                and not adding
                and len(unmatched) == 1
                and unmatched[0] in key(text)
                and sum(n in mentioned and n not in new_names for n in old_names) == 1
            ):
                continue
            result.append(old)
            continue
        if len(positions) != 1:
            continue
        i = positions[0]
        new = proposed[i]
        if (mentioned or adding) and name not in mentioned:
            result[i] = old
            continue
        if (
            new.get("differentRecipe")
            or new.get("source") == "label"
            or re.search(
                "重估|重新估|重新算|营养表|千卡|大卡|蛋白质|脂肪|碳水|换做法|加油|去皮|含皮|酱料",
                text,
            )
        ):
            continue
        if new["unit"] != old["unit"]:
            continue
        if old["amount"] == new["amount"]:
            result[i] = {**old, "mealHint": new.get("mealHint") or old.get("mealHint")}
        elif (
            old["unit"] == "g"
            and old["amount"]
            and new["amount"]
            and (
                old.get("basis")
                or old.get("fromLibrary")
                or old["source"] in ("manual", "label", "official")
            )
        ):
            result[i] = with_amount(old, new["amount"])
    return result
