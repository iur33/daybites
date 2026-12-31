"""A turn's capabilities. Model intent is evidence, never permission."""

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator

from ..context import MEALS
from ..domain.amounts import METRIC, normalize_amounts
from ..domain.mentions import normalized, referenced_days
from ..tools import records
from .action_evidence import Action, covers, row_instructions
from .turn_plan import TurnPlan, plan_for
from .utterance import (
    CORRECTION,
    EXPLICIT_RECORD,
    REMOVE,
    REPLACE,
    compact,
    compute,
    disowned,
    ingredient_change,
    item_quantity,
    matched,
    meal_text,
    named_transfer,
    quantity,
    replacement_supported,
    requested_meal,
    source_meals,
    total_weight,
)

Missing = Literal["target", "amount", "total", "scope", "meal", "name"]
RowRef = Annotated[str, Field(pattern=r"^r[1-9][0-9]{0,4}$")]


class Intent(BaseModel):
    """Optional model output. Existing models can still return the action alone."""

    kind: Literal["revise_record", "new_meal", "draft", "answer", "remember", "clarify"]
    target: list[RowRef] | None = Field(None, min_length=1, max_length=20)
    quote: str | None = Field(None, max_length=200)
    missing: Missing | None = None
    delta: Literal["add", "subtract"] | None = None
    basis: Literal["record", "preview"] | None = None
    actions: list[Action] | None = Field(None, max_length=61)

    @field_validator("target", mode="before")
    @classmethod
    def references(cls, value):
        if isinstance(value, str):
            return [r.strip() for r in value.split(",")]
        return value

    @property
    def rows(self):
        return [int(ref[1:]) for ref in self.target or []]

    @field_validator("missing", mode="before")
    @classmethod
    def single_field(cls, value):
        # Some providers wrap a single question in an array. Never guess among several.
        return value[0] if isinstance(value, list) and len(value) == 1 else value


