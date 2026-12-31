"""A label-only correction keeps the selected record's measure and source."""

import re
from datetime import date

from ..context import MEALS
from ..domain.journal import food, recorded
from ..domain.mentions import normalized
from ..tools import Batch, Patch, Session
from .clarification import ask_for
from .continuity import Continuation
from .utterance import compact, meal_text

REQUEST = re.compile(r"(?:换|改|修改|更正|更换)(?:一?个|一下)?(?:名[称字]?|菜名)吧?$")
REPLY = re.compile(
    r"(?:请|帮我|就|只)*(?:改名[为成]|更名为|改叫|名字改[成为])([^,，;；。?？!！\n]{1,100})$"
)
COMPOUND = re.compile(
    r"并且|然后|再(?:改|加|减)|移到|改成|删除|取消|别改|不改|\d(?:克|g|毫升|ml)",
    re.IGNORECASE,
)


def needs_name(text):
    clause = text.rsplit(",", 1)[-1]
    return REQUEST.search(clause) and not re.search("不|没|别|暂缓|拒绝", clause)


def explicit_rename(text, row, pending=False):
    """Only a standalone name or an exact source can designate the record."""
    raw = text.strip().rstrip("。!")
    if not (match := REPLY.search(raw)):
        return None
    source = meal_text(compact(raw[: match.start()]))
    if not source and pending:
        return match[1].strip()
    name = re.escape(meal_text(compact(row["name"])))
    if re.fullmatch(
        rf"(?:请|帮我|把|将|给)*(?:{MEALS[row['meal']]}的?)?{name}", source
    ):
        return match[1].strip()
    return None


def rename_preview(ctx, state, route, pairs, label):
    """Replace only the label after resolving and verifying the original row."""
    row = pairs[0][1]
    if (
        not label
        or COMPOUND.search(compact(label))
        or normalized(label) == normalized(row["name"])
    ):
        return ask_for("name", pairs, route=route)
    day = date.fromisoformat(row["day"])
    original = recorded(state, row["day"])[row["row"] - 1]
    replacement = food({**original, "name": label})
    batch = Batch(changes=[Patch(day=day, row=row["row"])])
    preview = Session(ctx, day, True).plan(batch, direct=True, replacement=replacement)
    route.bind(row)
    route.instruction, route.answering = "改名为" + label, "name"
    if not route.validate(preview):
        return ask_for("name", pairs, route=route)
    preview["nameOnly"] = True
    return Continuation(
        target=row,
        path="direct",
        result={
            "action": "revise",
            "foods": [],
            "reply": "请核对新名称。",
            "preview": preview,
        },
    )
