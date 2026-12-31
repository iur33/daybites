"""Read-only shared bill estimates. Keep per-item totals and share arithmetic separate."""

import re
import unicodedata

from pydantic import BaseModel

from .domain.amounts import spoken_number
from .schema import Name, Number


class BillItem(BaseModel):
    name: Name
    kcal: Number


CHINESE = "零一二两三四五六七八九十百"
FRACTION = re.compile(
    rf"(?<![{CHINESE}\d])([{CHINESE}]{{1,6}})分之([{CHINESE}]{{1,6}})"
    rf"(?![{CHINESE}\d克毫升勺碗盒瓶包袋个份片])"
)


def written_fraction(match):
    bottom = "100" if match[1] == "百" else spoken_number(match[1])
    top = spoken_number(match[2])
    return f"{top}/{bottom}" if top.isdigit() and bottom.isdigit() else match[0]


def normalize_share(text):
    text = FRACTION.sub(written_fraction, unicodedata.normalize("NFKC", text))
    # Common shorthand 15~20% must not silently collapse to the upper endpoint.
    return re.sub(
        r"(?<![\d./])(?<!百分之)(\d{1,3}(?:\.\d+)?)\s*([~〜至到-])\s*(?=\d{1,3}(?:\.\d+)?\s*%)",
        r"\1%\2",
        text,
    )


def share_range(text):
    text = normalize_share(text)
    matches = list(
        re.finditer(
            r"(?<![\d.])(?:(\d{1,3})\s*/\s*(\d{1,3})(?![\d年月日号克g毫升勺碗盒瓶包袋个份片])|百分之(\d{1,3}(?:\.\d+)?)|(\d{1,3}(?:\.\d+)?)\s*%)",
            text,
        )
    )
    if not 1 <= len(matches) <= 2:
        return None
    if len(matches) == 2 and not re.fullmatch(
        r"\s*[~〜至到-]\s*", text[matches[0].end() : matches[1].start()]
    ):
        return None
    ratios = []
    for match in matches:
        numerator, denominator, zh, pct = match.groups()
        if denominator and not int(denominator):
            return None
        ratio = (
            int(numerator) / int(denominator) if denominator else float(zh or pct) / 100
        )
        if not 0 < ratio <= 1:
            return None
        ratios.append(ratio)
    return min(ratios), max(ratios)


def estimate(items, bounds):
    low, high = bounds
    mid = (low + high) / 2
    # Round cumulative sums so the displayed rows always add up to the headline.
    total = previous = 0
    lines = []
    for item in items:
        total += item.kcal
        current = round(total * mid)
        lines.append(f"{item.name} {current - previous}")
        previous = current
    label = f"{mid:.1%}"
    value = f"{previous} kcal"
    if low != high:
        label = f"{low:.1%}–{high:.1%}"
        value = (
            f"{round(total * low)}–{round(total * high)} kcal（中值 {previous} kcal）"
        )
    return (
        f"个人约 {value}。按计入菜品合计约 {total:g} kcal 的 {label} 估算。\n"
        + ("各项中值" if low != high else "各项估算")
        + "（kcal）："
        + "、".join(lines)
        + "。\n未注明份量按常见份估算，账本未变。"
    )


def bill_reply(items, bounds, excluded):
    reply = estimate(items, bounds)
    if excluded:
        reply += "\n未计入：" + "、".join(excluded) + "。"
    return reply


def repeat_share(text, evidence, now):
    """Only a pure ratio change may reuse the immediately preceding server estimate."""
    bill = evidence.get("bill")
    if not bill or now >= bill["until"]:
        return None
    raw = re.sub(r"[\s,。!?]", "", normalize_share(text))
    ratio = r"(?:\d{1,3}/\d{1,3}|百分之\d{1,3}(?:\.\d+)?|\d{1,3}(?:\.\d+)?%)"
    if not re.fullmatch(
        rf"(?:那|再|还是|这次|我|就|只|按|改成|换成|改为|算作|吃了|算我|占|整单|总量|的|比例|大约|约)*"
        rf"{ratio}(?:[~〜至到-]{ratio})?(?:呢|吧|算|来算|重算|估算|算一下|左右|再算一次)*",
        raw,
    ):
        return None
    bounds = share_range(raw)
    if not bounds:
        return None
    items = [BillItem.model_validate(i) for i in bill["items"]]
    return "沿用上次整单估值。" + bill_reply(items, bounds, bill["excluded"])
