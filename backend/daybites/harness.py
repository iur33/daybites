"""Request-scoped inference. Only validated draft data can leave the harness."""

import asyncio
import base64
import binascii
import json
import math
import re
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, ValidationInfo, model_validator

from .agent.action_evidence import explicit_resizes
from .agent.food_reference import apply_catalog
from .agent.routing import Intent
from .agent.tool_loop import StopTools, ToolLoop
from .bill import BillItem, bill_reply, share_range
from .context import MARKER, MEALS, build, encode
from .domain.intake import excluded_foods
from .domain.rice import apply_meal_reference
from .memory import habit_offer, personalize, verify_label
from .model import Model, ModelError
from .portion import Group, Measures, Portion, check_portions, photo_preview
from .prompts import (
    MEAL_AUDIT,
    PHOTO_AUDIT,
    PHOTO_COVERAGE,
    PHOTO_DRAFT,
    PROMPTS,
    turn_prompt,
)
from .schema import Amount, Meal, Name, Number, Nutrition, Request, Snapshot
from .tools import Session, records
from .verification import needs_item_review, repair, supplement, unit_conflicts

Estimate = Number | tuple[Number, Number]


class Item(BaseModel):
    draftRow: int | None = Field(None, strict=True, ge=0, le=20)
    changeQuote: str | None = Field(None, max_length=800)
    portion: Portion | None = None
    measures: Measures | None = None
    explicitAmount: bool = False
    partialSoup: bool | None = None
    officialCount: Amount | None = None
    differentRecipe: bool = False
    dish: Name | None = None
    name: Name
    meal: Meal | None = None
    amount: Amount
    unit: Literal["g", "mL"]
    category: Literal["food", "snack", "drink", "supplement"] = "food"
    kcal: Estimate
    protein: Estimate | None = None
    fat: Estimate | None = None
    carbs: Estimate | None = None
    sodiumMg: Estimate | None = None
    fiberG: Estimate | None = None
    note: str = Field("", max_length=300)

    @model_validator(mode="after")
    def valid(self):
        if not self.name.strip():
            raise ValueError("missing name")
        for k in Nutrition.model_fields:
            v = getattr(self, k)
            if isinstance(v, tuple) and v[0] > v[1]:
                raise ValueError("reversed range")
        return self

    def resolve(self, state: Snapshot):
        pct = {"kcal": state.kcalPercent, "protein": state.proteinPercent}
        values = {}
        for k in Nutrition.model_fields:
            value = getattr(self, k)
            if isinstance(value, tuple):
                low, high = value
                percent = pct.get(k, 50)
                value = (
                    low
                    if low == high
                    else math.floor(low * (100 - percent) + high * percent + 0.5) / 100
                )
            values[k] = value
        return {
            "name": self.name,
            "amount": self.amount,
            "unit": self.unit,
            "mealHint": self.meal,
            "category": self.category,
            "note": self.note,
            "nutrition": values,
            "source": "estimate",
            "explicitAmount": self.explicitAmount,
            **({"officialCount": self.officialCount} if self.officialCount else {}),
            **({"differentRecipe": True} if self.differentRecipe else {}),
            **({"skipDish": True} if self.dish == "skip" else {}),
        }


def recent_photo_target(req, state):
    turns = req.recent or state.saved
    if (
        not req.photos
        or req.draft
        or req.pendingEdit
        or req.newMeal
        or req.windowDay != req.day
        or not turns
        or turns[-1].day != req.day
        or re.search("不改|不要|不用|别改|假如|如果|昨天|前天|新的一餐", req.text)
    ):
        return None
    receipt = turns[-1].answer
    matches = [
        r
        for r in records(state, req.day)
        if r["unit"] == "g"
        and r["amount"]
        and receipt.startswith(f"已记入 {req.day} {MEALS[r['meal']]} · {r['name']} · ")
    ]
    return matches[0] if len(matches) == 1 else None


class Prediction(BaseModel):
    leftoverGrams: object = None
    rows: object = None
    revision: object = None
    habit: object = None
    hasLabel: bool = False
    safePhotos: bool = Field(False, strict=True)
    question: dict | None = None
    photoGroups: list[Group] | None = None
    photoText: str | None = None
    billExcluded: list[Name] | None = Field(None, max_length=100)
    billItems: list[BillItem] | None = Field(None, max_length=100)
    orderItems: list[str] | None = None
    action: Literal["update", "keep", "clear", "revise"] = "keep"
    reply: str = Field(max_length=400)
    foods: list[Item] = Field(max_length=20)


