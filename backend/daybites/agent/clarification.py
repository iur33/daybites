"""Persist the missing field and resolve a choice against verified records."""

import re
from typing import TypedDict

from ..context import MEALS
from ..domain.amounts import METRIC, UNIT, normalize_amounts
from ..domain.journal import recorded
from ..domain.units import UNIT_NAME
from ..tools import records
from .continuity import Continuation, clarify, option_label, reference
from .legacy_followup import keep
from .routing import Missing
from .utterance import (
    REPLACE,
    Quantity,
    compact,
    matched,
    meal_text,
    needs_meal,
    quantity,
    source_meals,
)

POSITION = re.compile(
    r"(?:就|选|是|要|用|改)?(?:第)?"
    r"([1-9]\d?(?!\d)|[一二三四五六七八九]|前面?|后面?|最末|最后)"
    r"的?(?:那|这)?一?(?:项|个|条|份|笔|道|碗|杯|盘)?"
)
LABEL_SUFFIX = re.compile(r"的?(?:[那这]?一?[份碗盘条笔个道杯]的?)?")
RESUME = re.compile(r"(?:按|照)(?:之前|原先|刚才|上次|原来)(?:说的|的要求|的)?")
SCOPE_ONLY = re.compile(
    r"(?:是|选|要|改)?(?:前者|后者|草稿|已记(?:录)?|已?入账|账本|记录)"
    r"(?:里|中)?的?(?:那|这)?一?(?:份|笔|条|个|项)?[?]?"
)


EXTREME = re.compile(
    r"(?:原来|开始|之前)?(?:的)?(?:[份分]量|重量|克数)?(?:最|比较|更|较)([大小轻重多少])"
    r"(?:的)?(?:那|这)?(?:一)?(?:份|项|条|个|碗|盘)?"
)
POLITE_SELECTOR = re.compile(
    r"^(?:请|麻烦|帮我|能否|可以|能不能|可不可以|把|将|我选|就要|就选|挑选|挑|选中|选|取){1,6}"
    r"(?=第|最|原来|之前|开始|前|后|[份分]量|重量|克数|比较|更|较|\d)"
)


def select_extreme(pairs, direction):
    values = [r["amount"] for _, r in pairs]
    if len({r["unit"] for _, r in pairs}) != 1 or not all(values):
        return []
    value = (max if direction in "大重多" else min)(values)
    return [p for p in pairs if p[1]["amount"] == value]


def select_target(pairs, text):
    """Consume only the selector. Any remainder is a separate instruction."""
    text = normalize_amounts(meal_text(text)).rstrip("?")
    text = POLITE_SELECTOR.sub("", text).rstrip("吗吧呢啊呀")
    if extreme := EXTREME.match(text):
        selected = select_extreme(pairs, extreme[1])
        end = extreme.end()
    elif measure := METRIC.match(text):
        end = LABEL_SUFFIX.match(text, measure.end()).end()
        selected = [
            pair
            for pair in pairs
            if pair[1]["unit"] == UNIT[measure[2].lower()]
            and pair[1]["amount"] == float(measure[1])
        ]
    elif (position := POSITION.match(text)) and (
        position.end() == len(text)
        or text[position.end()] == ","
        or position[0][-1] in "项个条份笔道碗杯盘"
    ):
        token, end = position[1], position.end()
        if token.startswith(("后", "最")):
            selected = pairs[-1:]
        else:
            i = (
                int(token)
                if token.isdigit()
                else (
                    1
                    if token.startswith("前")
                    else "一二三四五六七八九".index(token) + 1
                )
            )
            selected = pairs[i - 1 : i]
    else:
        label = text.partition(",")[0]
        named = matched([row for _, row in pairs], label)
        selected = (
            [p for p in pairs if p[1] in named]
            if named
            else [p for p in pairs if MEALS[p[1]["meal"]] in label]
        )
        # A food name in a sentence does not make the whole sentence a choice.
        if len(selected) != 1:
            return selected, text
        row = selected[0][1]
        name, meal = compact(row["name"]), MEALS[row["meal"]]
        choices = (meal + "的" + name, meal + name, name, meal)
        prefix = next((s for s in choices if label.startswith(s)), "")
        if not prefix:
            return selected, text
        end = LABEL_SUFFIX.match(text, len(prefix)).end()
    remainder = text[end:].lstrip(",")
    if selected and re.fullmatch("(?:以外|之外)的(?:那一?份|那项|那个)", remainder):
        return [p for p in pairs if p not in selected], ""
    return selected, "" if RESUME.fullmatch(remainder) else remainder


# A selector followed by a separate, whole-ledger question is not consent to
# apply the pending edit. Leave questions about the selected item in context.
INTERJECTION = re.compile(
    r"^(?:但(?:是)?|不过|另外|顺便|同时|然后|也|我|还|想|请|帮我|先|再|问一下|问问|,)+"
)
TOTAL_SCOPE = re.compile(
    r"全天|一整天|今天|今日|账本|合计|一共|总共|总量|总计|总(?:热量|蛋白|碳水|脂肪|钠|膳食纤维)"
)


def independent_total(pairs, text):
    """Extract an independent aggregate only after a unique, verified choice."""
    choice, sep, question = compact(text).partition(",")
    if not sep or not (lead := INTERJECTION.match(question)):
        return None
    followup = question[lead.end() :]
    if not TOTAL_SCOPE.search(followup) or re.search(
        "这|那|它|单独|只算|刚才|之前|原来|如果|草稿|预览|[改调挪移删]", followup
    ):
        return None
    selected, remainder = select_target(pairs, choice)
    if len(selected) == 1 and not remainder:
        return followup
    return None


