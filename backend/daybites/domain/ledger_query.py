"""Compile fully covered diary questions into set operations before arithmetic."""

import re
from dataclasses import dataclass
from typing import Literal

from .mentions import MEAL_ALIASES, mask_mentions, mentions, normalized

# A shortcut is valid only if every token belongs to this small query language.
# Arbitrary requests (including corrections + questions) stay with the agent.
ASK = re.compile(
    "为什么|怎么|多少|多高|哪[里些个道餐项]|来源|来自|合计|汇总|贡献|明细|分布|分析|"
    "这么[高多]|那么[多高]|算的|算出来|占|比例|排[行名]|超了|超标|查一下|看一下|看看|相差"
)
EXCLUDE = re.compile("(?:扣|剔|排|去)?除(?!外)[了去掉]?|不算|去掉|不包括|不含")
SUFFIX = re.compile("以外|除外|之外")
DIFFERENCE = re.compile("相差|差了?多少|差值|比[^,;。]*[多少高低]了?多少")
SHARE = re.compile("占|比例|百分比")
WORDS = re.compile(
    r"\d+(?:\.\d+)?(?:mg|千卡|kcal|毫克)|\d{4}-\d\d-\d\d|"
    "大前天|前天|[今昨][天日]|当天|全天|一整天|这一天|整天|这一?[餐顿]|那一?[份餐顿]|"
    "账本|已确认|已记录|已入账|记录|总共|一共|加起来|总计|总量|主要|所有|全部|每项|分别|"
    "其余|其他|剩余|剩下?|食物|菜品|里面|提供|含有|包含|摄入量?|含量|贡献|带来|"
    "占比|百分比|比例|相差|差值|差了?|相比|比较|比|合计|汇总|排名|排行|多少|多高|分布|明细|"
    "来自|来源|怎么来的|哪里|哪些|哪个|哪一[餐项]|怎么|为什么|这么|那么|超标|分析(?:一下)?|"
    "算一下|算算|看一下|查一下|看看|请问|帮我|请|以及|还有|吃了|喝了|"
    r"[ ?。!,、;:+的了我含有是在里总还多少高和与及后占呢吗啊呀]"
)


@dataclass(frozen=True)
class Scope:
    meals: tuple[str, ...] = ()
    names: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()

    def select(self, rows):
        available = [r for r in rows if not self.meals or r["meal"] in self.meals]
        known = {normalized(r["name"]) for r in available}
        if not known.issuperset((*self.names, *self.exclude)):
            return []
        selected = [
            r
            for r in available
            if normalized(r["name"]) not in self.exclude
            and (not self.names or normalized(r["name"]) in self.names)
        ]
        if not {r["meal"] for r in selected}.issuperset(self.meals):
            return []
        return selected


@dataclass(frozen=True)
class LedgerQuery:
    fields: tuple[str, ...]
    scope: Scope
    operation: Literal["sum", "share", "difference"] = "sum"
    reference: Scope | None = None

    def project(self, rows):
        selected = self.scope.select(rows)
        other = self.reference.select(rows) if self.reference else selected
        if not selected or not other:
            return None
        if self.operation == "share" and not all(row in other for row in selected):
            return None
        return selected, other


def question(message):
    return {"action": "keep", "foods": [], "reply": message}


def ratio(fields, items, named, other, labels, meals):
    """The named numerator may occupy just one meal in a day-wide total."""
    marker = SHARE.search(other)
    left = tuple(dict.fromkeys(m.name for m in items if m.end <= marker.start()))
    right = tuple(dict.fromkeys(m.name for m in items if m.start >= marker.end()))
    before = tuple(key for key in meals if labels[key] in named[: marker.start()])
    after = tuple(key for key in meals if labels[key] in named[marker.end() :])
    whole = re.search(
        "全天|一整天|全日|当天|今天|今日|昨天|昨日|整天", other[marker.end() :]
    )
    if not left and not before:
        return question("请说明要计算哪种食物或哪餐的占比。")
    if not left and not right and not whole and not after:
        # A breakdown by item within one meal.
        return LedgerQuery(fields, Scope(before))
    numerator = Scope(before or after, left)
    denominator = Scope(() if whole else (after or before), right)
    return LedgerQuery(fields, numerator, "share", denominator)


def parse(text, rows, labels, fields, *, requested=False):
    text = normalized(text)
    if not requested and not ASK.search(text):
        return None
    items = mentions(text, (r["name"] for r in rows))
    # Mask object names first. A food can itself contain a meal or nutrient name.
    other = mask_mentions(text, items)
    keys = []
    for key, (_, _, pattern) in fields.items():
        if re.search(pattern, other):
            keys.append(key)
            other = re.sub(pattern, lambda m: " " * len(m[0]), other)
    if not keys:
        return None
    for word, meal in MEAL_ALIASES.items():
        other = other.replace(word, meal)
    named = other
    meals = tuple(k for k, label in labels.items() if label in other)
    for key in meals:
        other = other.replace(labels[key], " " * len(labels[key]))
    exclude, suffix = EXCLUDE.search(other), SUFFIX.search(other)
    operation = (
        "difference"
        if DIFFERENCE.search(other)
        else "share"
        if SHARE.search(other)
        else "sum"
    )
    if "比" in other and operation == "sum":
        return None  # Never answer an unresolved comparison with a combined total.
    rest = WORDS.sub("", SUFFIX.sub(" ", EXCLUDE.sub(" ", other))).strip()
    if rest:
        # Preserve ambiguous actions, quantities and advice for the full turn.
        if (not meals and not items and "账本" not in text) or re.search(
            r"\d|[改调记删换吃喝补移挪加减会要别不没能再]|如果|假[如设]|建议|每|如何|适合|够|应该|一[份杯碗]",
            rest,
        ):
            return None
        return question("未匹配到全部指定的食物。请核对账本中的名称和餐次。")
    names = tuple(dict.fromkeys(m.name for m in items))
    if exclude or suffix:
        if (
            not names
            or operation != "sum"
            or (exclude and exclude.start() > items[0].start and not suffix)
        ):
            return question("请指定同一餐中需要排除的食物，再计算其余记录。")
        if (suffix and suffix.start() < items[-1].end) or (
            exclude
            and re.search("[,;。]|[以之]外|后", text[exclude.end() : items[-1].start])
        ):
            return None
        return LedgerQuery(tuple(keys), Scope(meals, exclude=names))
    fields = tuple(keys)
    if operation == "difference":
        if len(meals) == 2 and len(names) <= 1:
            first, second = (Scope((meal,), names) for meal in meals)
        elif len(names) == 2 and len(meals) <= 1:
            first, second = (Scope(meals, (name,)) for name in names)
        else:
            return question("请指定要比较的两种食物或两个餐次。")
        return LedgerQuery(fields, first, operation, second)
    if operation == "share":
        return ratio(fields, items, named, other, labels, meals)
    return LedgerQuery(fields, Scope(meals, names))
