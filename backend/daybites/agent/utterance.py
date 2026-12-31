"""Pure language hints for routing. These functions never grant permissions."""

import re
import unicodedata
from datetime import date, timedelta
from typing import Literal, TypedDict

from ..context import MEALS

# These identify explicit constraints or shortcuts. A missing verb is not a veto.
MEAL_IDS = {label: key for key, label in MEALS.items()}
MEAL_LABEL = "|".join(MEAL_IDS)
# A negated assignment like 别算晚餐 is specific to a meal, not a food or amount.
ASSIGN_MEAL = (
    rf"(?:归[到入]?|算[作是到]?|记[作到为]|当作|计入|放到|转到)(?={MEAL_LABEL})"
)
HYPOTHESIS = re.compile(
    "假如|如果|假设|要是|试算|模拟|仅供参考|打个比方|举个例|会怎样|会怎么样|"
    "差多少|有什么影响|的影响|合适吗|对吗|建议|怎么吃|能不能吃|可不可以吃|"
    "为什么|请问.*(?:多少|怎么)|[比差]原来.*多少|[还够]不够|(?:考虑|打算|计划).*(?:吃|喝|改|换)"
)
VETO = re.compile(
    "(?:先不|暂不|别|不要|不用|无需|不想|不需要|不许|(?<!能)不能|禁止|不准|不必|不)"
    "(?:再|真的|实际|直接|帮我|给我|去|做任何|对[^，。]{0,12}进行){0,2}"
    rf"(?:改|动|删|记账|记入|记下|入账|更新|调整|修改|变更|更正|提交|操作|保存|移除|换成|挪|移到|写入|添加|新增|录入|扣|{ASSIGN_MEAL})"
    "|先别|先不做|别碰|只(?:是想|想|要)?(?:问|看|知道|算|了解|比较|估算|咨询|讨论)|仅(?:问|需回答|计算|估算)|暂时不|取消(?:修改|操作)|保持原样"
)
CANCEL = re.compile(
    r"(?:那就|还是|那)?(?:算了[，, ]*)?(?:不改了|别动了|不用了|不需要了|取消(?:修改|这次修改)?|放弃(?:草稿|修改)|算了)[。!！ ]*"
)
READ = re.compile(
    "多少|几大卡|几千卡|吃了什么|怎么回事|会不会|"
    "(?:热量|蛋白质|脂肪|碳水|钠|纤维|营养|价格|单价).*(?:来源|来自|明细|分析|高吗|了吗|达标|合适)|"
    "饮食总结|总结今天|总结这周|周报|营养分析|饮食搭配|怎么选|有多重|可以吃|还能吃|"
    "能否吃|是否合理|有没有记录|查[一看]|回顾|列出|帮我分析|看我今[天日]的数据|"
    "热量汇总|总热量|高不高|算不算多"
)
# A question word asks for missing information. A question mark on its own
# is also common on polite edits and on answers to a clarification.
INTERROGATIVE = re.compile(
    r"(?:什么|哪[些一几种个天顿餐]|为[何啥]|谁|怎样|怎么样|如何).*\?$"
)
COUNT_QUESTION = re.compile(
    r"(?<![十百千万这那前后近第有每\d])几(?:顿|餐|样|种|道|次|份|个|笔|克|毫升)"
    r"(?:(?:了|呢|啊|呀)?|.*\?)$"
)
CORRECTION = re.compile(
    "更正|纠正|改错|修改|改成|改到|改为|调整|调到|减到|加到|换成|替换|挪到|移到|"
    "记多|记少|错了|记错|漏算|其实|实际|应该是|应为|归到|归晚|移除|划掉|撤掉|删|"
    "多算|少算|没吃|吃剩|只[吃喝]|剩|少[吃喝]|减半|减去|扣掉|一半|二分之一|原来那|之前那|账本|已记|那份"
)
NEW_MEAL = re.compile(
    r"^(?:新的一餐|另外一餐|另记|重新记一餐|换一餐|下一顿|另外[吃喝]了|又[吃喝]了|再记一笔)|"
    r"^(?:今天|刚才|刚刚)?(?:早饭|早餐|午饭|午餐|晚饭|晚餐|加餐|夜宵|早上|中午|晚上)"
    r"(?:我)?(?:又|还|刚)?[吃喝]了.+"
)
PRICE = re.compile(
    r"单价|价格|每.+(?:元|块钱)|(?:元|块钱)[/每]|[0-9.]+[/／][0-9.]+(?:克|g)"
)
MEMORIZE = re.compile("记住|记下|记进|保存|存起来|记一下|记录一下|记到|存到|录入")
GRAMS = re.compile(
    r"(?<![\d./-])(\d{1,5}(?:\.\d{1,3})?)\s*(?:克|g)(?![a-zA-Z])", re.IGNORECASE
)
REMOVE = re.compile(
    "删|移除|划掉|撤掉|撤销|去掉(?![0-9])|作废|不算这|不计入|消掉|没有吃|没吃过|没吃[,。!？?]?($|麻烦)|抹掉|重复记|取消这笔"
)
REPLACE = re.compile(
    "替换|换成|漏算|配料|里面还有|更正为[^0-9]|不是.{1,24}是(?![0-9])|其实是(?![0-9])|名字|菜名|食材"
)
DESTINATION = re.compile(
    "移到|挪到|移至|归到|归入|算到|记到|转到|调到|放到|应该归|改到|改为|改成|其实是"
)
EXPLICIT_RECORD = re.compile("已记|已入账|入账的|账本|已确认|记过的")
ALIASES = {
    "中午": "午餐",
    "午饭": "午餐",
    "早饭": "早餐",
    "早上": "早餐",
    "晚饭": "晚餐",
    "晚上": "晚餐",
    "夜宵": "加餐",
}