@dataclass(kw_only=True)
class Route:
    """Only server state supplies rows, scope and the selected target."""

    text: str
    days: list[date]
    candidates: list[dict]
    stats: dict
    restriction: str | None
    new_meal: bool
    draft: bool
    linked: bool
    consult_hint: bool
    transfer: tuple[dict, dict] | None = None
    date_conflict: bool = False
    plan: TurnPlan
    bound: dict | None = None
    instruction: str = ""
    answering: Missing | None = None
    expected_total: float | None = None
    previous_amount: float | None = None
    photo_amount: float | None = None
    aside: dict = field(default_factory=dict)
    rejected: str | None = None

    @classmethod
    def start(cls, req, state, fields, execution):
        plan = plan_for(fields, query=execution.task.kind == "query")
        text = plan.text
        days = referenced_days(text, req.windowDay) or [req.day]
        rows = records(state, days[0])
        candidates = matched(rows, text)
        stats = execution.context_stats
        stats.update(
            candidates=min(2, len(candidates)),
            guarded=int(bool(plan.guards or plan.keep_amount)),
            summaryRequested=int(bool(plan.followup)),
        )
        return cls(
            text=text,
            days=days,
            candidates=candidates,
            transfer=None if candidates else named_transfer(rows, text),
            stats=stats,
            restriction=plan.restriction,
            new_meal=req.newMeal or plan.new_meal,
            draft=bool(req.draft and not plan.record),
            linked=bool(execution.task.workspace),
            consult_hint=fields.get("consultHint") == "1",
            date_conflict=fields.get("multipleDays") == "1"
            and len(days) != 2
            and not plan.measurement_aside,
            plan=plan,
        )

    @property
    def readonly(self):
        return self.restriction is not None

    @property
    def correction(self):
        return not self.new_meal and bool(
            self.instruction or CORRECTION.search(self.text)
        )

    @property
    def has_edit_evidence(self):
        """A rejected model guess is not itself a reason to start a task."""
        return bool(
            self.bound
            or self.correction
            or self.plan.record
            or quantity(self.text)
            or requested_meal(self.text)
            or REMOVE.search(self.text)
        )

    @property
    def can_propose(self):
        # The absence of an edit verb must not remove tools.
        return not (self.readonly or self.new_meal or self.draft or self.date_conflict)

    @property
    def suppress_new(self):
        if self.readonly or self.bound or self.date_conflict or len(self.days) > 1:
            return True
        if not self.correction or self.draft:
            return False
        return bool(
            self.candidates
            or self.linked
            or EXPLICIT_RECORD.search(self.text)
            or re.search("更正|修改|删|移到|记错|记多|记少", self.text)
        )

    @property
    def may_plan(self):
        if (
            self.readonly
            or self.date_conflict
            or len(self.days) > 1
            or self.linked
            or self.draft
            or self.correction
            or self.candidates
        ):
            return False
        return bool(
            re.search("[、,+和]|还有|以及|另外|再加|盒|勺|瓶|杯|包|袋|罐", self.text)
            or len(METRIC.findall(self.text)) > 1
        )

    def consider_receipt(self, row, proposed):
        """Carry forward a referent only when the user did not identify another meal."""
        labels = source_meals(self.text)
        if (labels and row["meal"] not in labels) or (
            self.candidates and row not in self.candidates
        ):
            return
        if self.days == [date.fromisoformat(row["day"])]:
            self.previous_amount = proposed
            self.candidates = [row]
            self.stats["boundTarget"] = 1

    def bind(self, row):
        self.bound = row
        self.candidates = [row]
        self.stats["boundTarget"] = 1

    def constrain(self, ctx, req, *, can_batch):
        allow = self.can_propose and (not req.photos or len(self.candidates) == 1)
        direct = (
            allow
            and len(self.candidates) <= 1
            and self.days == [req.windowDay]
            and req.day == req.windowDay
            and bool(ctx["当日汇总"]["已入账明细"])
        )
        ctx["模式"] = "只读咨询" if self.readonly else "按本次意图判断"
        ctx["允许改账"] = direct
        ctx["允许查询后批量预览"] = allow and can_batch
        facts = {
            "只读": self.readonly,
            "另起一餐": self.new_meal,
            "延续上轮": self.linked,
            "咨询线索": self.consult_hint,
            **self.aside,
        }
        if allow and can_batch and (len(self.candidates) > 1 or len(self.days) > 1):
            facts["更正路径"] = "查询后批量预览"
        if self.bound:
            facts["已选记录"] = self.bound
        if self.previous_amount is not None:
            facts["上次预览份量（未提交）"] = {
                "amount": self.previous_amount,
                "unit": self.candidates[0]["unit"],
            }
        if self.instruction:
            facts["原更正要求"] = self.instruction
        if self.expected_total is not None:
            facts["核实总重克"] = self.expected_total
        elif self.answering == "total":
            facts["待补充"] = "整道菜总重"
        if self.draft:
            facts["待调整"] = "仅草稿"
            for index, row in enumerate(ctx["草稿"], 1):
                row["draftRow"] = index
        if self.plan.followup:
            facts["另需汇总"] = (
                "先完整预览修改，服务端根据预览计算，不能声称已更改账本。"
            )
        if self.plan.guards:
            facts["保持原样"] = list(self.plan.guards)
        if self.plan.keep_amount:
            facts["保留份量"] = True
        ctx["任务约束"] = facts
        for row in ctx["当日汇总"]["已入账明细"]:
            row["引用"] = "r" + str(row["行号"])
        self.stats.update(directAllowed=int(direct), proposeAllowed=int(allow))
        return allow

    def reject(self, reason):
        self.rejected = self.stats["denial"] = reason
        return False

    def validate(self, preview, *, intent: Intent | None = None, queried=False):
        """Direct actions, tools and deterministic shortcuts share one validator."""
        changes = preview["changes"]
        if not self.can_propose:
            return self.reject("not_permitted")
        if (
            intent
            and intent.quote
            and compact(intent.quote) not in (self.plan.original or self.text)
        ):
            return self.reject("invalid_evidence")
        if len(changes) > 1 and not queried:
            return self.reject("needs_read")
        if intent and intent.target:
            actual = [change["before"]["row"] for change in changes]
            if sorted(intent.rows) != sorted(actual):
                return self.reject("wrong_target")
        if not self.unambiguous(changes):
            return self.reject("ambiguous_target")
        instructions = self.instructions if len(changes) > 1 else {}
        if intent and intent.actions:
            self.stats["annotatedActions"] = len(intent.actions)
            if not covers(
                intent.actions, preview, self.plan, self.candidates, instructions
            ):
                return self.reject("invalid_evidence")
        for change in changes:
            old, new = change["before"], change["after"]
            problem = self.target_error(old, new, intent) or self.operation_error(
                old,
                new,
                replacement=bool(preview.get("replacement")),
                batch=len(changes) > 1,
                local=instructions.get(normalized(old["name"])),
                intent=intent,
            )
            if problem:
                return self.reject(problem)
        return True

    def unambiguous(self, changes):
        if len(changes) == 1:
            return len(self.candidates) <= 1
        if len(changes) != len(self.candidates):
            return False
        distinct = {r["name"] for r in self.candidates}
        return len(distinct) > 1 or bool(
            re.search("都|全部|整餐|整顿|各|所有|两份|这两", self.text)
        )

    @property
    def instructions(self):
        return row_instructions(self.text, self.candidates)

    def target_error(self, old, new, intent):
        if self.plan.protects(old) or (new and self.plan.protects(new)):
            return "wrong_target"
        if self.candidates and old not in self.candidates:
            return "wrong_target"
        if self.bound:
            return None
        if old["day"] != self.days[0].isoformat():
            return "wrong_day"
        if (
            not self.candidates
            and self.transfer != (old, new)
            and not re.search(rf"第{old['row']}[项行份个]", self.text)
        ):
            return "unresolved_target"
        if self.text.endswith("?") and not (
            self.correction
            or re.match("能不能|可以|可不可以|请|麻烦|帮我|能否", self.text)
            or (intent and intent.kind == "revise_record" and intent.quote)
        ):
            return "uncertain_intent"
        return None

    def operation_error(self, old, new, *, replacement, batch, local, intent):
        instruction = normalize_amounts(local or self.instruction or self.text)
        target_meal = requested_meal(instruction)
        if target_meal and (not new or new["meal"] != target_meal):
            return "wrong_operation"
        if self.plan.keep_amount and (not new or new["amount"] != old["amount"]):
            return "wrong_quantity"
        if self.answering == "total" or replacement:
            return self.replacement_error(old, new, replacement)
        if not new:
            return self.removal_error(old, instruction, batch, intent)
        if REMOVE.search(instruction):
            return "wrong_operation"
        destination = self.days[1].isoformat() if len(self.days) == 2 else old["day"]
        if new["day"] != destination or len(self.days) > 2:
            return "wrong_day"
        moved = (old["day"], old["meal"]) != (new["day"], new["meal"])
        if old["meal"] != new["meal"] and MEALS[new["meal"]] not in meal_text(
            instruction
        ):
            return "wrong_operation"
        if not moved and REPLACE.search(instruction):
            return "wrong_operation"
        return self.quantity_error(old, new, batch, intent, moved, local)

    @staticmethod
    def removal_error(old, instruction, batch, intent):
        if ingredient_change(instruction, old):
            return "wrong_operation"
        if REMOVE.search(instruction) or (
            not batch and not METRIC.search(instruction) and disowned(intent)
        ):
            return None
        return "wrong_operation"

    def replacement_error(self, old, new, replacement):
        if not new or not replacement:
            return "wrong_replacement"
        instruction = self.instruction or self.text
        if not replacement_supported(instruction, old, new):
            return "wrong_replacement"
        if new["meal"] != old["meal"] or new["day"] != old["day"]:
            return "wrong_operation"
        total = (
            self.expected_total
            if self.answering == "total"
            else total_weight(instruction, old)
        )
        if total is not None and (new["unit"] != "g" or new["amount"] != total):
            return "wrong_replacement"
        return None

    def quantity_base(self, row, intent=None):
        """A new leftover replaces the old estimate. An incremental edit stacks."""
        original = re.search("原记录|原始|原来的量|按账本|已入账", self.text)
        if (
            self.previous_amount
            and not original
            and (
                re.search("再[减少加]|基础上", self.text)
                or (
                    intent
                    and intent.basis == "preview"
                    and re.search("刚才|上次|预览|之前那个", self.text)
                )
            )
        ):
            return {**row, "amount": self.previous_amount}
        return row

    def quantity_error(self, old, new, batch, intent, moved, local):
        base = self.quantity_base(old, intent)
        # The numeric label of a selected row is not the user's desired amount.
        request = (
            self.instruction if self.answering in ("scope", "target") else self.text
        )
        request = normalize_amounts(local or request)
        q = item_quantity(request, old) if batch else quantity(request)
        if intent and intent.delta and (not q or q["kind"] != intent.delta):
            return "wrong_quantity"
        if q and new["amount"] != compute(q, base):
            return "wrong_quantity"
        if not q and new["amount"] != old["amount"]:
            # Only trusted server paths may redisplay a bound preview or
            # compute a new amount from a verified after-meal observation.
            if self.photo_amount == new["amount"] and not moved:
                return None
            if self.previous_amount == new["amount"] and not moved:
                from .continuity import PREVIEW

                if PREVIEW.fullmatch(request):
                    return None
            return "wrong_quantity"
        return None
