"""Referents shared by the ledger, edit validator and draft reconciler."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta

from .rice import NAMES, is_plain_rice

MEAL_ALIASES = {
    "中午": "午餐",
    "午饭": "午餐",
    "早饭": "早餐",
    "早上": "早餐",
    "早晨": "早餐",
    "晚饭": "晚餐",
    "晚上": "晚餐",
    "夜宵": "加餐",
    "宵夜": "加餐",
}

# A local constraint must have its own object. A general veto stays global.
GUARD = re.compile(
    r"(?:先|请|暂时)?(?:别|不用|不要|无需|不许|不必|不需要|不)(?:再)?(?:动|改|调整|修改|碰|变动)(?:了)?"
)
KEEP = re.compile(r"(?:先|暂时)?(?:保持|维持)?(?:不变|照旧|原样|不动)")


def normalized(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold()


@dataclass(frozen=True)
class Mention:
    start: int
    end: int
    name: str


def mentions(text, names):
    """Leftmost longest matches, including a second, standalone short name.

    Callers pass normalized text so spans remain usable for clause boundaries.
    Exact ledger names win. A synonym is usable only if it has one referent.
    """
    vocabulary = {normalized(name) for name in names} - {""}
    mapping = {name: name for name in vocabulary if name in text}
    rice = [name for name in vocabulary if is_plain_rice(name)]
    if len(rice) == 1:
        for alias in NAMES:
            if alias in text:
                mapping.setdefault(alias, rice[0])
    if not mapping:
        return []
    pattern = "|".join(map(re.escape, sorted(mapping, key=len, reverse=True)))
    return [
        Mention(m.start(), m.end(), mapping[m[0]]) for m in re.finditer(pattern, text)
    ]


def mask_mentions(text, items):
    """Preserve offsets while finding other words outside known food names."""
    masked = list(text)
    for item in items:
        masked[item.start : item.end] = [" "] * (item.end - item.start)
    return "".join(masked)


ORDINAL = re.compile(
    r"(?:第([1-9]\d?|[一二三四五六七八九十])(?:个|道|样|项|行|条|份|盘|碗)|([前后])面?的|最后一(?:份|项|道|行))"
)


def row_number(text, count):
    """One-based index into a displayed revision, never a stable database id."""
    match = ORDINAL.search(text)
    if not match:
        return None
    if token := match[1]:
        return (
            int(token) if token.isdigit() else "一二三四五六七八九十".index(token) + 1
        )
    return 1 if match[2] == "前" else count


def referenced_days(text, today):
    """Resolve only explicit, unambiguous dates. Keep the user's order."""
    days = []
    for hit in re.finditer(
        r"今[天日早晚夜]|昨[天日早晚夜]|大前天|前天|\d{4}-\d\d-\d\d", text
    ):
        word = hit[0]
        try:
            when = (
                date.fromisoformat(word)
                if "-" in word
                else today - timedelta(days="今昨前大".index(word[0]))
            )
        except ValueError:
            continue
        if when not in days:
            days.append(when)
    return days