def compact(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).strip("。!")


def meal_text(value):
    for word, replacement in ALIASES.items():
        value = value.replace(word, replacement)
    return value


def excluded_meal(text):
    """An explicit 'leave X alone, only edit Y' is scoped to a different meal."""
    m = re.fullmatch(
        r"(?:别动|别改|不要改|不要动)(早餐|午餐|晚餐|加餐),只(?:把|改|调整)?(早餐|午餐|晚餐|加餐)(.+)",
        text,
    )
    if m and m[1] != m[2] and not any(v in m[3] for v in MEALS.values()):
        return m[2] + m[3]
    return None


def information_question(text):
    if READ.search(text):
        return True
    if CORRECTION.search(text):
        return False
    if re.search("请问|帮我看看|怎么看|评价一下|分析一下", text):
        return True
    # “吃了几个草莓” is a report. “吃了几个？” is a count request.
    return bool(COUNT_QUESTION.search(text) or INTERROGATIVE.search(text))


def restriction(fields, *, query=False):
    if query or fields.get("consult") == "1":
        return "readonly"
    for raw in (fields.get("ask", ""), fields.get("text", "")):
        text = compact(raw)
        text = excluded_meal(text) or text
        if not text:
            continue
        if HYPOTHESIS.search(text):
            return "hypothetical"
        if VETO.search(meal_text(text)) or re.search(
            "别记了|不记了|不记录|不要记录|仅供|不要把|不要将|别把|不要做|先不用", text
        ):
            return "declined"
        if information_question(text):
            return "question"
    return None


def separate_meal(text):
    text = compact(text)
    return bool(NEW_MEAL.search(text) and not CORRECTION.search(text))


def ingredient_change(text, row):
    """Removing something inside a dish should never remove its ledger row."""
    return bool(
        REPLACE.search(text)
        or re.search(
            re.escape(compact(row["name"])) + "(?:里|中[的有]|带的|配的)", text
        )
    )


