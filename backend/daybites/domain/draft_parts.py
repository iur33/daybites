"""Bind a change of edible parts to one row of a pending meal, never the ledger."""

import re
from dataclasses import dataclass

from .amounts import METRIC, explicit_amount, normalize_amounts
from .draft_reference import EGG, PREFIX, aliases, draft_subject
from .mentions import GUARD, KEEP, normalized

WHITE = {"蛋清", "鸡蛋清", "蛋白", "鸡蛋白"}
YOLK = {"蛋黄", "鸡蛋黄"}
PAIRS = [(WHITE, YOLK), (YOLK, WHITE)]
DENY = re.compile(
    rf"{GUARD.pattern}|{KEEP.pattern}|别|不要|没说|不是|不用|不想|假如|如果|假设|可能|是否|[?？]|还是|或者|说过"
)
PART = r"([\u3400-\u9fff]{1,12})"
SKIP = r"(?:没(?:有)?|未|不)[吃喝]|剩下|丢掉|扔掉"
OMIT = re.compile(rf"(?:{SKIP}|去掉|去除|剔除|不含|不加|去)了?{PART}")
LEFT = re.compile(rf"{PART}(?:我)?(?:{SKIP})了?")
RETAIN = re.compile(r"(?:仅|只)(?:吃|喝|要|算|留|记)了?")


def simple(name):
    return re.sub(r"[()·,]|仅(?:保留)?|只吃|只含", "", name)


@dataclass(frozen=True)
class PartChange:
    row: int
    clause: str
    part: str
    only: bool
    amount: tuple[float, str] | None

    def accepts(self, old, food, link):
        if link:
            index, raw = link
            quote = normalized(raw or "")
            if index != self.row or not quote or self.clause not in quote:
                return False
        if not old["amount"] or old["unit"] != food["unit"]:
            return False
        # The old amount includes the rejected part. Never add weight, apply a
        # bare number from another clause, or silently convert mass to volume.
        if self.amount and self.amount != (food["amount"], food["unit"]):
            return False
        if not food["amount"] or not 0 < food["amount"] < old["amount"]:
            return False
        before, after = normalized(old["name"]), normalized(food["name"])
        roots = aliases(before)
        if after == before:
            return False
        labels = {self.part}
        if not self.only:
            labels = {"去" + self.part, "不含" + self.part, "无" + self.part}
            if self.part.endswith("皮"):
                labels.add("去皮")
        if any(
            simple(after) in (root + label, label + root)
            for root in roots
            for label in labels
        ):
            return True
        # Complementary names allow e.g. a retained component to be named
        # instead of repeating the excluded component in the new food label.
        if roots & EGG:
            for group, complement in PAIRS:
                if self.part in group:
                    keep = group if self.only else complement
                    return simple(after) in keep | {r + k for r in roots for k in keep}
        return self.only and self.part in before and simple(after) == self.part


def part_changes(names, clauses):
    """Resolve the original object and the component independently of model output."""
    references = [aliases(name) for name in names]
    for clause in clauses:
        if DENY.search(clause):
            continue
        text = PREFIX.sub("", clause).rstrip("。!")
        ref = draft_subject(text, names)
        if not ref:
            continue
        row, body = ref
        body = re.sub(r"^(?:的|里面的|我|其实|实际|是|也)+", "", body)
        only = RETAIN.match(body)
        amount = None
        if only:
            retained = normalize_amounts(body[only.end() :])
            if metric := METRIC.search(retained):
                if metric.start() and metric.end() != len(retained):
                    continue
                amount = explicit_amount(metric[0])
                retained = retained[: metric.start()] + retained[metric.end() :]
            hit = re.fullmatch(PART, retained)
        else:
            hit = OMIT.fullmatch(body) or LEFT.fullmatch(body)
        if not hit:
            continue
        part = hit[1]
        if any(part in labels for labels in references) or re.search(
            r"没|别|不要|和|换|改|加|全|一半|一部分|克|毫升|一[个份碗口]|完了?$", part
        ):
            continue
        yield PartChange(row, text, part, bool(only), amount)