class RoutedPrediction(Prediction):
    intent: Intent | None = None

    @model_validator(mode="before")
    @classmethod
    def draft_scope(cls, data, info: ValidationInfo):
        # A draft has no ledger row references. Never reinterpret a dish name
        # or a draft position as authority to select an existing record.
        if info.context and info.context.draft and isinstance(data, dict):
            intent = data.get("intent")
            if (
                data.get("action") == "update"
                and isinstance(intent, dict)
                and intent.get("kind") == "draft"
                and "target" in intent
            ):
                info.context.stats["draftTargetIgnored"] = 1
                return {**data, "intent": {**intent, "target": None}}
        return data


@dataclass(frozen=True)
class Policy:
    rounds: int = 3
    calls: int = 8
    seconds: float = 48
    multi_seconds: float = 70
    audit_seconds: float = 18


def image_parts(photos: list[str]):
    parts = []
    for raw in photos:
        try:
            if len(raw) > 2_000_000 or not base64.b64decode(
                raw, validate=True
            ).startswith(b"\xff\xd8\xff"):
                raise ValueError("invalid JPEG")
        except (binascii.Error, ValueError):
            raise ModelError("invalid JPEG") from None
        parts.append(
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + raw}}
        )
    return parts


def messages(system, context, photos):
    text = encode(context)
    content = [{"type": "text", "text": text}, *photos] if photos else text
    return [{"role": "system", "content": system}, {"role": "user", "content": content}]


def edit_question(req, state):
    """Never choose a mutation from model-supplied row numbers after failed validation."""
    if req.draft:
        return "草稿已保留。你想调整草稿，还是已入账的那餐？"
    if (
        re.search("昨天|前天|上周|上次|[0-9]+[月日号]", req.text)
        and req.day == req.windowDay
    ):
        return "这次没能核对历史记录。请指出原来记在哪一餐，账本未变。"
    aliases = {
        "中午": "午餐",
        "午饭": "午餐",
        "晚饭": "晚餐",
        "晚上": "晚餐",
        "早饭": "早餐",
    }
    text = req.text
    for phrase, label in aliases.items():
        text = text.replace(phrase, label)
    meals = [key for key, label in MEALS.items() if label in text]
    rows = records(state, req.day)
    if len(meals) == 1:
        rows = [r for r in rows if r["meal"] == meals[0]]
    named = [r for r in rows if r["name"] in text]
    if named:
        rows = named
    if not rows:
        return (
            f"{req.day}"
            + (MEALS[meals[0]] if len(meals) == 1 else "")
            + "没有匹配的已记条目。要查看其他餐次吗？"
        )
    labels = [
        f"{MEALS[r['meal']]}的{r['name']} {r['amount']:g} {r['unit']}"
        if r["amount"]
        else MEALS[r["meal"]] + "的" + r["name"]
        for r in rows[:6]
    ]
    if len(rows) > 1:
        return (
            "账本未变。要调整哪一项？"
            + "、".join(labels)
            + ("等。" if len(rows) > 6 else "。")
        )
    if not named:
        return "账本未变。你指的是" + labels[0] + "吗？"
    if re.search("其实|换成|改为|不是|里面|配料", text):
        return "已找到" + labels[0] + "。更正后要沿用原份量，还是调整总量？账本未变。"
    return "已找到" + labels[0] + "。这次没能生成修改预览，账本未变。"


def legacy_edit(req, state, ctx, correction_row):
    """Preserve tasks opened before the routing policy was enabled."""
    correction = (
        ctx["允许改账"]
        and re.search(r"其实.{0,8}是|只[吃喝]了(?:一半|半份|半碗)", req.text)
        and any(
            len(row["name"]) >= 2
            and (row["name"] in req.text or row["name"][:2] + "那个" in req.text)
            for row in records(state, req.day)
        )
    )
    # Legacy policy remains pinned for tasks opened before the rollout.
    edit = bool(
        (not req.photos or correction_row is not None)
        and not req.newMeal
        and ctx["模式"] != "只读咨询"
        and (not req.draft or re.search("已记|已入账|账本", req.text))
        and not re.search(
            "不要|别删|别改|取消|不改|不删|假设|如果|试算|不用|不需要|不想|假如|要是|草稿",
            req.text,
        )
        and (
            correction
            or re.search(
                "给我改|帮我改|直接改|继续改|改一下|改成|改到|改为|删除|删掉|移到|移至|挪到|换成|调整|记错|算到|改回|放到|修改|移入|移出|移除|替换|不是.{1,30}是|认错了|识别错了",
                req.text,
            )
        )
    )
    return edit, correction


