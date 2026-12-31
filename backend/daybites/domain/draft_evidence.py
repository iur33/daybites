"""Bind user clauses to one immutable draft. Model row numbers are only hints."""

import re
from dataclasses import dataclass

from .amounts import METRIC, explicit_amount, normalize_amounts
from .draft_parts import part_changes
from .draft_reference import draft_subject
from .intake import excluded_foods
from .mentions import GUARD, KEEP, mentions, normalized, row_number

SPLIT = re.compile(r"[,。;、]")
NEXT = re.compile(r"(?:并且?|还|再|以及|另外|顺便)(?=添|补|加|放|来|吃|喝|把|将)")
COMPLETE = re.compile(
    rf"(?:{GUARD.pattern}|{KEEP.pattern}(?:保留)?|{METRIC.pattern})(?:了|吧|就好)?$",
    re.IGNORECASE,
)
DENIED = re.compile(
    rf"{GUARD.pattern}|{KEEP.pattern}|"
    r"没说|不想|不应|别|不是|不要|不用|不许|取消|拒绝|假如|如果|要是|假设|说过|朋友说"
)
RECIPE = re.compile("做法|重估|重新估|加油|去皮|含皮|配料|酱料")
SWAP = re.compile("换成|改成|换为|替换为|改为|更正为|认错了?,?是")
REMOVE = re.compile("删|移除|去掉|拿掉|清空|只留|只要|全部换|整餐换|全换|重来")
EXTRA = re.compile(
    r"^我?(?:(?:请|帮我|再|另外|还有?|顺便|还要|又|也|并且?)*(?:加(?:一份|了|上|入)?|添|补上|来|记下|[吃喝]了)|还有|漏了|漏记)"
    r"(?!到|倍|餐|减|糖|盐|油|热|工|重|\d+(?:克|g|ml|毫升)$).+"
)
ADDITION = re.compile(
    "加|添|来|还有|漏|补|外带|[吃喝]了|再记|另外|一[份杯碗盘根个]|只留|只要|全部换|整餐换"
)
METRICS = {
    "kcal": r"(?:热量|能量)?(?:是|有|为|改成|改到)?(\d+(?:\.\d+)?)(?:千卡|大卡|kcal)",
    "protein": r"蛋白质",
    "carbs": r"碳水(?:化合物)?",
    "fat": r"脂肪",
    "sodiumMg": r"钠",
    "fiberG": r"(?:膳食)?纤维",
}


def instructions(text):
    """Keep a verb with its negation and a difference with its subject."""
    for phrase in SPLIT.split(text):
        start = 0
        for join in NEXT.finditer(phrase):
            left = phrase[start : join.start()]
            # A connective can also modify a verb ("不要再加") or a quantity
            # ("豆腐再加20克"). Split only after an independent instruction.
            if COMPLETE.search(normalize_amounts(left)):
                yield left
                start = join.start()
        if phrase[start:]:
            yield phrase[start:]


def substitutions(text, names, name):
    """A complete action or explicit contrast, with both foods identified."""
    new = re.escape(name)
    action = re.compile(
        rf"(?:给我|请)?(?:{SWAP.pattern}){new}(?:约?{METRIC.pattern})?(?:吧|了)?!?"
    )
    # Keep "不是 A，是 B" and its reverse together, without crossing another action.
    paired = re.sub(r",(?=(?:而|应该|并)?(?:不是|是))", "", text)
    for phrase in instructions(paired):
        if ref := draft_subject(phrase, names):
            row, rest = ref
            if action.fullmatch(normalize_amounts(rest)):
                yield row
                continue
        if len(names) == 1 and action.fullmatch(
            re.sub("^(?:请|把它|直接)*", "", phrase)
        ):
            yield 1
            continue
        contrast = re.search(
            rf"不是(.+?)(?:而|应该)?是{new}!?$|(?<!不)是{new}(?:而|并)?不是(.+?)!?$",
            phrase,
        )
        if contrast:
            ref = draft_subject(contrast[1] or contrast[2], names)
            if ref and not ref[1]:
                yield ref[0]