def ref_for(row, state):
    return reference(recorded(state, row["day"])[row["row"] - 1])


class Question(TypedDict):
    """The only pending edit shape written by the routing policy."""

    field: Missing
    refs: list[dict]
    instruction: str
    quantity: Quantity | None


def question_from(workspace):
    """Normalize legacy task shapes at the boundary, before interpreting any reply."""
    if current := workspace.get("editQuestion"):
        return current
    if pending := workspace.get("amountChoice"):
        refs = pending["refs"]
        q = (
            {"kind": "amount", "value": pending["grams"]}
            if pending.get("grams")
            else None
        )
    elif targets := workspace.get("halfTargets"):
        refs, q = targets, {"kind": "fraction", "value": 0.5}
    elif workspace.get("chooseTarget"):
        refs, q = workspace["targets"], quantity(workspace.get("quantity") or "")
    else:
        return None
    return Question(
        field="target" if len(refs) > 1 else "amount",
        refs=refs,
        quantity=q,
        instruction="",
    )


def offer_choices(result, field, rows):
    """Publish labels in the same order as the server-owned references."""
    if field == "meal" and len(rows) == 1:
        result["mealFrom"] = rows[0]["meal"]
    elif field == "scope":
        result["editChoices"] = "scope"
    elif field == "target" and 1 < len(rows) <= 12:
        result["editChoices"] = [option_label(row) for row in rows]


def ask_for(field: Missing, pairs, q=None, instruction="", *, route):
    if not pairs or len(pairs) > 12:
        return Continuation(result=keep("请说一下要调整的餐次和食物，账本未变。"))
    refs = [ref for ref, _ in pairs]
    pending = Question(
        field=field, refs=refs, quantity=q, instruction=instruction[:1200]
    )
    if route:
        route.stats["missing"] = field
    if route or (q and q.get("unit") == "mL"):
        waiting = {"editQuestion": pending}
    elif q and q["kind"] == "fraction":
        waiting = {"halfTargets": refs}
    elif q and q["kind"] == "subtract":
        waiting = {"chooseTarget": True, "targets": refs, "quantity": instruction}
    else:
        waiting = {"amountChoice": {"refs": refs, "grams": q["value"] if q else None}}
    follow = Continuation(path="clarify").ask(question_prompt(field, pairs), **waiting)
    if route:
        offer_choices(follow.result, field, [row for _, row in pairs])
    return follow


def question_prompt(field, pairs):
    if field == "scope":
        return "草稿和已入账记录都有这道菜。想调整草稿，还是已入账的那一份？"
    if len(pairs) > 1:
        return clarify(pairs) + "可回复序号、原份量、菜名或餐次。"
    row = pairs[0][1]
    label = MEALS[row["meal"]] + "的" + row["name"]
    if field == "name":
        return f"{label}想改成什么名字？请回复「改名为」加上新名称。只改名称，原份量和营养不变。"
    if field == "meal":
        return f"{label}要移到哪一餐？可回复早餐、午餐、晚餐或加餐，账本未变。"
    if field == "target":
        return f"你指的是{label}吗？请回复菜名或序号 1，账本未变。"
    if field == "total":
        return f"{label}的配料已经算在原来的总重里吗？也可以直接说这道菜的总重。"
    unit = UNIT_NAME.get(row["unit"])
    if not unit or not row["amount"]:
        return f"{label}按{row['unit']}记录，请说明要怎么调整。"
    return (
        f"{label}当前是 {row['amount']:g} {unit}。想改成多少{unit}，还是要改别的内容？"
    )


def missing_field(route, result):
    """The model may name a slot, but only real alternatives justify a choice."""
    slot = result.pop("missing", None)
    reply = result.get("reply", "")
    if not slot and not re.search(r"[？?]|多少(?:克|毫升)|哪[项份一道]", reply):
        return None
    if len(route.candidates) > 1:
        return "target"
    if route.candidates and needs_meal(route.instruction or route.text):
        return "meal"
    if route.answering == "total" or REPLACE.search(route.instruction or route.text):
        return "total"
    if slot in ("target", "amount", "total"):
        return slot
    if route.correction and re.search(
        "多少(?:克|毫升)|实际[吃喝]|份量|重量|容量", reply
    ):
        return "amount"
    return None


def remember_question(route, result, state, ctx, execution):
    if route.readonly or route.draft or result.get("action") != "keep":
        return
    if route.rejected and not route.has_edit_evidence:
        return
    missing = missing_field(route, result)
    if not route.candidates:
        if route.rejected != "unresolved_target" and missing != "target":
            return
        # A model-supplied row is a suggestion, never an automatic match for
        # a nickname. Ask from the user's actual meal and retain the amount.
        labels = source_meals(route.text)
        options = [
            r for r in records(ctx, route.days[0]) if not labels or r["meal"] in labels
        ]
        pairs = [(ref_for(row, state), row) for row in options]
        follow = ask_for("target", pairs, quantity(route.text), route.text, route=route)
        execution.waiting.update(follow.waiting)
        result.update(follow.result)
        return
    if missing:
        route.stats["missing"] = missing
        offer_choices(result, missing, route.candidates)
        execution.waiting["editQuestion"] = Question(
            field=missing,
            refs=[ref_for(row, state) for row in route.candidates[:12]],
            quantity=quantity(route.text) if missing == "target" else None,
            instruction=(route.instruction or route.text)[:1200],
        )