def bill_query(req):
    """Re-estimating a share is always read-only."""
    return bool(
        not req.draft
        and not req.photos
        and re.search(r"总量|整单|整桌|分摊|逐一对照|逐项估", req.text)
        and re.search(r"%|％|分之|\d+\s*/\s*\d+|逐一|逐项", req.text)
        and not re.search("记入|记账|记下|录入|补记|改成|修改|替换|更新草稿", req.text)
    )


class Harness:
    def __init__(self, model: Model, policy: Policy = Policy(), *, span=nullcontext):
        self.span = span
        self.model = model
        self.policy = policy

    async def run(
        self,
        req: Request,
        state: Snapshot,
        *,
        photo_review=None,
        part_of=None,
        correction_row=None,
        linked=False,
        trusted_target=None,
        evidence=None,
        bill_context=None,
        tool_stats=None,
        route=None,
        tool_factory=None,
    ):
        if not 0 <= (req.windowDay - req.day).days <= 365:
            raise ModelError("target day outside lab range")
        turn = MealTurn(self, req, state, route)
        ctx = build(
            req, state, part_of=part_of, readonly=route.readonly if route else None
        )
        share_query = bill_query(req)
        bounds = share_range(req.text) if share_query else None
        if share_query:
            ctx["模式"] = "只读咨询"
            if route:
                route.restriction = "hypothetical"
                route.stats["restriction"] = "hypothetical"
        gateway = None
        if route:
            edit = route.constrain(
                ctx, req, can_batch=not turn.photos and self.policy.rounds > 0
            )
            correction = (
                route.correction and len(route.candidates) == 1 and ctx["允许改账"]
            )
            gateway = tool_factory(edit)
            session = gateway.session
        else:
            edit, correction = legacy_edit(req, state, ctx, correction_row)
            session = Session(state, req.windowDay, edit)
            ctx["允许改账"] &= edit
            ctx["允许查询后批量预览"] = edit and self.policy.rounds > 0
        loop = ToolLoop(session, linked, tool_stats, gateway, self.span)
        tools = loop.visible(ctx, not turn.photos and self.policy.rounds > 0)
        target = trusted_target if linked else recent_photo_target(req, state)
        if ctx["模式"] == "只读咨询" or (route and route.answering == "total"):
            target = None
        if target:
            ctx["刚刚入账的单品"] = target
        if photo_review:
            ctx["本次单独查图结果"] = photo_review
        if evidence is not None:
            ctx["当前任务线索"] = evidence
        prompt = turn_prompt(
            ctx,
            len(turn.photos),
            bool(tools),
            edit,
            bounds=bounds,
            share_query=share_query,
            correction=correction,
            linked=linked,
            correction_row=correction_row,
        )
        history = messages(prompt, ctx, turn.photos)
        timeout = self.policy.multi_seconds if turn.multi else self.policy.seconds
        async with asyncio.timeout(timeout):
            try:
                msg = await loop.complete(turn.generate, self.policy, history, tools)
                pred, msg = await turn.validated(msg, ctx, history)
            except StopTools as err:
                return turn.result("keep", str(err)) if str(err) else turn.clarify(loop)
            except ValidationError:
                if route:
                    route.reject("invalid_candidate")
                    if route.draft:
                        return turn.result(
                            "keep",
                            "这次没能核对修改结果，原草稿已保留，账本未变。可在草稿里直接编辑。",
                        )
                    return turn.result(
                        "keep", "这次没能核对识别结果，账本未变。请重试。"
                    )
                if linked and session.attempted:
                    return turn.clarify(loop)
                raise ModelError("invalid meal response") from None
            if share_query:
                return turn.bill(pred, bounds, bill_context)
            if req.photo_draft and not req.text and ctx["模式"] != "只读咨询":
                # This operation cannot revise a receipt, even if the model
                # incorrectly asks for one. Always reach the image verifier.
                if pred.action != "update":
                    pred.action = "keep"
                return await turn.draft(pred, ctx, msg)
            if answer := turn.answer(pred, loop):
                return answer
            if result := await turn.correction(pred, loop, ctx, target):
                return result
            return await turn.draft(pred, ctx, msg)