def disowned(intent):
    """A quoted denial about who ate the item can support a deletion preview."""
    return bool(
        intent
        and intent.kind == "revise_record"
        and intent.target
        and intent.quote
        and re.search(
            r"不(?:属于|是)我|别人(?:的|吃)|我(?:根本)?没[吃喝]", intent.quote
        )
    )


def recorded_scope(text):
    return "草稿" not in text and bool(re.search("已记|入账|账本|记录|那笔|后者", text))


class Quantity(TypedDict):
    kind: Literal["amount", "fraction", "subtract", "add"]
    value: float


def grams(text):
    amounts = GRAMS.findall(text)
    if len(amounts) == 1 and not re.search(
        r"每|单价|营养表|总价|[0-9][~至到-][0-9]|(?:克|g)(?:蛋白质|脂肪|碳水)", text
    ):
        return float(amounts[0])
    return None


_DIGITS = "零一二三四五六七八九"
_SPOKEN_GRAMS = re.compile(
    r"(?<![点\d零一二两三四五六七八九十百千万])([零一二两三四五六七八九十百千]{1,9})(?=克|[gG])"
)


def normalize_grams(text):
    """Read explicit metric amounts, leaving shorthand and ranges ambiguous."""

    def number(match):
        original = match[0]
        rest = original.replace("两", "二")
        value = 0
        last = 10000
        for scale, unit in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
            if not rest:
                break
            if unit and unit not in rest:
                continue
            prefix, rest = rest.split(unit, 1) if unit else (rest, "")
            if not value and scale == 10 and not prefix:
                prefix = "一"
            if value and last > scale * 10:
                if not prefix.startswith("零"):
                    return original  # 一百五 could mean either 105 or 150.
                prefix = prefix[1:]
            if len(prefix) != 1 or prefix not in _DIGITS[1:]:
                return original
            value += _DIGITS.index(prefix) * scale
            last = scale
        return str(value)

    return _SPOKEN_GRAMS.sub(number, text)


FINAL_AMOUNT = re.compile(
    r"(?:[到至为成是按]|实际[吃喝]了?|只[吃喝]了?|总[重量])(?:大约|约)?\d"
)


def quantity(text) -> Quantity | None:
    # Relative amounts only apply to the whole dish. A half bowl, a second
    # quantity or an ingredient is not evidence for halving a recorded row.
    if re.search("一半|减半|二分之一|对半|折半", text):
        if GRAMS.search(text) or re.search(
            "半[碗杯勺盒斤个份瓶]|一半多|一小半|大半|再加|另外|配料|里面|其中|酱汁|分摊|账单",
            text,
        ):
            return None
        return {"kind": "fraction", "value": 0.5}
    n = grams(text)
    if n is None:
        return None
    if FINAL_AMOUNT.search(text):
        return {"kind": "amount", "value": n}
    if re.search("剩|少[吃喝]|扣掉|减少了?|减去|去掉|没吃|再[减少]", text):
        return {"kind": "subtract", "value": n}
    if re.search("多[吃喝]|额外|另加|加了|再加|增加|多了?[0-9]+克|又[吃喝]|加上", text):
        return {"kind": "add", "value": n}
    return {"kind": "amount", "value": n}


def interpreted_quantity(text, intent, base, proposed):
    """A quoted change can be explicit or implied by an exact difference.

    Some models return a final weight without the optional delta. Never
    reinterpret a stated final amount or a bare number as a difference.
    """
    q = quantity(text)
    if not (
        q
        and q["kind"] == "amount"
        and intent
        and intent.quote
        and intent.kind == "revise_record"
    ):
        return q
    quote = compact(intent.quote)
    if grams(quote) != q["value"] or FINAL_AMOUNT.search(text):
        return q
    if intent.delta:
        return Quantity(kind=intent.delta, value=q["value"])
    if not (base and proposed and intent.target and GRAMS.search(quote).start() > 0):
        return q
    if round(abs(base - proposed), 3) == q["value"]:
        return Quantity(kind="subtract" if proposed < base else "add", value=q["value"])
    return q


