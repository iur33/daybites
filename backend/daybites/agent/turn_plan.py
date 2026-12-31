"""One interpretation of turn boundaries, shared by task linking and routing.

The complete input still goes to the model. These projections only isolate
independent questions and explicit constraints. A tool still has to prove
each proposed field against the actual source row.
"""

import re
from dataclasses import dataclass

from ..context import MEALS
from ..domain.amounts import DELTA_DENIED, normalize_amounts
from ..domain.mentions import GUARD, KEEP, mentions, normalized
from ..domain.nutrition import mentions_nutrient
from .utterance import (
    CANCEL,
    CORRECTION,
    EXPLICIT_RECORD,
    HYPOTHESIS,
    VETO,
    compact,
    information_question,
    meal_text,
    separate_meal,
)

COURTESY = re.compile(r"^(?:如果|要是)(?:可以的话|方便(?:的话)?|不麻烦(?:的话)?),?")
FUTURE = re.compile("明天|明早|明晚|后天|下周|下星期|下个月")
REPORTED = re.compile(
    "没(?:有)?(?:说|要求|让|叫)|并非要|不曾要求|原话|(?:朋友|同学|同事|同桌|别人|[他她])提到|"
    "上次.{0,10}(?:说过|提到|聊过)|(?:别人|朋友|同学|同桌|同事|[他她])(?:曾经|刚才)?(?:说|提到|让我)|"
    '[“「『"].*(?:改|删|移|记|调).*[”」』"]'
)
KEEP_AMOUNT = re.compile(
    r"(?:克数|重量|容量|毫升数|[份分]量|数量|用量)(?:先)?(?:保持|维持)?(?:不变|照旧|原样|别动|不要改)"
)
# A leading, complete measurement aside is not a ledger instruction.
# Only remove it from the action when no other date could be implied.
MEASUREMENT = re.compile(
    r"(?:我|刚|已经|又|重新|再次|才|现在|今[天日]|昨[天日]|前天){0,7}"
    r"(?:称(?:重)?|量|秤|核实|核对|确认)(?:过|了|过了|了?一下)"
)
ACTION_DATE = re.compile(r"今[天日早晚夜]|昨[天日早晚夜]|前天|\d{4}-\d\d-\d\d")
REJECT_AMOUNT = re.compile(
    r"(?:别按|不要按|不按|不是要改成|不是)\d+(?:\.\d+)?(?:克|g|毫升|ml)了?"
)
ACT = re.compile(
    r"改|调|移|归|挪|(?:再|另|另外|补|只)记|记[上个下入一两]|换|删|加|添|补|(?:按|实际|是|称).*(?:克|毫升|ml|g)|\d+(?:千卡|大卡|kcal|克|毫升|ml|g)",
    re.IGNORECASE,
)
SEQUENCE = r"(?:并且?|再|然后|接着|顺便|同时|最后|之后|改完后?)"
QUERY = r"(?:请|帮我)?(?:告诉我|看(?:一下|看)|算(?:一下|算)?|查(?:一下|查)?|统计(?:一下)?|汇总(?:一下)?)"
REQUEST_TOTAL = re.compile(rf"^{SEQUENCE}*{QUERY}")
CLAUSES = re.compile(rf"[,;。]|(?<=[克g升l])(?={SEQUENCE}{QUERY})", re.IGNORECASE)


def has_action(text):
    return ACT.search(normalize_amounts(text))


OTHER = {"其他", "其它", "其余", "其他的", "其余的", "别的", "剩余的"}
GLOBAL = {
    "",
    "这次",
    "这笔",
    "这份",
    "它",
    "原记录",
    "原账",
    "原来的",
    "账本",
    "记录",
    "账",
    "全部",
    "任何",
    "草稿",
}


