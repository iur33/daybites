"""Pure language hints for routing. These functions never grant permissions."""

import re
import unicodedata
from typing import Literal, NotRequired, TypedDict

from ..context import MEALS
from ..domain.amounts import (
    METRIC,
    UNIT,
    amount_operation,
    normalize_amounts,
    single_measure,
)
from ..domain.mentions import MEAL_ALIASES as ALIASES
from ..domain.mentions import mask_mentions, mentions, normalized
from ..domain.units import AMOUNT_FIELD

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
    "为什么|(?:会|是否).*(?:吗|超|超过|变成|影响)|请问.*(?:多少|怎么)|[比差]原来.*多少|[还够]不够|(?:考虑|打算|计划).*(?:吃|喝|改|换)"
)
VETO = re.compile(
    "(?:先不|暂不|别|不要|不用|无需|不想|不需要|不许|(?<!能)不能|禁止|不准|不必|不)"
    "(?:再|真的|实际|直接|帮我|给我|去|做任何|对[^，。]{0,12}进行){0,2}"
    rf"(?:改|动|删|记账|记入|记下|入账|更新|调整|修改|变更|更正|提交|操作|保存|移除|换成|挪|移到|写入|添加|新增|录入|扣|{ASSIGN_MEAL})"
    "|(?:别|不要|不许|不用|不必|禁止)(?:再|帮我|给我|去)*(?:把|将)|先别|先不做|别碰|只(?:是想|想|要)?(?:问|看|知道|算|了解|比较|估算|咨询|讨论)|仅(?:问|需回答|计算|估算)|暂时不|取消(?:修改|操作)|保持原样"
)
CANCEL = re.compile(
    r"(?:但(?:是)?|其实|不过|我|那就|那|今天|现在|这次|还是|就|暂时|先){0,8}"
    r"(?:算了[, ]*)?(?:算了|(?:取消|放弃)(?:这次)?(?:更正|调整|操作|改动|修改|草稿)?|清空草稿|"
    r"(?:别|不想|不用|不要|不必|不需要|不)(?:再)?(?:调|动|改|更正|调整|修改)?了?)"
    r"[吧啦啊]?[?!。]*"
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
REMOVE = re.compile(
    "删|移除|划掉|撤掉|撤销|去掉(?![0-9])|作废|不算这|不计入|消掉|没有吃|没吃过|没吃[,。!？?]?($|麻烦)|抹掉|重复记|取消这笔"
)
REPLACE = re.compile(
    "替换|换成|漏算|配料|里面还有|更正为[^0-9]|不是.{1,24}是(?![0-9])|其实是(?![0-9])|名字|菜名|食材"
)
DESTINATION = re.compile(
    "移到|挪到|移至|归到|归入|算到|记到|转到|调到|放到|应该归|改到|改为|改成|其实是"
)
EXPLICIT_RECORD = re.compile(
    "已记|已入账|入账的|账本|已确认|记过的|登记(?:了|过)?的|录入的|记录过的|账上"
)


def compact(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).strip("。!")


def meal_text(value):
    for word, replacement in ALIASES.items():
        value = value.replace(word, replacement)
    return value


def information_question(text):
    if READ.search(text) or re.search(
        r"(?:热量|蛋白质|碳水|脂肪|纤维|钠).*(?:吗|么|呢|\?)$", text
    ):
        return True
    if CORRECTION.search(text):
        return False
    if re.search("请问|帮我看看|怎么看|评价一下|分析一下", text):
        return True
    # “吃了几个草莓” is a report. “吃了几个？” is a count request.
    return bool(COUNT_QUESTION.search(text) or INTERROGATIVE.search(text))


def separate_meal(text):
    text = re.sub("^(?:请|先|帮我|麻烦|我想|给我)+", "", compact(text))
    explicit = re.match(
        r"(?:另(?:开|起|新开|加)一[餐顿笔]|新记一[餐笔]|(?:刚刚?|又)加了.+(?:当|作|算作)(?:早饭|午饭|晚饭|早餐|午餐|晚餐|加餐|夜宵))",
        text,
    )
    return bool(explicit or (NEW_MEAL.search(text) and not CORRECTION.search(text)))


def ingredient_change(text, row):
    """Removing something inside a dish should never remove its ledger row."""
    return bool(
        REPLACE.search(text)
        or re.search(
            re.escape(compact(row["name"])) + "(?:里|中[的有]|带的|配的)", text
        )
    )


RENAMING = re.compile(
    r"(?:改(?:名)?[成为]|换[成为]|替换[成为]|更正为|改叫|实际是|其实是|应该是|不是[^,]{1,30},?(?:而)?是)"
)
COMPOSITION = re.compile(
    "配料|食材|漏算|漏记|去掉|加了|(?:里|中|还|放|内)有|包含|里面|做法|用油|去皮|营养"
)


def replacement_supported(text, old, new):
    """A rename needs a destination. A recipe adjustment needs the old dish.

    A compound name can contain the original dish with ingredients named
    separately in the instruction. Never accept arbitrary replacement data
    on the strength of an edit verb or the mention of a ledger name.
    """
    text = normalized(text)
    before, after = normalized(old["name"]), normalized(new["name"])
    if not after or not before:
        return False
    if after != before:
        if any(text[m.end() :].startswith(after) for m in RENAMING.finditer(text)):
            return True
        if (
            ingredient_change(text, old)
            and after in text
            and before in text.replace(after, "")
        ):
            return True
    if not ingredient_change(text, old) or not COMPOSITION.search(text):
        return False
    if after == before:
        return not RENAMING.search(text)
    # An ingredient may be inserted anywhere in a compound name. The
    # remainder must still be the original dish, in its original order.
    extra = len(after) - len(before)
    return extra > 0 and any(
        after[:i] + after[i + extra :] == before and after[i : i + extra] in text
        for i in range(len(before) + 1)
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
    return "草稿" not in text and bool(
        re.search("已记|入账|账本|记录|那笔|后者|登记的|录入的", text)
    )


class Quantity(TypedDict):
    kind: Literal["amount", "fraction", "subtract", "add"]
    value: float
    unit: NotRequired[Literal["g", "mL"]]


def measure_in(text):
    """Retain the source unit on every absolute amount or difference."""
    text = normalize_amounts(text)
    try:
        measure = single_measure(text)
    except ValueError:
        return None
    if not measure:
        return None
    if re.search(r"(?:不是|并非|不按|别按|不算|不要|纤维)(?:是|有|含量|为)?\d", text):
        return None
    return float(measure[1]), UNIT[measure[2].lower()]


def quantity(text) -> Quantity | None:
    text = normalize_amounts(text)
    # Relative amounts only apply to the whole dish. A half bowl, a second
    # quantity or an ingredient is not evidence for halving a recorded row.
    if re.search("一半|减半|二分之一|对半|折半", text):
        if METRIC.search(text) or re.search(
            "半[碗杯勺盒斤个份瓶]|一半多|一小半|大半|再加|另外|配料|里面|其中|酱汁|分摊|账单",
            text,
        ):
            return None
        return {"kind": "fraction", "value": 0.5}
    serving = measure_in(text)
    if not serving:
        return None
    n, unit = serving
    kind = amount_operation(text)
    return {"kind": kind, "value": n, "unit": unit} if kind else None


def item_quantity(text, row):
    """Use a shared quantity, or one unambiguous amount for this named food."""
    if len(METRIC.findall(normalize_amounts(text))) < 2:
        return quantity(text)
    parts = [
        p for p in re.split(r"[,、;]|以及|还有|和", text) if compact(row["name"]) in p
    ]
    return quantity(parts[0]) if len(parts) == 1 else None


def compute(q: Quantity | None, row) -> float | None:
    if not q or row["unit"] not in AMOUNT_FIELD or not row["amount"]:
        return None
    # Before unit-aware replies, stored questions could only refer to grams.
    if q["kind"] != "fraction" and q.get("unit", "g") != row["unit"]:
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


def abbreviated(name, text):
    stem = compact(name).split("(")[0]
    if len(stem) >= 2 and stem in text:
        return True
    return any(stem[:n] + "那个菜" in text for n in range(2, min(len(stem), 12)))


def requested_meal(text):
    """Resolve an assignment separately from meal names that select the source."""
    text = re.sub(r"当([早午晚])(?![餐饭])", r"\1餐", text)
    expression = rf"(?:{DESTINATION.pattern}|{ASSIGN_MEAL}|归|放|改至|挪至)(?:今[天日]|昨[天日]|前天)?({MEAL_LABEL})"
    if match := re.search(expression, meal_text(text)):
        return MEAL_IDS[match[1]]
    return None


MEAL_CHANGE = re.compile(
    r"(?:移到|移至|挪到|挪至|转到|归到|归入|放到|算到|记到)"
    r"[^,;。]*(?:[餐顿]|早上|中午|晚上|夜里)|"
    r"(?:换|调整|改|更正)(?:一?个|一下)?餐次|餐次(?:不对|有误|错|改)"
)
MEAL_REPLY = re.compile(
    rf"(?:请|帮我|那就|就|选|是)?(?:{DESTINATION.pattern}|{ASSIGN_MEAL})?({MEAL_LABEL})(?:吧|了|的)?"
)


def needs_meal(text):
    """Ask for the missing destination, never guess from a time or from the source."""
    return bool(
        MEAL_CHANGE.search(text)
        and not requested_meal(text)
        and not (REMOVE.search(text) or REPLACE.search(text))
        and not METRIC.search(normalize_amounts(text))
        and not quantity(text)
    )


def meal_reply(text):
    """Only an entire meal answer may complete a pending meal move locally."""
    if match := MEAL_REPLY.fullmatch(meal_text(text)):
        return MEAL_IDS[match[1]]
    return None


def source_scope(text):
    source = DESTINATION.split(text, 1)[0]
    return source, {key for key, label in MEALS.items() if label in source}


def source_meals(text):
    return source_scope(meal_text(text))[1]


def stated_meal(text):
    """One explicit meal marker for a new draft, never a multi-meal override."""
    value = meal_text(compact(text))
    value = re.sub("午餐肉|早餐店", "", value)
    labels = re.findall(MEAL_LABEL, value)
    if len(labels) != 1:
        return None
    label = labels[0]
    prefix, _, suffix = value.partition(label)
    if re.match("吗|呢|没吃|不吃", suffix) or value.endswith("?"):
        return None
    if re.fullmatch(
        r"(?:今天|昨天|补记|我|这是|这顿是|其实是|是|的|请|帮我|记一下)*", prefix
    ):
        return MEAL_IDS[label]
    assignment = re.search(
        r"(?:算是|算作|记为|记作|记到|记入|计入|当[作做]?|归到|归入|作为)(?:今[天日]的?|昨天的?)?$",
        prefix,
    )
    if not assignment or suffix not in ("", "吧", "了"):
        return None
    if re.search(
        r"(?:不|没|别|不要|不想|不能|是否|能否|可以|是不是|算不)(?:[把拿将用][^,;。]{1,16})?$",
        prefix[: assignment.start()],
    ):
        return None
    return MEAL_IDS[label]


def draft_destination(text):
    """Only a standalone assignment about the whole draft sets its meal."""
    text = meal_text(compact(text))
    if len(re.findall(MEAL_LABEL, text)) != 1:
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
    text = normalized(text)
    items = mentions(text, (r["name"] for r in rows))
    source, labels = source_scope(meal_text(mask_mentions(text, items)))
    selected = [r for r in rows if not labels or r["meal"] in labels]
    hits = {m.name for m in items}
    named = [r for r in selected if normalized(r["name"]) in hits]
    if not hits:
        # A spoken prefix or an omitted parenthetical is only a candidate.
        named = [r for r in selected if abbreviated(r["name"], source)]
    if (
        not hits
        and not named
        and labels
        and re.search("那份|那一份|这份|这一份|整餐|整顿|全部", source)
    ):
        named = selected
    return named


def total_weight(text, row):
    """Only enforce a numeric total if the user's answer actually fixes one."""
    if row["unit"] != "g" or not row["amount"]:
        return None
    serving = measure_in(text)
    n = serving[0] if serving and serving[1] == "g" else None
    if re.search("另加|另外|额外|另算|不含|没算|不包括", text):
        return row["amount"] + n if n is not None else None
    if n is not None and (
        re.search("一共|总共|总量|总重|合计|仍是|仍为", text) or METRIC.fullmatch(text)
    ):
        return n
    if re.search(
        "包含|算在|算进|里面|里头|原量|原来|不变|照旧|总重没|沿用|包括|没错|^对[的啊]?$",
        text,
    ):
        return row["amount"]
    return None