def item_quantity(text, row):
    """Use a shared quantity, or one unambiguous amount for this named food."""
    if len(GRAMS.findall(text)) < 2:
        return quantity(text)
    parts = [
        p for p in re.split(r"[,、;]|以及|还有|和", text) if compact(row["name"]) in p
    ]
    return quantity(parts[0]) if len(parts) == 1 else None


def compute(q: Quantity | None, row) -> float | None:
    if not q or row["unit"] != "g" or not row["amount"]:
        return None
    if q["kind"] == "fraction":
        n = row["amount"] * q["value"]
    elif q["kind"] == "subtract":
        n = row["amount"] - q["value"]
    elif q["kind"] == "add":
        n = row["amount"] + q["value"]
    else:
        n = q["value"]
    return round(n, 3) if 0 < n <= 50000 else None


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


def abbreviated(name, text):
    stem = compact(name).split("(")[0]
    if len(stem) >= 2 and stem in text:
        return True
    return any(stem[:n] + "那个菜" in text for n in range(2, min(len(stem), 12)))


def source_scope(text):
    source = DESTINATION.split(text, 1)[0]
    return source, {key for key, label in MEALS.items() if label in source}


def source_meals(text):
    return source_scope(meal_text(text))[1]


def draft_destination(text):
    """Only a standalone assignment about the whole draft sets its meal."""
    text = meal_text(compact(text))
    if len(re.findall(MEAL_LABEL, text)) != 1 or restriction({"text": text}):
        return None
    for clause in re.split("[,。;]", text):
        change = re.fullmatch(
            rf"(?:把|将)?(?:这[顿餐]|整[顿餐]|草稿|餐次)"
            rf"(?:{DESTINATION.pattern}|{ASSIGN_MEAL})({MEAL_LABEL})",
            clause,
        )
        if change:
            return MEAL_IDS[change[1]]
    return None


def named_transfer(rows, text):
    """A unique food followed by a single meal can prove just that move.

    A label before the name may instead identify the source. Do not infer an
    action here: the caller must match the full before/after pair exactly.
    """
    text = meal_text(text)
    parts = re.split(rf"({MEAL_LABEL})", text)
    if len(parts) != 3 or re.search("不|没|别|勿|禁止", text):
        return None
    names = [r for r in rows if compact(r["name"]) in text]
    if len(names) != 1 or compact(names[0]["name"]) not in parts[0]:
        return None
    row = names[0]
    return row, {**row, "meal": MEAL_IDS[parts[1]]}


def matched(rows, text):
    """Match against the source, never a destination meal in a move request."""
    text = meal_text(text)
    source, labels = source_scope(text)
    selected = [r for r in rows if not labels or r["meal"] in labels]
    named = [r for r in selected if compact(r["name"]) in text]
    if not named:
        # A spoken prefix or an omitted parenthetical is only a candidate.
        named = [r for r in selected if abbreviated(r["name"], source)]
    if (
        not named
        and labels
        and re.search("那份|那一份|这份|这一份|整餐|整顿|全部", source)
    ):
        named = selected
    # A longer, explicit name wins over a substring inside that same name.
    return [
        r
        for r in named
        if not any(
            r["name"] != other["name"]
            and r["name"] in other["name"]
            and r["name"] not in text.replace(compact(other["name"]), "")
            for other in named
        )
    ]


def total_weight(text, row):
    """Only enforce a numeric total if the user's answer actually fixes one."""
    if row["unit"] != "g" or not row["amount"]:
        return None
    n = grams(text)
    if re.search("另加|另外|额外|另算|不含|没算|不包括", text):
        return row["amount"] + n if n is not None else None
    if n is not None and (
        re.search("一共|总共|总量|总重|合计|仍是|仍为", text) or GRAMS.fullmatch(text)
    ):
        return n
    if re.search(
        "包含|算在|算进|里面|里头|原量|原来|不变|照旧|总重没|沿用|包括|没错|^对[的啊]?$",
        text,
    ):
        return row["amount"]
    return None
