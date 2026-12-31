"""Continue a specific question from a verified workspace, never assistant prose."""

import re
from dataclasses import dataclass
from datetime import date

from ..context import MEALS, consult
from ..domain.amounts import METRIC, normalize_amounts
from ..domain.draft import with_amount
from ..domain.draft_reference import group_reference
from ..domain.units import AMOUNT_FIELD, UNIT_NAME
from ..schema import Request, Snapshot
from ..tools import Session, records
from .clarification import (
    SCOPE_ONLY,
    Question,
    ask_for,
    question_from,
    ref_for,
    select_target,
)
from .continuity import (
    AMOUNT_ONLY,
    NO_ACTION,
    PREVIEW,
    QUANTITY,
    Continuation,
    proposed_amount,
    stable_rows,
)
from .legacy_followup import keep
from .rename import explicit_rename, needs_name, rename_preview
from .routing import Route
from .trial import trial
from .utterance import (
    MEMORIZE,
    PRICE,
    REMOVE,
    REPLACE,
    compact,
    compute,
    matched,
    meal_reply,
    meal_text,
    needs_meal,
    quantity,
    recorded_scope,
    total_weight,
)


def amount_clause(text, *, allow_bare=True):
    """A shortcut must consume the whole instruction, including any suffix."""
    text = normalize_amounts(text)
    text = re.sub(
        r"^(?:的)?(?:净重|重量|克数|容量|毫升数|[份分]量)(?:为|是)?", "", text
    )
    if QUANTITY.fullmatch(text) or (allow_bare and AMOUNT_ONLY.fullmatch(text)):
        return quantity(text)
    return None


def resize_draft(draft, instruction):
    """Only a unique draft row and a complete amount can bypass interpretation."""
    if not draft:
        return None
    foods = draft["foods"]
    targets = [
        (i, name)
        for i, f in enumerate(foods)
        if (name := compact(f["name"])) and name in instruction
    ]
    if not targets and (ref := group_reference(instruction, foods)):
        row, label = ref
        targets.append((row - 1, label))
    if len(targets) != 1:
        return None
    index, name = targets[0]
    food = foods[index]
    prefix, _, rest = instruction.partition(name)
    if not re.fullmatch(r"(?:请)?(?:帮我)?把?(?:草稿[里中]?的?)?", prefix):
        return None
    n = compute(amount_clause(rest), food)
    if not n:
        return None
    try:
        foods = list(foods)
        foods[index] = with_amount(food, n)
    except ValueError:
        return None
    return {
        "action": "update",
        "foods": foods,
        "reply": f"草稿中的{food['name']}已调整为 {n:g} {UNIT_NAME[food['unit']]}，账本未动。",
    }


def move_preview(ctx, pairs, meal, instruction, route):
    """Re-use the verified record. A meal-only answer never replays old grams."""
    row = pairs[0][1]
    if row["meal"] == meal:
        return ask_for("meal", pairs, route=route)
    route.bind(row)
    route.instruction, route.answering = instruction, "meal"
    preview = Session(ctx, date.fromisoformat(row["day"]), True).direct(
        [row["row"]], {"op": "move", "meal": meal}, []
    )
    if not route.validate(preview):
        return ask_for("meal", pairs, route=route)
    return Continuation(
        target=row,
        path="direct",
        result={
            "action": "revise",
            "foods": [],
            "reply": "仅调整餐次，请核对。",
            "preview": preview,
        },
    )


def resize_preview(ctx, pairs, q, route):
    """Every shortcut, including a half or a leftover, uses this one calculation."""
    row = pairs[0][1]
    n = compute(q, route.quantity_base(row) if route else row)
    if n is None or n == row["amount"]:
        return ask_for("amount", pairs, route=route)
    session = Session(ctx, date.fromisoformat(row["day"]), True)
    preview = session.direct(
        [row["row"]], {"op": AMOUNT_FIELD[row["unit"]], "amount": n}, []
    )
    if route:
        route.bind(row)
        if not route.validate(preview):
            return ask_for("amount", pairs, route=route)
    return Continuation(
        target=row,
        path="quantity",
        result={
            "action": "revise",
            "foods": [],
            "reply": "请核对份量。",
            "preview": preview,
        },
    )