class MealTurn:
    """All mutable model state is scoped to one request, including any audit."""

    def __init__(self, harness, req, state, route):
        self.model, self.policy = harness.model, harness.policy
        self.req, self.state, self.route = req, state, route
        self.multi = len(MARKER.findall(req.text)) > 1 or any(
            d.mealHint for d in req.draft
        )
        self.photos = image_parts(req.photos)
        self.trace = []
        self.intent = None
        self.photo_text = ""

    async def generate(self, stage, inputs, available):
        response = await self.model.generate(
            stage, inputs, available, 6000 if self.multi else 3000
        )
        self.trace.append(
            {
                "stage": stage,
                "usage": response.usage.model_dump() if response.usage else None,
            }
        )
        return response.message

    async def ask(self, stage, payload, images=None):
        try:
            async with asyncio.timeout(self.policy.audit_seconds):
                response = await self.generate(
                    stage, messages(PROMPTS[stage], payload, images or []), []
                )
            data = json.loads(response.content or "")
            if isinstance(data, dict) and not response.tool_calls:
                return data
        except (ValueError, ModelError, TimeoutError):
            pass
        return {}

    async def validated(self, msg, ctx, history):
        try:
            return self.parse(msg, ctx), msg
        except ValidationError as error:
            route = self.route
            if not route:
                raise
            # Only schema paths and error codes, never values or provider text.
            first = error.errors(include_input=False, include_context=False)[0]
            field = ".".join(map(str, first["loc"])) or "json"
            route.stats.update(invalidField=field, invalidType=first["type"])
            if (
                not route.draft
                or route.readonly
                or self.photos
                or any(m["role"] == "tool" for m in history)
            ):
                raise
            route.stats["draftRetry"] = 1
            hint = (
                f"上次输出未通过校验（{field}，{first['type']}）。请根据原请求重新输出完整 JSON。"
                "只允许更新待确认草稿或回答，不得清空草稿或修改账本。"
                "更新用 action=update、intent.kind=draft、完整 foods，不填 target。"
            )
            try:
                fixed = await self.generate(
                    "meal", [*history, {"role": "user", "content": hint}], []
                )
            except ModelError:
                raise error from None
            if fixed.tool_calls:
                raise
            pred = self.parse(fixed, ctx)
            if pred.action not in ("update", "keep") or (
                pred.intent and pred.intent.kind not in ("draft", "answer", "clarify")
            ):
                raise
            route.stats["draftRetryValid"] = 1
            return pred, fixed

    def parse(self, msg, ctx):
        route = self.route
        pred = (RoutedPrediction if route else Prediction).model_validate_json(
            msg.content or "", context=route
        )
        photo_review = ctx.get("本次单独查图结果")
        if photo_review:
            self.photo_text = photo_review["观察"]
        if self.photos:
            self.photo_text = (pred.photoText or "").strip()[:2000]
        if route:
            route.stats["modelAction"] = pred.action
            self.intent = pred.intent
            if pred.intent:
                route.stats["intent"] = pred.intent.kind
                if pred.intent.target and not pred.rows and pred.action == "revise":
                    pred.rows = pred.intent.rows
        return pred

    def result(
        self, action, reply, *, foods=None, offers=None, preview=None, audit="skipped"
    ):
        return {
            "action": action,
            "reply": reply,
            "foods": foods or [],
            "offers": offers or [],
            "preview": preview,
            "audit": audit,
            "trace": self.trace,
            **(
                {"missing": self.intent.missing}
                if self.intent and self.intent.missing
                else {}
            ),
            **({"photoText": self.photo_text} if self.photo_text else {}),
        }

    def clarify(self, loop):
        loop.count("editClarifications")
        route = self.route
        if route and route.draft:
            return self.result(
                "keep", "原草稿已保留。请指出要调整的菜和改法，账本未变。"
            )
        if route and route.rejected and not route.has_edit_evidence:
            return self.result(
                "keep", "本次未修改账本。如需更正，请说明要改哪一项和怎么改。"
            )
        reply = edit_question(self.req, self.state)
        if route and route.instructions:
            return self.result(
                "keep",
                "没能一起核对这些改动，未生成部分预览。请逐项确认原菜名和目标值，或分开发送。",
            )
        if route and route.bound and route.answering == "total":
            reply = f"已保留{route.bound['name']}，这次没能核对整道菜的替换。请核对总重量，原记录未变。"
        elif route and route.rejected == "wrong_operation":
            reply = "没能完整核对要求的改动，未生成预览。请核对食物、餐次和要做的调整。"
        elif route and route.rejected == "wrong_quantity":
            reply = "份量与这次的要求对不上，账本未变。请确认最终份量。"
        elif route and route.rejected == "uncertain_intent":
            reply = "你想先看看影响，还是要预览修改？账本未变。"
        return self.result("keep", reply)

    def answer(self, pred, loop):
        route, intent = self.route, self.intent
        if not route or not (
            route.readonly
            or (intent and intent.kind in ("answer", "clarify", "remember"))
        ):
            return None
        if intent and intent.kind == "remember" and not route.readonly:
            if offer := habit_offer(self.req, self.state, pred.habit):
                return self.result(
                    "keep", "可以保存为饮食习惯，请先核对。", offers=[offer]
                )
            return self.result("keep", "还没有保存习惯。请说一下你平时的饮食偏好。")
        if pred.action != "keep" or loop.session.preview:
            return self.result("keep", "本次只做咨询，账本未变。请说明想比较哪一项。")
        return self.result("keep", pred.reply)

    def bill(self, pred, bounds, bill_context):
        if bounds and pred.billItems:
            if bill_context is not None:
                bill_context.update(
                    items=[i.model_dump() for i in pred.billItems],
                    excluded=pred.billExcluded or [],
                )
            return self.result(
                "keep", bill_reply(pred.billItems, bounds, pred.billExcluded)
            )
        if bounds and re.search(r"千卡|大卡|kcal", pred.reply, re.IGNORECASE):
            return self.result(
                "keep",
                "未取得可核对的整单分项，请引用账单或提供菜品清单。账本未变。",
            )
        return self.result("keep", pred.reply)

    async def correction(self, pred, loop, ctx, target):
        if output := self.leftover(pred, loop, target):
            return output
        session, route, intent = loop.session, self.route, self.intent
        photo_review = ctx.get("本次单独查图结果")
        if (
            loop.linked
            and target
            and pred.action == "keep"
            and re.search("权限|是否需要|需要我|要我|确认后", pred.reply)
        ):
            pred.reply = f"{target['name']}原记 {target['amount']:g} g。还剩多少？可以说一个大概的量。"
        if pred.action == "keep" and re.search(
            "改账权限|修改权限|开启权限|授予权限|已收到.{0,6}权限", pred.reply
        ):
            pred.reply = "账本未变。要调整哪道菜、改到多少？"
        if (
            ctx["允许改账"]
            and (not route or (route.suppress_new and not intent))
            and not session.attempted
            and not re.search("哪一|哪份|哪道|哪个|多少克|[？?]", pred.reply)
            and pred.action == "keep"
            and not pred.foods
        ):
            plan = await self.ask("revision", ctx)
            if plan.get("rows"):
                pred.action = "revise"
                pred.rows = plan["rows"]
                pred.revision = plan.get("revision")
        if (
            route
            and loop.gateway
            and not intent
            and pred.action == "revise"
            and not pred.foods
            and ctx["允许查询后批量预览"]
            and not ctx["允许改账"]
            and self.policy.calls >= 2
            and self.policy.rounds >= 2
            and not session.attempted
            and not route.stats.get("toolAttempts")
            and (updates := explicit_resizes(route, pred.rows, pred.revision))
        ):
            await loop.preview_resizes(updates)
        if session.attempted or pred.action == "revise":
            return self.revision(pred, loop, ctx)
        if pred.action not in ("update", "clear"):
            return None
        if photo_review and photo_review.get("随后入账回执") and not self.req.draft:
            return self.result("keep", photo_review["观察"] + "。原账本未改动。")
        if route and (
            route.suppress_new or (intent and intent.kind == "revise_record")
        ):
            route.reject("draft_conflict")
            return self.clarify(loop)
        if not route and session.edit:
            return self.result("keep", "请确认要改的已记项目，未新增记录。")
        return None

    def leftover(self, pred, loop, target):
        route = self.route
        if (
            target
            and pred.action == "keep"
            and not pred.foods
            and type(pred.leftoverGrams) in (int, float)
            and 0 < pred.leftoverGrams < target["amount"]
            and target["name"] in (self.photo_text + pred.reply)
        ):
            amount = round(target["amount"] - pred.leftoverGrams, 2)
            if 0 < amount < target["amount"]:
                from datetime import date

                preview = Session(
                    self.state, date.fromisoformat(target["day"]), True
                ).direct([target["row"]], {"op": "grams", "amount": amount}, [])
                if route:
                    # A receipt can authorize this specific rescale after
                    # the photo has been identified. It does not preselect
                    # that receipt for every newly uploaded meal.
                    if route.candidates and target not in route.candidates:
                        return self.clarify(loop)
                    route.bind(target)
                    route.photo_amount = amount
                    if not route.validate(preview, intent=self.intent):
                        return self.clarify(loop)
                    route.stats.update(path="photo", boundTarget=1)
                return self.result(
                    "revise", "按餐后剩余量估算，请核对。", preview=preview
                )
        return None

    def revision(self, pred, loop, ctx):
        session, route, intent = loop.session, self.route, self.intent
        preview = session.preview
        if not session.attempted and ctx["允许改账"]:
            try:
                preview = session.direct(
                    pred.rows,
                    pred.revision,
                    pred.foods,
                    text=self.req.text,
                    has_label=pred.hasLabel,
                )
            except (TypeError, ValueError, IndexError, OverflowError):
                pass
        if (
            preview
            and route
            and (
                (intent and intent.kind in ("new_meal", "draft"))
                or not route.validate(preview, intent=intent, queried=session.attempted)
            )
        ):
            preview = None
        if preview:
            if route:
                route.stats["path"] = "tool" if session.attempted else "direct"
            return self.result(
                "revise", "请核对改账预览，尚未写入账本。", preview=preview
            )
        if loop.linked:
            loop.count("unresolvedPreviews")
            if (
                pred.action == "keep"
                and re.search("哪一|哪份|哪道|哪个|多少克|[？?]", pred.reply)
                and not re.search(
                    "权限|已修改|已删除|已记入|已调整|已更新|日期.{0,5}餐次.{0,5}菜名",
                    pred.reply,
                )
            ):
                loop.count("editClarifications")
                return self.result("keep", pred.reply)
            return self.clarify(loop)
        return self.result("keep", "无法核对原记录，请确认日期、餐次和菜名。")

    async def draft(self, pred, ctx, msg):
        req, multi = self.req, self.multi
        if (
            ctx["模式"] == "只读咨询"
            or not req.text.strip()
            and (pred.orderItems or "订单" in pred.reply)
        ):
            pred.action = "keep"
        if (
            pred.orderItems
            and pred.action == "keep"
            and "订单菜品（未入账）" not in pred.reply
        ):
            pred.reply += (
                "\n订单菜品（未入账）：" + "、".join(pred.orderItems[:20])[:800]
            )
        if pred.action == "clear" and (not req.draft or pred.foods):
            pred.action = "keep"
        if pred.action == "update" and not pred.foods:
            pred.action = "keep"
        pred, audit = await self.audit(pred, ctx, msg)
        if (
            req.photo_draft
            and not req.text
            and pred.action == "keep"
            and not pred.orderItems
        ):
            return self.result(
                "keep",
                "还没能确定可食份量。请补充食物和吃下的量，或点「查热量 · 手动记」。账本未变。",
                audit=audit,
            )
        if multi and pred.action == "update":
            original = [f.meal for f in pred.foods]
            if not await repair(pred, ctx, self.ask):
                return self.result("keep", "请按餐次分行核对后重试。", audit="check")
            if original != [f.meal for f in pred.foods]:
                audit = "adjusted"
                pred.reply = "已按餐次拆分草稿，请核对各餐明细。"
        if ctx["模式"] == "只读咨询" or pred.action == "clear":
            return self.result(pred.action, pred.reply, audit=audit)
        return await self.estimate(pred, audit)

    async def audit(self, pred, ctx, msg):
        req, state, photos, multi = self.req, self.state, self.photos, self.multi
        audit = "skipped"
        recover = (
            req.photo_draft
            and not req.text
            and pred.action == "keep"
            and not pred.orderItems
            and not pred.hasLabel
            and ctx["模式"] != "只读咨询"
        )
        combine = bool(
            photos
            and ctx["模式"] != "只读咨询"
            and not pred.orderItems
            and not pred.hasLabel
            and re.search("还有|另外|再加|加上|都记|一起记|都吃", req.text)
            and not re.search(
                "只记|只算|别记|不记|不用记|不要记|没吃|先不|订单|外卖|不算|不吃|[?？]",
                req.text,
            )
        )
        conflicts = (
            unit_conflicts(req.text, pred.foods) if pred.action == "update" else {}
        )
        if (
            recover
            or conflicts
            or (
                pred.action == "update"
                and (photos or multi or needs_item_review(pred.foods, req.draft))
            )
            or (combine and pred.action == "keep")
        ):
            audit = "check"
            review_input = {"context": ctx, "初稿": json.loads(msg.content)}
            if conflicts:
                review_input["单位冲突（应使用的单位）"] = conflicts
            if recover:
                # No model prose about earlier meals enters the second look.
                # Reuse the normal verification budget instead of a third call.
                review_input = {"context": ctx, "图文核对": PHOTO_DRAFT}
                self.photo_text = ""
            if photos:
                if req.photo_draft:
                    review_input["本次上传文件数"] = len(photos)
                if combine and (
                    not any(g.items for g in pred.photoGroups or [])
                    or re.search("未计入|没计入|未记|未算|没算|未包含", pred.reply)
                ):
                    review_input["图文核对"] = (
                        "草稿可能只含文字新增项。请逐一核对图中前景食物并补齐，不能仅凭文字忽略照片。"
                    )
                try:
                    check_portions(
                        pred, [f.resolve(state) for f in pred.foods], req, state
                    )
                except (ValueError, OverflowError) as error:
                    review_input["校验失败"] = (
                        str(error)
                        + " 请重新看原图逐菜复核，返回修正后的完整 update，不能返回 ok。"
                    )
            try:
                async with asyncio.timeout(self.policy.audit_seconds):
                    review = await self.generate(
                        "audit",
                        messages(
                            MEAL_AUDIT
                            + (PHOTO_AUDIT + PHOTO_COVERAGE if photos else "")
                            + (PHOTO_DRAFT if req.photo_draft else ""),
                            review_input,
                            photos,
                        ),
                        [],
                    )
                if review.tool_calls:
                    raise ModelError("unexpected audit tools")
                check = json.loads(review.content or "")
                if isinstance(check, dict) and check.get("ok") is True:
                    audit = "check" if recover else "passed"
                else:
                    fixed = Prediction.model_validate(check)
                    if fixed.action == "update" and fixed.foods:
                        units = {item.name: item.unit for item in fixed.foods}
                        if unit_conflicts(req.text, fixed.foods) or any(
                            units.get(k) != v for k, v in conflicts.items()
                        ):
                            raise ValueError("inconsistent serving unit")
                        fixed.hasLabel |= pred.hasLabel
                        fixed.safePhotos &= pred.safePhotos
                        if photos and not recover:
                            check_portions(
                                fixed,
                                [f.resolve(state) for f in fixed.foods],
                                req,
                                state,
                            )
                        if photos and fixed.photoText:
                            self.photo_text = fixed.photoText.strip()[:2000]
                        pred = fixed
                        audit = "adjusted"
            except (TimeoutError, ModelError, ValueError, OverflowError):
                audit = "check"
        if conflicts and audit != "adjusted":
            self.photo_text = ""
            return Prediction(
                foods=[],
                reply="没能核对重量和容量。请补充食物名称及实际摄入的克数或毫升数。",
            ), "check"
        if combine and (
            pred.action == "keep"
            or re.search("未计入|没计入|未记|未算|没算|未包含", pred.reply)
        ):
            pred.reply += " 如有漏项，可说「补齐图中食物」，我会按照片解析估算。"
        return pred, audit

    async def estimate(self, pred, audit):
        req, state, photos = self.req, self.state, self.photos
        foods = (
            [item.resolve(state) for item in pred.foods]
            if pred.action == "update"
            else []
        )
        offers = []
        pred.hasLabel = (
            pred.hasLabel
            or any(p.role == "label" for g in pred.photoGroups or [] for p in g.photos)
            or bool(
                re.search(
                    r"每\s*\d+\s*(克|g|毫升|ml).*(千焦|千卡|kJ|kcal|大卡)",
                    req.text,
                    re.IGNORECASE | re.DOTALL,
                )
            )
        )
        notice = ""
        try:
            if foods:
                try:
                    estimates, used_net = check_portions(pred, foods, req, state)
                except (ValueError, OverflowError):
                    pred = photo_preview(pred, req, state)
                    notice = pred.reply
                    self.photo_text = ""
                    foods = [item.resolve(state) for item in pred.foods]
                    estimates, used_net = check_portions(pred, foods, req, state)
                if any(
                    item.amount != food["amount"]
                    for item, food in zip(pred.foods, foods, strict=True)
                ):
                    audit = "adjusted"
                    pred.reply = (
                        "已重新计算份量和营养，请核对草稿。点开菜名下的说明可查看依据。"
                    )
                if estimates:
                    if audit == "passed":
                        audit = "check"
                    pred.reply = (
                        "餐前餐后对比估算，"
                        + "、".join(estimates[:3])
                        + ("等" if len(estimates) > 3 else "")
                        + "。照片难以判断厚度，请核对草稿中的实际食用克数，有偏差可直接修改。"
                    )
                elif req.photos and used_net:
                    pred.reply = (
                        "已按你提供的实际食用量计算，没有再扣除照片中的剩余部分。"
                    )
            personalize(req, state, pred, foods, offers)
        except (ValueError, OverflowError):
            return self.result(
                "keep",
                "没能核对餐前和餐后的份量。可以回复「按图再估」，也可以补充哪道菜剩得最多。"
                if len(req.photos) > 1 and not req.draft
                else "份量证据不一致，请补充实际摄入的克数或毫升数。",
                audit="check",
            )
        if pred.hasLabel:
            label = await self.ask(
                "verifyLabel", {"text": req.text, "foods": foods}, photos
            )
            try:
                checked = [dict(f) for f in foods]
                verify_label(req, state, pred, checked, label, offers)
                foods = checked
            except (ValueError, OverflowError):
                audit = "check"
                offers = []
        if apply_meal_reference(foods, state, req, pred, bool(photos)) and re.search(
            r"\d\s*(?:千卡|大卡|kcal)", pred.reply, re.IGNORECASE
        ):
            pred.reply = "已按熟米饭的实际份量换算热量，请核对草稿。"
        for item, food in zip(pred.foods if foods else [], foods, strict=True):
            if (
                req.photos
                and apply_catalog(food, state, req.text, pred.hasLabel)
                and re.search(r"\d\s*(?:千卡|大卡|kcal)", pred.reply, re.IGNORECASE)
            ):
                pred.reply = "已按可食重量和对应做法换算，请核对草稿中的参考条目。"
            if item.partialSoup or food.get("partialSoup"):
                food.update(partialSoup=True)
                food["nutrition"]["sodiumMg"] = None
        if foods:
            # Existing drafts reconcile rows individually. For a new proposal
            # do not accept an inconsistent set or silently discard the rest.
            if not req.draft and excluded_foods(req.text, [f["name"] for f in foods]):
                return self.result(
                    "keep",
                    "识别结果包含你说不计入的食物，已暂缓生成草稿。请确认要记录的食物和份量。",
                    audit="check",
                )
            await supplement(foods, pred, state, self.ask)
        if re.search(
            "不保存|不要保存|不入库|不要入库|别记住|试算|不要记住|不加入|不要加入|别保存|别入库",
            req.text,
        ):
            offers = []
        output = self.result(
            pred.action,
            notice or pred.reply,
            foods=foods,
            offers=offers,
            audit="check" if notice else audit,
        )
        # Older task policies may also receive structured row references.
        # Preserve them when an actual draft was supplied to the model.
        if (
            foods
            and req.draft
            and (not self.route or self.route.draft)
            and any(f.draftRow is not None for f in pred.foods)
        ):
            output["draftRows"] = [(f.draftRow, f.changeQuote) for f in pred.foods]
        if foods and photos:
            if not output.get("photoText"):
                output["photoText"] = "；".join(
                    f"{f['name']} 约{f['amount']:g}{f['unit']} {f['note']}"
                    for f in foods
                )[:2000]
            output.update(
                safePhotos=pred.safePhotos,
                photoGroups=[g.model_dump() for g in pred.photoGroups or []],
            )
        if foods and pred.question:
            title = pred.question.get("title")
            opts = pred.question.get("options")
            if (
                isinstance(title, str)
                and len(title) <= 60
                and isinstance(opts, list)
                and 2 <= len(opts) <= 4
                and all(isinstance(x, str) and len(x) <= 45 for x in opts)
            ):
                output["question"] = {"title": title, "options": opts}
        return output
