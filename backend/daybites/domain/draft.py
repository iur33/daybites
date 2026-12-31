"""Retain one visible reset point and reconcile only the active draft."""

from copy import deepcopy

from .draft_evidence import Evidence
from .journal import convert
from .mentions import normalized
from .units import scaled


def visible(draft):
    # Scope by construction. Never expose sample text, images or task internals.
    return {k: deepcopy(draft[k]) for k in ("day", "meal", "foods", "choices")}


def pin_origin(workspace, current, private, display):
    first = workspace.get("originalDraft") or workspace.get("draft")
    if first and (original := visible(first)) != visible(current):
        private["originalDraft"] = original
        display["originalDraft"] = original


def with_amount(food, amount):
    """Always scale from the original basis. Keep unknowns and source evidence."""
    if not food["amount"] or food["unit"] not in ("g", "mL") or not 0 < amount <= 50000:
        raise ValueError("无效份量")
    ratio = amount / food["amount"]
    out = deepcopy(food)
    values = scaled(food["nutrition"], ratio)
    if basis := food.get("basis"):
        values.update(
            {
                k: v
                for k, v in convert(basis, amount, food["unit"]).items()
                if v is not None
            }
        )
    if food.get("partialSoup"):
        values["sodiumMg"] = None
    if interval := food.get("estimateRange"):
        out["estimateRange"] = [v * ratio for v in interval]
    out.update(explicitAmount=True, amount=amount, nutrition=values)
    return out


def _same_meal(old, food):
    # An ingredient or identity correction is not a request to move a row.
    result = dict(food)
    result.pop("mealHint", None)
    if "mealHint" in old:
        result["mealHint"] = old["mealHint"]
    return result


def _apply(old, food, operation):
    kind, value = operation
    if kind == "portion":
        return with_amount(old, value) if old["amount"] != value else old
    if kind == "nutrition":
        # The user supplied a new total. A saved serving basis must not
        # overwrite it on validation or silently change the other nutrients.
        result = {
            k: v
            for k, v in old.items()
            if k
            not in (
                "catalog",
                "basis",
                "estimateRange",
                "fromLibrary",
                "official",
                "research",
            )
        }
        return {
            **result,
            "source": "manual",
            "nutrition": {**old["nutrition"], **value},
        }
    if kind == "recipe":
        food = _same_meal(old, food)
        # Drafts from older clients have no editor flag. A non-empty
        # manual note still belongs to the user when the dish is the same.
        if old.get("noteEdited") or (old.get("source") == "manual" and old.get("note")):
            return {**food, "note": old["note"], "noteEdited": True}
        return food
    return old


def preserve_edits(prior, proposed, text, links=None):
    return reconcile(prior, proposed, text, links)[0]


def reconcile(prior, proposed, text, links=None):
    """Return the verified rows and whether a requested addition is still missing."""
    previous = prior["foods"]
    proof = Evidence(previous, proposed, text)
    result = list(previous)
    touched = set()
    for food, link in zip(proposed, links or [None] * len(proposed), strict=True):
        name = normalized(food["name"])
        replacement = proof.replacement(name) if name not in proof.old else None
        part = proof.component(previous, food, link) if proof.parts else None
        quote = None
        if link:
            index, raw = link
            if index is None or not 0 <= index <= len(previous):
                raise ValueError("invalid draft reference")
        elif name in proof.old:
            matches = [
                i for i, n in enumerate(proof.old, 1) if n == name and proof.for_row(i)
            ]
            if not matches:
                # Legacy full-draft replies often contain stale copies of
                # untouched rows. Ignore those rows, including their metadata.
                if len(proposed) == 1 or proof.old.count(name) > 1:
                    raise ValueError("ambiguous draft name")
                continue
            if len(matches) != 1:
                raise ValueError("ambiguous draft name")
            index = matches[0]
        else:
            index = replacement or part or 0
        if index and name == proof.old[index - 1]:
            # A full reply may echo a stale photo, including rows the user
            # explicitly kept. Ignore the entire echo, even its source quote.
            if len(proposed) > 1 and not proof.requests_change(index):
                continue
            old = previous[index - 1]
            if (
                link
                and not raw
                and (food["amount"], food["unit"]) == (old["amount"], old["unit"])
            ):
                continue
        if link:
            quote = proof.validate_quote(0 if replacement or part else index, raw)
        if index and index in touched:
            raise ValueError("repeated draft row")
        if index:
            touched.add(index)
            old = previous[index - 1]
            if name == proof.old[index - 1]:
                result[index - 1] = _apply(
                    old, food, proof.edit(index, old, food, quote)
                )
            elif index == part:
                result[index - 1] = _apply(
                    old, {**food, "differentRecipe": True}, ("recipe", None)
                )
            elif index == replacement:
                measure = proof.addition(food, quote, replacement=True)
                if not measure and old["amount"]:
                    if old["unit"] != food["unit"]:
                        raise ValueError("unrequested unit change")
                    if old["amount"] != food["amount"]:
                        food = with_amount(food, old["amount"])
                result[index - 1] = _same_meal(old, food)
            else:
                raise ValueError("unsupported replacement")
        else:
            if (
                replacement
                or name in proof.old
                and not any(word in proof.text for word in ("又", "另", "再", "多添"))
            ):
                raise ValueError("ambiguous new item")
            proof.addition(food, quote)
            result.append(food)
    # A partial reply can omit an independently verifiable resize while
    # adding a food. Recover only explicit metric amounts for one named row.
    for i, old in enumerate(previous, 1):
        if i not in touched and (amount := proof.portion(i, old)):
            result[i - 1] = with_amount(old, amount[0])
    added = {normalized(f["name"]) for f in result[len(previous) :]}
    return result, proof.missing_addition(added)