def aside_context(route, workspace, state, ctx):
    question = question_from(workspace)
    refs = question["refs"] if question else workspace.get("targets")
    if not refs:
        return
    rows = [row for _, row in stable_rows(refs, state, ctx)]
    route.aside["仅供试算的已选记录"] = rows
    if question:
        route.aside["待回答的问题"] = question["instruction"]
    if len(rows) == 1:
        route.consider_receipt(rows[0], proposed_amount(workspace))


GENERIC_EDIT = re.compile(
    r"(?:请)?(?:帮我|给我)?(?:把)?(?:今天)?(早餐|午餐|晚餐|加餐)?(?:的)?"
    r"(?:这个|那个|它|这份|那份)?(?:改一下|调整一下|修改一下|(?:改成|改到|改为)\d{1,5}(?:\.\d{1,3})?(?:克|g|毫升|ml))",
    re.IGNORECASE,
)


def simple_portion(text, q):
    if (
        text.endswith("?")
        or REMOVE.search(text)
        or REPLACE.search(text)
        or re.search("整单|账单|分摊|总量|里面|另加|移到|[+、]", text)
    ):
        return False
    return q["kind"] in ("fraction", "subtract") or re.search("只[吃喝]了?", text)


def price_request(text, saved):
    if not MEMORIZE.search(text):
        return False
    # Incidental prices do not consume an accompanying food report.
    if any(
        not PRICE.search(part)
        and re.search(
            r"[吃喝]了|(?:早|午|晚)[饭餐]|加餐|夜宵|\d+(?:克|毫升|g|ml)", part
        )
        for part in re.split("[,;。]", text)
    ):
        return False
    previous = saved[-1].ask if saved else ""
    return PRICE.search(text) or (
        PRICE.search(previous) and re.search("这|那|它|单价|价格", text)
    )