@dataclass(frozen=True)
class TurnPlan:
    text: str
    restriction: str | None = None
    guards: tuple[str, ...] = ()
    keep_amount: bool = False
    followup: str = ""
    stop: bool = False
    measurement_aside: bool = False
    original: str = ""

    @property
    def new_meal(self):
        return not self.restriction and separate_meal(self.text)

    @property
    def record(self):
        return bool(EXPLICIT_RECORD.search(self.text))

    def protects(self, row):
        return any(
            MEALS[row["meal"]] in meal_text(guard)
            or mentions(normalized(guard), [row["name"]])
            for guard in self.guards
        )


def guard_target(part):
    for marker in (GUARD, KEEP):
        if hit := marker.search(part):
            target = (part[: hit.start()] + part[hit.end() :]).removeprefix("把")
            if target not in GLOBAL and not has_action(target):
                return target
    return None


def interpret(raw):
    text = COURTESY.sub("", compact(raw))
    parts = [p for p in CLAUSES.split(text) if p]
    if CANCEL.fullmatch(text) or (parts and CANCEL.fullmatch(parts[-1])):
        return TurnPlan(text, "declined", stop=True)
    if HYPOTHESIS.search(text):
        return TurnPlan(text, "hypothetical")
    if FUTURE.search(text) or REPORTED.search(text):
        return TurnPlan(text, "question")
    measurement_aside = False
    if len(parts) > 1 and MEASUREMENT.fullmatch(parts[0]):
        dated = ACTION_DATE.search(parts[0])
        if not dated or ACTION_DATE.search(",".join(parts[1:])):
            measurement_aside = bool(dated)
            parts = parts[1:]
            text = ",".join(parts)
    active, guards = [], []
    keep_amount = False
    followup = ""
    for part in parts:
        if KEEP_AMOUNT.fullmatch(part):
            keep_amount = True
        elif target := guard_target(part):
            if target not in OTHER:
                guards.append(target)
        elif REJECT_AMOUNT.fullmatch(normalize_amounts(part)) and any(
            has_action(p) and p != part for p in parts
        ):
            continue
        elif (
            active
            and has_action(",".join(active))
            and REQUEST_TOTAL.match(part)
            and (information_question(part) or mentions_nutrient(part))
        ):
            if followup:
                return TurnPlan(text, "question")
            followup = REQUEST_TOTAL.sub("", part)
        else:
            active.append(part)
    action = ",".join(active)
    scoped = bool(guards or keep_amount or len(active) < len(parts))
    # If the only named subject is protected and the remaining clause
    # only asks for an estimate, keep that subject for read-only arithmetic.
    if guards and re.fullmatch(
        r"(?:只|先|暂时|请|帮我)*按\d+(?:\.\d+)?(?:克|g|毫升|ml)(?:试?算|估算)(?:一?下|算|看|吧|呢|\?)*",
        normalize_amounts(action),
        re.IGNORECASE,
    ):
        return TurnPlan(text, "hypothetical")
    if scoped and not (has_action(action) or CORRECTION.search(action)):
        # Keep an actual question separate from the current proposal.
        return TurnPlan(text, "question" if information_question(text) else "declined")
    if DELTA_DENIED.search(normalize_amounts(action)):
        return TurnPlan(text, "declined")
    if VETO.search(meal_text(action)) or re.search(
        "别记了|不记了|不记录|不要记录|仅供|不要把|不要将|别把|不要做|先不用", action
    ):
        return TurnPlan(text, "declined")
    if information_question(action):
        return TurnPlan(text, "question")
    return TurnPlan(
        action if scoped else text,
        guards=tuple(guards),
        keep_amount=keep_amount,
        followup=followup,
        measurement_aside=measurement_aside,
        original=compact(raw),
    )


def plan_for(fields, *, query=False):
    primary = fields.get("ask") or fields.get("text", "")
    if query or fields.get("consult") == "1":
        return TurnPlan(compact(primary), "readonly")
    plan = interpret(primary)
    # A client-supplied hint or rewritten instruction cannot override a veto
    # present in the other field.
    if fields.get("text") and primary != fields["text"]:
        other = interpret(fields["text"])
        if not plan.restriction and other.restriction:
            return TurnPlan(plan.text, other.restriction)
    return plan


def restriction(fields, *, query=False):
    return plan_for(fields, query=query).restriction