def nutrients(text):
    result = {}
    for key, expression in METRICS.items():
        if key != "kcal":
            unit = "(?:毫克|mg)" if key == "sodiumMg" else "(?:克|g)"
            expression += r"(?:是|有|为|改成|改到)?(\d+(?:\.\d+)?)" + unit
        if value := re.search(expression, text):
            result[key] = float(value[1])
    return result


@dataclass(frozen=True)
class Clause:
    text: str
    names: frozenset[str]
    index: int | None

    def targets(self, index, name, unique):
        if self.index:
            return self.index == index and (not self.names or self.names == {name})
        return unique and self.names == {name}

    def serving(self, old=None):
        if DENIED.search(self.text) or len(self.names) > 1 or nutrients(self.text):
            return None
        return explicit_amount(self.text, old)


class Evidence:
    def __init__(self, previous, proposed, text):
        self.text = normalized(text)
        self.old = [normalized(f["name"]) for f in previous]
        self.vocabulary = set(self.old) | {normalized(f["name"]) for f in proposed}
        self.excluded = excluded_foods(self.text, self.vocabulary)
        self.parts = (
            list(part_changes(self.old, instructions(self.text))) if self.old else []
        )
        self.clauses = []
        for part in instructions(self.text):
            # A following bare measured amount belongs to a single named
            # item, never a list, a negative instruction or another dish.
            measured = re.sub(
                r"^(?:大约|约为?|大概|净重|一共|总共|共|是|重)+",
                "",
                normalize_amounts(part),
            )
            if (
                self.clauses
                and METRIC.fullmatch(measured)
                and len(self.clauses[-1].names) == 1
            ):
                part = self.clauses.pop().text + "," + part
            self.clauses.append(self.clause(part))

    def clause(self, text):
        names = frozenset(m.name for m in mentions(text, self.vocabulary))
        # Allow a unique short name only with a complete portion request or veto.
        # A prefix shared with another dish is not enough to target that row.
        if not names and (ref := draft_subject(text, self.old)):
            row, rest = ref
            if re.fullmatch(
                rf"(?:改为|改成|改到|调(?:整)?[到为]|实际|只[吃喝]了?)?{METRIC.pattern}",
                normalize_amounts(rest),
            ) or DENIED.fullmatch(rest):
                names = frozenset({self.old[row - 1]})
        return Clause(text, names, row_number(text, len(self.old)))

    def requests_change(self, index):
        name = self.old[index - 1]
        return name not in self.excluded and any(
            (c.index == index or name in c.names) and not DENIED.search(c.text)
            for c in self.clauses
        )

    def for_row(self, index):
        name = self.old[index - 1]
        return [
            c for c in self.clauses if c.targets(index, name, self.old.count(name) == 1)
        ]

    def portion(self, index, old):
        if self.old[index - 1] in self.excluded:
            return None
        clauses = self.for_row(index)
        found = [v for c in clauses if (v := c.serving(old))]
        if found and any(DENIED.search(c.text) for c in clauses):
            raise ValueError("protected portion")
        if len(found) > 1:
            raise ValueError("conflicting amounts")
        return found[0] if found else None

    def validate_quote(self, index, quote):
        quote = normalized(quote or "")
        if not quote or quote not in self.text:
            raise ValueError("missing source evidence")
        if index:
            name = self.old[index - 1]
            if not self.clause(quote).targets(index, name, self.old.count(name) == 1):
                raise ValueError("unverified row")
        return quote

    def component(self, previous, food, link):
        """A proposal must match both the selected food and the named part."""
        matches = [
            p.row for p in self.parts if p.accepts(previous[p.row - 1], food, link)
        ]
        if not matches:
            return None
        index = matches[0]
        if (
            len(matches) != 1
            or self.old[index - 1] in self.excluded
            or any(DENIED.search(c.text) for c in self.for_row(index))
            or sum(p.row == index for p in self.parts) != 1
        ):
            raise ValueError("ambiguous component")
        return index

    def replacement(self, name):
        """Require both ends of the substitution. Negating a food is not removal."""
        if re.search(
            "不要|别换|没说|不用|不改|不换|不想|全[部都]?换|整餐|只留|只要|重来|假设|假如|如果|要是|说过|朋友说|是不是|[?？]",
            self.text,
        ):
            return None
        candidates = list(substitutions(self.text, self.old, name))
        if len(candidates) > 1 or any(
            GUARD.search(c.text) or KEEP.search(c.text)
            for i in candidates
            for c in self.for_row(i)
        ):
            raise ValueError("ambiguous substitution")
        return candidates[0] if candidates else None

    def missing_addition(self, added):
        # An explicit extra clause must be acknowledged even if the model
        # ignored it. Never invent nutrition or a serving to fill the gap.
        return any(
            EXTRA.match(c.text)
            and not DENIED.search(c.text)
            and not (c.names & self.excluded)
            and not (c.names & added)
            and not (c.names & set(self.old))
            for c in self.clauses
        )

    def addition(self, food, quote, *, replacement=False):
        name = normalized(food["name"])
        matching = [
            c for c in self.clauses if name in c.names and "不是" + name not in c.text
        ]
        if len(matching) != 1 or (quote is not None and name not in quote):
            raise ValueError("unverified new food")
        part = matching[0].text
        if name in self.excluded or (not replacement and DENIED.search(part)):
            raise ValueError("negated food")
        amount = explicit_amount(part)
        if amount is None and re.search(
            r"[零一二三四五六七八九十百千两\d](?:克|毫升|ml|g)", part
        ):
            raise ValueError("ambiguous portion")
        if amount and amount != (food["amount"], food["unit"]):
            raise ValueError("unverified portion")
        if not replacement and not (ADDITION.search(part) or name == part or amount):
            raise ValueError("unverified addition")
        return amount

    def edit(self, index, old, new, quote):
        """Choose one kind of change. No amount is borrowed from another clause."""
        clauses = self.for_row(index)
        if not clauses or self.old[index - 1] in self.excluded:
            raise ValueError("unverified target")
        if amount := self.portion(index, old):
            if (new["amount"], new["unit"]) != amount:
                raise ValueError("unverified portion")
            if quote and explicit_amount(quote, old) != amount:
                raise ValueError("inconsistent quote")
            return "portion", amount[0]
        if (old["amount"], old["unit"]) != (new["amount"], new["unit"]):
            raise ValueError("unrequested resize")
        for clause in clauses:
            if DENIED.search(clause.text):
                continue
            if values := nutrients(clause.text):
                if any(new["nutrition"].get(k) != v for k, v in values.items()):
                    raise ValueError("unverified nutrition")
                return "nutrition", values
            if new.get("differentRecipe") and RECIPE.search(clause.text):
                return "recipe", None
        return "keep", None


def serving_units(text, names):
    """Return only the units of explicit, unambiguous, named servings."""
    if not names or not text:
        return {}
    proof = Evidence([], [{"name": n} for n in names], text)
    keys = [normalized(name) for name in names]
    result = {}
    for name, key in zip(names, keys, strict=True):
        clauses = [c for c in proof.clauses if c.names == {key}]
        if keys.count(key) != 1 or len(clauses) != 1:
            continue
        clause = clauses[0]
        try:
            amount = clause.serving()
        except ValueError:
            continue  # Ranges, label denominators and multiple measures.
        if not amount:
            continue
        # A later weight can belong to an ingredient, e.g. coffee plus sugar.
        source = normalize_amounts(clause.text)
        match = METRIC.search(source)
        left, right = source[: match.start()], source[match.end() :]
        if right.startswith(key) or re.search(
            re.escape(key) + r",?(?:大约|约为?|大概|净重|共|是|重|喝了|吃了)*$", left
        ):
            result[name] = amount[1]
    return result