@dataclass(kw_only=True, repr=False)
class Dialogue:
    """Server-owned inputs for one turn. A miss delegates to the model."""

    req: Request
    ctx: Snapshot
    state: dict
    workspace: dict
    prior: list[dict]
    route: Route | None
    has_image: bool

    @property
    def text(self):
        if self.route:
            return self.route.text
        return re.sub(r"[\s，,！!。]", "", self.req.text)

    def resolve(self, *, readonly, aside) -> Continuation:
        if self.route:
            if boundary := self.boundary(aside):
                return boundary
        elif (
            readonly
            or self.req.newMeal
            or self.req.draft
            or NO_ACTION.search(self.text)
            or consult(self.req.text)
        ):
            return Continuation()
        question = None if self.has_image else question_from(self.workspace)
        if question and (answer := self.answer_question(question)):
            return answer
        if not self.req.draft and (reply := self.receipt_reply()):
            return reply
        if self.has_image:
            return Continuation()
        return self.immediate_edit() or Continuation()

    def boundary(self, aside):
        route, text = self.route, self.text
        if route.plan.stop and self.workspace and not aside:
            return Continuation(
                path="cancel",
                end_context=True,
                result=keep("已取消这次调整，账本未变。"),
            )
        if price_request(text, self.ctx.saved):
            return Continuation(
                path="price",
                result=keep(
                    "暂不支持长期保存商品单价。这次没有新增餐食，也没有修改账本。"
                ),
            )
        if aside:
            aside_context(route, aside.workspace, self.state, self.ctx)
        if route.readonly:
            original = aside.workspace if aside else self.workspace
            return Continuation(
                path="trial",
                result=None if self.has_image else trial(route, original.get("draft")),
            )
        if (
            route.date_conflict
            or len(route.days) > 2
            or (len(route.days) > 1 and not route.candidates)
        ):
            return Continuation(
                path="clarify",
                result=keep(
                    "新增餐食请按日期分开发送。移动记录请说明原日期、食物和目标日期，账本未变。"
                ),
            )
        return Continuation() if route.new_meal else None

    def answer_question(self, question: Question):
        """Use a stable selection, never a newly added ledger row."""
        route, text = self.route, self.text
        field, instruction = question["field"], question["instruction"]
        q = amount_clause(text) if field == "amount" else quantity(text)
        if field == "scope":
            if SCOPE_ONLY.fullmatch(text):
                q = question["quantity"]
            elif re.search("不|没|别|取消|作废", text):
                q = None
            elif recorded_scope(text):
                instruction = text
        if field == "scope" and ("草稿" in text or "前者" in text):
            route.draft = True
            route.instruction = instruction if SCOPE_ONLY.fullmatch(text) else text
            return self.edit_draft(route.instruction)
        pairs = list(stable_rows(question["refs"], self.state, self.ctx))
        if (
            route
            and route.candidates
            and not any(row in route.candidates for _, row in pairs)
        ):
            return None
        if route and field == "name" and len(pairs) == 1:
            label = explicit_rename(self.req.text, pairs[0][1], pending=True)
            if label or not (route.correction or q):
                return rename_preview(self.ctx, self.state, route, pairs, label)
            route.bind(pairs[0][1])
            route.instruction = text
            return Continuation(target=pairs[0][1])
        if route and field == "meal" and len(pairs) == 1:
            if meal := meal_reply(text):
                return move_preview(self.ctx, pairs, meal, text, route)
            if not (route.correction or q):
                return ask_for("meal", pairs, instruction=instruction, route=route)
            # An explicit new operation supersedes the unanswered destination.
            route.bind(pairs[0][1])
            route.instruction = text
            return Continuation(target=pairs[0][1])
        if field == "scope":
            if not recorded_scope(text):
                return ask_for("scope", pairs, q, instruction, route=route)
            route.draft = False
        if len(pairs) > 1 or (
            field == "target" and not re.fullmatch("是|是的|对|对的|就是它", text)
        ):
            selected, change = select_target(pairs, text)
            q = question["quantity"]
            if change:
                # Selecting a row is not consent to replay an earlier operation
                # when the same turn also changed, negated or qualified it.
                instruction, q = change, amount_clause(change)
            if len(selected) != 1:
                return ask_for(
                    "target",
                    selected or pairs,
                    q,
                    instruction,
                    route=route,
                )
            if (
                route
                and not q
                and (
                    label := explicit_rename(instruction, selected[0][1], pending=True)
                )
            ):
                return rename_preview(self.ctx, self.state, route, selected, label)
            if route and not q and needs_name(instruction):
                return ask_for("name", selected, instruction=instruction, route=route)
            if change and not q:
                if not route or re.search("不|没|别|取消|作废", change):
                    return ask_for("amount", selected, route=route)
                route.bind(selected[0][1])
                route.instruction, route.answering = change, "target"
                if route.plan.keep_amount and (meal := meal_reply(change)):
                    return move_preview(self.ctx, selected, meal, change, route)
                if needs_meal(change):
                    return ask_for("meal", selected, instruction=change, route=route)
                return Continuation(target=selected[0][1])
            pairs, field = selected, "target"
        return self.apply_answer(pairs, field, instruction, q)

    def apply_answer(self, pairs, field, instruction, q):
        route, text, ctx = self.route, self.text, self.ctx
        row = pairs[0][1]
        if route:
            route.bind(row)
            route.instruction, route.answering = instruction, field
            # A response may supply a different correction, or an amount in words.
            # Keep the verified row and let the model interpret the new operation.
            if field == "amount" and (
                not q or REPLACE.search(text) or REMOVE.search(text)
            ):
                route.instruction = text
                return Continuation(target=row)
            if field == "target" and needs_meal(instruction):
                return ask_for("meal", pairs, instruction=instruction, route=route)
            if field == "total":
                route.expected_total = total_weight(text, row)
                return Continuation(target=row)
            if REMOVE.search(instruction) or REPLACE.search(instruction):
                return Continuation(target=row)
        if q:
            return resize_preview(ctx, pairs, q, route)
        if (
            field == "amount"
            or not instruction
            or "改一下" in instruction
            or "调整一下" in instruction
        ):
            return ask_for("amount", pairs, instruction=instruction, route=route)
        return Continuation(target=row)

    def receipt_reply(self):
        route, text = self.route, self.text
        workspace = self.workspace
        if workspace.get("photoDraft"):
            return None
        refs = workspace.get("targets") or ([] if workspace.get("edit") else self.prior)
        if not refs:
            return None
        proposed = proposed_amount(workspace)
        q = amount_clause(text, allow_bare=bool(proposed))
        redisplay = PREVIEW.fullmatch(text)
        contextual = route and (
            proposed or re.search("刚才|上一[笔份条]|那份|这份|那一笔", text)
        )
        if not (self.has_image or q or redisplay or contextual):
            return None
        pairs = [
            (ref, r)
            for ref, r in stable_rows(refs, self.state, self.ctx)
            if (r["day"] == self.req.day.isoformat() or workspace.get("targets"))
            and r["unit"] in AMOUNT_FIELD
            and (not self.has_image or r["unit"] == "g")
            and r["amount"]
        ]
        if len(pairs) != 1:
            if pairs and (q or re.search("餐后|剩下|吃剩", text)):
                return ask_for("target", pairs, q, text, route=route)
            return None
        row = pairs[0][1]
        if contextual and not self.has_image:
            route.consider_receipt(row, proposed)
            if not q and not redisplay:
                return None
        if redisplay and proposed:
            q = {"kind": "amount", "value": proposed, "unit": row["unit"]}
        if q and not self.has_image:
            return resize_preview(self.ctx, pairs, q, route)
        # A new image can show a new dish. Bind only after verifying leftovers.
        if route and (
            not self.has_image or route.linked or re.search("餐后|剩下|吃剩", text)
        ):
            route.bind(row)
        return Continuation(target=row)

    def edit_draft(self, text):
        return Continuation(
            path="draft", result=resize_draft(self.workspace.get("draft"), text)
        )

    def targets(self, generic, q):
        rows = records(self.ctx, self.req.day)
        named = self.route.candidates if self.route else matched(rows, self.text)
        if not generic or named:
            return named
        meal = generic[1]
        if self.prior and not meal:
            return (
                []
                if q
                else [row for _, row in stable_rows(self.prior, self.state, self.ctx)]
            )
        return [r for r in rows if not meal or MEALS[r["meal"]] == meal]

    def immediate_edit(self):
        route, req, text = self.route, self.req, self.text
        if req.day != req.windowDay or (route and route.days != [req.windowDay]):
            return None
        generic = GENERIC_EDIT.fullmatch(normalize_amounts(meal_text(text)))
        q = quantity(text)
        pairs = [(ref_for(row, self.state), row) for row in self.targets(generic, q)]
        if route and route.draft:
            if not route.correction and not METRIC.search(normalize_amounts(text)):
                return None
            if "草稿" not in text and any(
                d.name == r["name"] for d in req.draft for _, r in pairs
            ):
                return ask_for("scope", pairs, q, text, route=route)
            return self.edit_draft(text)
        if not pairs:
            return None
        return self.select_portion(pairs, generic, q)

    def select_portion(self, pairs, generic, q):
        text, route = self.text, self.route
        unspecified = text.endswith(("改一下", "调整一下", "修改一下"))
        half = text.endswith(
            (
                "只吃了一半",
                "只喝了一半",
                "只吃了一半其他吃完了",
                "只吃了一半其他都吃完了",
            )
        )
        if (
            route
            and len(pairs) == 1
            and not q
            and (label := explicit_rename(self.req.text, pairs[0][1]))
        ):
            return rename_preview(self.ctx, self.state, route, pairs, label)
        if route and not q and not route.plan.followup and needs_name(text):
            return ask_for(
                "name" if len(pairs) == 1 else "target",
                pairs,
                instruction=text,
                route=route,
            )
        if route and not route.plan.followup and needs_meal(text):
            field = "meal" if len(pairs) == 1 else "target"
            return ask_for(field, pairs, instruction=text, route=route)
        if not (generic or unspecified or half or (route and route.correction)):
            return None
        if len(pairs) > 1:
            if (
                route
                and (
                    route.instructions
                    or len(METRIC.findall(normalize_amounts(text))) > 1
                )
            ) or re.search("都|全部|一起|所有|每一", text):
                return None
            return ask_for("target", pairs, q, text, route=route)
        if unspecified:
            return ask_for("amount", pairs, instruction=text, route=route)
        if q and (generic or half or (route and simple_portion(text, q))):
            return resize_preview(self.ctx, pairs, q, route)
        return None
