"""Scope an explicit refusal to a food, including a coordinated list."""

import re

from .amounts import METRIC, normalize_amounts
from .mentions import mentions, normalized

NEGATIVE = (
    r"(?:没(?:有)?|未(?:曾)?|不(?:要|用|必|想|许|准)?|别|无需|勿|禁止)"
    r"(?:再|又|还|给我|帮我|继续)*(?:[吃喝]|添加|加入?|添|补上?|来|记(?:录|上|下)?|放入?|计入)"
    r"(?!完|够|饱|餐|住)"
)
SERVING = (
    rf"(?:{METRIC.pattern}|[这那半一二三四五六七八九十两\d]+[份道项个盘碗杯瓶块])?"
)
BEFORE = re.compile(rf"{NEGATIVE}(?:了|过|上)?{SERVING}$")
AFTER = re.compile(
    rf"^{SERVING}(?:我|都|也|其实|先|暂时)*{NEGATIVE}(?:了|过|进来|吧|啦)*(?:$|[,。;!?])"
)
TOGETHER = re.compile(rf"{SERVING}(?:、|和|或|以及|还有){SERVING}")


def excluded_foods(text, names):
    """Do not mistake a modifier such as 不加糖的 for a veto on the drink."""
    text = normalize_amounts(normalized(text))
    groups = []
    for hit in mentions(text, names):
        if not groups or not TOGETHER.fullmatch(text[groups[-1][-1].end : hit.start]):
            groups.append([])
        groups[-1].append(hit)
    rejected = set()
    for group in groups:
        left = text[: group[0].start]
        right = text[group[-1].end :]
        if (BEFORE.search(left) and not right.startswith("的")) or AFTER.match(right):
            rejected.update(hit.name for hit in group)
    return rejected
