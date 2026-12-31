"""Explicit quantities shared by draft edits and recorded portions."""

import re

_DIGITS = "零一二三四五六七八九"
_SPOKEN_AMOUNT = re.compile(
    r"(?<![点\d零一二两三四五六七八九十百千万])([零一二两三四五六七八九十百千]{1,9})(?=克|[gG]|毫升|[mM][lL])"
)


def spoken_number(original):
    """Convert an unambiguous Chinese whole number, or leave it untouched."""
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


def normalize_amounts(text):
    return _SPOKEN_AMOUNT.sub(lambda m: spoken_number(m[0]), text)


METRIC = re.compile(
    r"(?<![\d./~+−负-])(\d{1,5}(?:\.\d{1,3})?)(毫升|ml|克|g)(?![a-z])", re.IGNORECASE
)
UNIT = {"g": "g", "克": "g", "ml": "mL", "毫升": "mL"}


LIMIT = re.compile(
    r"(?:至[少多]|最[少多]|不[足到满]|不?超过|多于|少于|[高低大小]于|[<>≤≥])(?=\d)"
)
DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
RANGE = re.compile(
    r"[\d零一二两三四五六七八九十百千](?:克|g|毫升|ml)?(?:[~—–−/-]|到|至|或|和|与|上下|左右)"
    r"[\d零一二两三四五六七八九十百千]",
    re.IGNORECASE,
)
NON_SERVING = re.compile(
    r"蛋白(?!粉)|脂肪|碳水|膳食纤维|钠|热量|能量|单价|每|配料|成分|其中|价格|营养表"
)
OTHER_UNIT = re.compile(r"\d(?:kg|公斤|千克|斤|两|升|l)(?![a-z])", re.IGNORECASE)


def single_measure(text):
    """Validate units and bounds for one clause. Dates aren't numeric ranges."""
    numeric = DATE.sub(" ", text)
    if RANGE.search(numeric) or OTHER_UNIT.search(numeric) or LIMIT.search(numeric):
        raise ValueError("not one serving")
    # "多吃10克，热量差多少" asks about the effect of a serving.
    # Only an attribution on the measurement itself disqualifies it.
    found = None
    for clause in re.split("[,;。]", numeric):
        for measure in METRIC.finditer(clause):
            if found or NON_SERVING.search(clause):
                raise ValueError("not one serving")
            found = measure
    return found


# Keep the operator next to its operand. Recording too much is the inverse
# of eating more. "减到" sets an endpoint while "减" supplies a difference.
_COUNT = r"(?:记(?:录)?|登记|录入|写|填|报|算|估)"
ENTRY_ERROR = re.compile(
    rf"(?:{_COUNT}([多少])|([多少]){_COUNT})(?:了)?(?:约|大概|大约)?(?=\d)"
)
DELTA_DENIED = re.compile(
    r"(?:别|勿|不要|不想|不用|无需|不必|不许|不准|不需要|禁止|不允许|(?<!能)不能|先不|不)"
    r"(?:再|给我|帮我|继续)*(?:增(?:加)?|加(?:上)?|减[少去掉]?|扣[除掉]?)"
    r"(?:到|至|了)?(?:约|大概|大约)?(?=\d)"
)
FINAL_AMOUNT = re.compile(
    r"(?:[到至为成按]|实际(?:[吃喝]了?)?|只[吃喝]了?|净重|总[重量])(?:是|为)?(?:大约|约)?\d"
)
LESS = re.compile(
    r"剩|少[吃喝]|扣[除掉]|减[少去掉]|去掉|没[吃喝]|再[减少]|分(?:出去|给)|让给|"
    r"(?:扔|倒|丢|洒)(?:掉|了|进)|落地|进(?:了)?垃圾|"
    r"(?:减|扣|少)(?:了)?(?:约|大概|大约)?(?=\d)"
)
MORE = re.compile(
    r"多[吃喝]|额外|另加|加了|添了|再加|增加|又[吃喝]|加上|"
    r"(?:加|添|增|(?<!不)多)(?:了)?(?:约|大概|大约)?(?=\d)"
)


def has_separate_object(text):
    """A quantity on an ingredient is not a new portion for its parent dish."""
    measure = METRIC.search(text)
    if not measure:
        return False
    before, after = text[: measure.start()], text[measure.end() :]
    operation = re.search(r"(?:加(?!餐)|添|放入|减|扣|去掉|拌入|放了)[^,;。]*$", before)
    if not operation:
        return False
    if re.match(
        r"(?!(?:吧|了|算|左右|整|即可|就好|就行|不变|再|并|然后|移到))[\u3400-\u9fff]",
        after,
    ):
        return True
    return not re.fullmatch(
        r"(?:加上?|添|放入|减[少去掉]?|扣[除掉]?|去掉|拌入|放)(?:了|到|至)?"
        r"(?:的?部分)?的?(?:净重|重量)?(?:是|为)?(?:大约|约|大概)?",
        operation[0],
    )


def amount_operation(text):
    """The utterance determines the sign. Model arithmetic cannot supply it."""
    if DELTA_DENIED.search(text) or has_separate_object(text):
        return None
    if re.search(r"(?:减掉|扣掉|剩下)(?:的?部分)?的?(?:净重|重量)(?:是|为)?\d", text):
        return "subtract"
    if FINAL_AMOUNT.search(text):
        return "amount"
    if error := ENTRY_ERROR.search(text):
        # A prospective request ("帮我少记") has the opposite meaning
        # to correcting a past error ("少记了").
        if (
            error[2]
            and "了" not in error[0]
            and re.search("请|帮我|把|麻烦", text[: error.start()])
        ):
            return "add" if error[2] == "多" else "subtract"
        return "subtract" if "多" in error.groups() else "add"
    less, more = LESS.search(text), MORE.search(text)
    if less and more:
        return None
    return "subtract" if less else "add" if more else "amount"


def explicit_amount(text, row=None):
    """Return one verifiable metric amount. Never exchange mass and volume."""
    text = normalize_amounts(text)
    m = single_measure(text)
    if not m:
        return None
    value = float(m[1])
    unit = UNIT[m[2].lower()]
    if row:
        if unit != row["unit"]:
            raise ValueError("unproven conversion")
        operation = amount_operation(text)
        if operation is None:
            raise ValueError("ambiguous difference")
        if operation == "subtract":
            value = (row["amount"] or 0) - value
        elif operation == "add":
            if not row["amount"]:
                raise ValueError("unknown baseline")
            value += row["amount"]
        elif "重量不变" in text:
            raise ValueError("not a serving")
    if not 0 < value <= 50000:
        raise ValueError("invalid portion")
    return round(value, 3), unit
