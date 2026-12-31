import asyncio
import json
import os
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import date

from pydantic import Field

from ..agent import legacy_followup
from ..agent.clarification import independent_total, question_from, remember_question
from ..agent.continuity import Continuation, reference, relocate, stable_rows
from ..agent.dialogue import Dialogue
from ..agent.evidence import indexed, metadata, observed, project
from ..agent.food_reference import catalog_meal, reference_query
from ..agent.legacy_followup import FAILED, continue_edit, is_reply, keep, retry_edit
from ..agent.meal_plan import packaged_meal, parallel_meal
from ..agent.routing import Route
from ..agent.turn_plan import restriction
from ..bill import repeat_share
from ..context import MEALS, encode, summary
from ..database import meter
from ..domain.journal import (
    FIELDS,
    UNITS,
    basis,
    context_state,
    convert,
    recorded,
    require,
    snapshot,
    uid,
)
from ..domain.nutrition import breakdown
from ..domain.units import AMOUNT_FIELD, batch_operation
from ..harness import Harness, image_parts, messages
from ..infrastructure.accounts import identity, purge, reserve, today
from ..infrastructure.contributions import stage
from ..infrastructure.conversation import prior_refs
from ..infrastructure.food_lookup import official
from ..infrastructure.media_review import MediaReview
from ..infrastructure.photo_lookup import (
    read_images,
    review_group,
    review_selection,
)
from ..infrastructure.provider import Execution
from ..infrastructure.session import snapshot_for
from ..infrastructure.tool_session import ToolSession
from ..prompts import PROMPTS
from ..schema import Draft, Request, Snapshot, Turn


class LegacyRequest(Request):
    """The original /analyze form allows six images, chat allows three."""

    photos: list[str] = Field(default_factory=list, max_length=6)


def label(data):
    require(data.get("status") == "label", "请提供清晰的单个营养表", 422)
    units = {"g": "g", "克": "g", "ml": "mL", "毫升": "mL"}
    u = data["unit"].lower()
    unit = units.get(
        u, "份" if u in UNITS or u in ("桶", "支", "枚", "听", "只") else None
    )
    energy = data.get("energy")
    kind = (data.get("energyUnit") or "").lower()
    n = {k: data.get(k) for k in FIELDS}
    n["kcal"] = None
    if energy is not None:
        if kind in ("kj", "千焦", "千焦耳"):
            n["kcal"] = round(energy / 4.184, 1)
        if kind in ("kcal", "千卡", "大卡"):
            n["kcal"] = energy
    require(any(v is not None for v in n.values()), "营养数据不清晰", 422)
    b = {"nutrition": n, "amount": data["amount"], "unit": unit}
    size = data.get("portionSize")
    if unit in ("g", "mL") and type(size) in (float, int) and 0 < size <= 50000:
        b["portion"] = {"size": size, "unit": "份"}
    return {
        "name": (data.get("name") or "").strip(),
        "aliases": [],
        "category": data.get("category", "food"),
        "source": "label",
        "basis": basis(b),
    }


def adapt(result, state, day):
    if preview := result.pop("preview", None):
        ids = []
        edits = []
        snaps = {d: encode(snapshot(recorded(state, d))) for d in preview["snapshots"]}
        for c in preview["changes"]:
            old, new = c["before"], c["after"]
            i = recorded(state, old["day"])[old["row"] - 1]["id"]
            ids.append(i)
            edit = {"id": i}
            if new is None:
                edit["remove"] = True
            else:
                if new["meal"] != old["meal"]:
                    edit["meal"] = new["meal"]
                if new["day"] != old["day"]:
                    edit["day"] = new["day"]
                if not preview.get("replacement") and new["amount"] != old["amount"]:
                    require(old["unit"] == new["unit"] and old["unit"] in AMOUNT_FIELD)
                    edit[AMOUNT_FIELD[old["unit"]]] = new["amount"]
            edits.append(edit)
        revision = {"op": batch_operation(edits), "edits": edits, "snapshots": snaps}
        if len(ids) == 1 and new and preview.get("nameOnly"):
            # The server reconstructed the original food, including its source,
            # basis and manual notes. Do not replace it with estimated values.
            revision = {"op": "replace", "food": preview["replacement"]}
        elif len(ids) == 1 and new and preview.get("replacement"):
            revision = {
                "op": "replace",
                "food": {
                    "name": new["name"],
                    "amount": new["amount"],
                    "unit": new["unit"],
                    "nutrition": {k: new[k] for k in FIELDS},
                    "category": "food",
                    "weight": "unknown",
                    "note": preview["replacement"]["note"],
                    "source": "estimate",
                    "explicitAmount": preview["replacement"]["explicitAmount"],
                },
            }
        result["change"] = {
            "kind": "reviseDay",
            "revision": revision,
            "entryIds": ids,
            "requestId": uid(),
            "snapshot": snaps.get(day, ""),
            "day": day,
        }
        result["reply"] = "；".join(
            describe_change(c["before"], c["after"]) for c in preview["changes"]
        ) + ("，可能重复" if preview["warnings"] else "")
        if preview.get("replacement"):
            details = revision["food"]["note"]
            if details:
                result["reply"] += " · " + details
            for key, unit in (("kcal", "kcal"), ("sodiumMg", "mg 钠")):
                if old.get(key) != new.get(key) and new.get(key) is not None:
                    result["reply"] += f" · {new[key]:g} {unit}"
        result["action"] = "keep"
    products = []
    for offer in result.pop("offers", []):
        if offer["kind"] == "habit":
            result["habit"] = offer["text"]
        if offer["kind"] == "label":
            b = offer["basis"]
            if b.get("portionSize"):
                b["portion"] = {"unit": "份", "size": b["portionSize"]}
            products.append(
                {
                    "id": uid(),
                    "name": offer["name"],
                    "source": "label",
                    "basis": basis(b),
                    "aliases": [],
                    "category": "food",
                }
            )
    result["offers"] = products
    for f in result["foods"]:
        f.setdefault("weight", "unknown")
        if not f.get("mealHint"):
            f.pop("mealHint", None)
        if f["source"] in ("library", "fixed"):
            f.update(
                fromLibrary=True,
                source="label" if f["source"] == "library" else "estimate",
            )
    result.pop("trace", None)
    return result


def resume_preview(turns, state, day):
    """Rebuild only an unambiguous failed grams preview against the live ledger."""
    if not turns or turns[-1]["answer"] != FAILED or not turns[-1].get("id"):
        return None
    ctx = context_state(state)
    ctx.saved = [
        Turn.model_validate({k: v for k, v in t.items() if k in Turn.model_fields})
        for t in turns
    ]
    req = Request(text="继续改", day=day, windowDay=day)
    result, _ = continue_edit(req, ctx)
    if not result or not result.get("preview"):
        return None
    data = adapt(result, state, day)
    return {
        "turnId": turns[-1]["id"],
        "change": data["change"],
        "reply": "按之前讨论的估算，" + data["reply"],
    }


def describe_change(old, new):
    if not new:
        return old["name"] + " → 删除"
    if (
        old["amount"]
        and new["amount"]
        and old["amount"] != new["amount"]
        and all(old[k] == new[k] for k in ("name", "meal", "unit", "day"))
    ):
        text = f"{describe(old)} → {new['amount']:g}{new['unit']}"
        if old["kcal"] is not None and new["kcal"] is not None:
            text += f"（{old['kcal']:g} → {new['kcal']:g} kcal）"
        return text
    return old["name"] + " → " + describe(new)


def describe(e):
    amount = f"{e['amount']:g}" if e["amount"] else ""
    return f"{e['day']} {MEALS[e['meal']]} {e['name']} {amount}{e['unit']}"


def shortcut(text, state, day):
    if text.rstrip("？?。") in (
        "今天吃了多少",
        "看我今天的数据",
        "今天吃了什么",
        "看我今日的数据",
    ):
        rows = recorded(state, day)
        if not rows:
            return {"action": "keep", "reply": "当天还没有已确认的记录。", "foods": []}
        total = summary(context_state(state), date.fromisoformat(day))["已知合计"]
        reply = (
            "、".join(e["name"] for e in rows)
            + "。"
            + "，".join(
                title
                + " "
                + (f"{total[k]:g}{unit}" if total[k] is not None else "未知")
                for k, title, unit in zip(
                    FIELDS,
                    ["热量", "碳水", "蛋白质", "脂肪", "钠", "膳食纤维"],
                    ["kcal", "g", "g", "g", "mg", "g"],
                    strict=True,
                )
            )
        )
        return {"action": "keep", "reply": reply, "foods": []}
    return None


class Metered:
    def __init__(self, model, emit):
        self.model = model
        self.trace = []
        self.emit = emit

    async def generate(self, stage, inputs, tools, limit):
        self.emit("正在复查原图" if stage == "photoReview" else stage)
        resp = await self.model.generate(stage, inputs, tools, limit)
        self.trace.append(
            {"stage": stage, "usage": resp.usage.model_dump() if resp.usage else None}
        )
        return resp


def meal_request(submission, state):
    """Normalize both API generations before resolving any continuation."""
    form, day, window, mode = (
        submission.form,
        submission.day,
        submission.window,
        submission.mode,
    )
    text = form.get("text", "").strip()
    draft = [
        Draft.model_validate({k: v for k, v in f.items() if k in Draft.model_fields})
        for f in json.loads(form.get("draft", "[]"))
    ]
    schema = LegacyRequest if mode in ("trial", "record", "amend") else Request
    recent = json.loads(form.get("recent", "[]"))
    require(isinstance(recent, list))
    for turn in recent:
        require(isinstance(turn, dict))
        # /api/chat-day adds a display count, not part of model context.
        turn.pop("photoCount", None)
    req = schema(
        text=text,
        day=day,
        windowDay=window,
        draft=draft,
        photos=submission.images,
        localTime=form.get("localTime"),
        recent=recent,
        draftDay=form.get("draftDay") or None,
        draftMeal=form.get("draftMeal"),
        newMeal=form.get("newMeal") == "1",
        pendingEdit=form.get("pendingEdit"),
    )
    if mode in ("trial", "record", "amend"):
        conversation = json.loads(form.get("conversation", "[]"))
        require(len(conversation) <= 3)
        req.recent = [
            Turn(day=window, ask=t["input"], answer=t["reply"]) for t in conversation
        ]
        if mode == "amend":
            req.draft = [
                Draft.model_validate(
                    {k: v for k, v in item.items() if k in Draft.model_fields}
                )
                for item in recorded(state, day)
                if item["meal"] == form["meal"]
            ][:20]

    return req


def photo_context(turns, key):
    """V1 has no evidence index. Retain its original lookup boundary."""
    caption = ""
    receipt = ""
    for i, turn in enumerate(turns):
        if turn.id != key:
            continue
        caption = turn.ask
        for later in turns[i + 1 :]:
            if later.answer.startswith("已记入 "):
                receipt = later.answer
                break
            if "张照片" in later.ask or "放弃草稿" in later.answer:
                break
        break

    return {"原图说明": caption, "随后入账回执": receipt}


async def official_foods(foods, form):
    for f in foods:
        count = f.pop("officialCount", None)
        if (
            count
            and count <= 20
            and not f.get("differentRecipe")
            and form.get("noWeb") != "true"
            and os.getenv("DAYBITES_PY_OFFICIAL") == "1"
        ):
            try:
                async with asyncio.timeout(4):
                    ref = await official(f["name"])
            except TimeoutError:
                ref = None
            if ref:
                f.update(
                    **ref,
                    unit="个",
                    amount=count,
                    nutrition=convert(ref["basis"], count, "个"),
                    note=ref["official"]["explanation"],
                )


@dataclass(kw_only=True, repr=False)
class MealRecognition:
    """Prepare in a short read transaction. Model calls happen after it closes."""

    req: Request
    ctx: Snapshot
    state: dict
    execution: Execution | None
    mode: str
    form: dict
    retry: str | None
    retry_images: list[str]
    link: Continuation = field(default_factory=Continuation)
    lookup: MediaReview | None = None
    bound_replacement: dict | None = None
    expected_row: int | None = None

    @property
    def features(self):
        return self.execution.features if self.execution else frozenset()

    @property
    def linked(self):
        return self.mode == "meal" and "continuity" in self.features

    @property
    def scoped_media(self):
        return self.mode == "meal" and "evidence" in self.features

    @property
    def route(self):
        return self.execution.route if self.execution else None

    @property
    def has_image(self):
        return bool(self.req.photos or self.retry)

    @property
    def legacy_replacement(self):
        return (
            self.linked
            and not self.route
            and not self.has_image
            and not self.req.draft
            and self.req.day == self.req.windowDay
            and self.form.get("consult") != "1"
            and self.execution.task.kind == "meal"
        )

    @property
    def followup(self):
        return (
            self.mode == "meal"
            and is_reply(self.req.text)
            and (not self.has_image or self.scoped_media or retry_edit(self.req.text))
        )

    def project_media(self, db, owner, enabled):
        req, ctx, ex = self.req, self.ctx, self.execution
        window = req.windowDay.isoformat()
        meta = metadata(db, owner, window)
        if (
            ctx.saved
            and not self.has_image
            and not req.newMeal
            and not req.draft
            and not ex.task.workspace
            and req.day == req.windowDay
        ):
            previous = meta.get(ctx.saved[-1].id)
            if previous and previous[1]["kind"] == "answer":
                reply = repeat_share(req.text, previous[1], ex.scope.rt.clock())
                if reply:
                    ex.observations["bill"] = previous[1]["bill"]
                    return adapt(keep(reply), self.state, window)
        project(ctx, req, ex, meta, explicit=self.retry)
        if not enabled or req.photos or req.newMeal:
            require(not self.retry, "当前不支持复查旧图。", 403)
            return None
        groups = indexed(
            db,
            owner,
            window,
            ctx.saved,
            meta,
            task_id=ex.task.id,
            text=req.text,
            explicit=self.retry,
            observations=ex.observations,
        )
        if self.retry:
            require(self.retry in groups, "原照片已失效，可补发照片。", 404)
            self.lookup = MediaReview(ex, self.retry, groups[self.retry], req.text)
        return None

    def continue_task(self, refs):
        ex, req = self.execution, self.req
        if self.legacy_replacement:
            self.req, self.bound_replacement = legacy_followup.replacement_target(
                req, self.state, self.ctx, ex.task.workspace.get("replacementQuestion")
            )
        dialogue = Dialogue(
            req=self.req,
            ctx=self.ctx,
            state=self.state,
            workspace=ex.task.workspace,
            prior=refs,
            route=self.route,
            has_image=self.has_image,
        )
        self.link = dialogue.resolve(
            readonly=ex.task.kind == "query" or self.form.get("consult") == "1",
            aside=ex.aside,
        )
        if self.link.result:
            if self.route:
                self.route.stats["path"] = self.link.path
                ex.end_context = self.link.end_context
                ex.resized_draft = self.link.path == "draft"
            if self.link.waiting:
                ex.context_stats["editClarifications"] = 1
                ex.waiting.update(self.link.waiting)
        return self.link.result

    def local_result(self, db, user, photos):
        ex, req = self.execution, self.req
        window = req.windowDay.isoformat()
        if self.linked:
            refs = prior_refs(db, user["owner"], window, self.ctx.saved)
            if result := self.continue_task(refs):
                if photos:
                    stage(db, user, self.form, result, photos, window, execution=ex)
                day = (
                    self.link.target["day"] if self.link.target else req.day.isoformat()
                )
                return adapt(result, self.state, day)
        elif self.followup and not (self.retry and self.scoped_media):
            self.req, result, self.expected_row = legacy_followup.photo_followup(
                req, self.ctx, self.has_image
            )
            if result:
                return adapt(result, self.state, window)
        if self.mode != "meal" or self.has_image:
            return None
        if self.route and (self.route.suppress_new or self.route.linked):
            return None
        single = packaged_meal(
            self.req, self.state["products"], optimized="portions" in self.features
        )
        if not single and self.form.get("consult") != "1":
            single = catalog_meal(req, self.state)
        if not single:
            return None
        if self.route:
            self.route.stats["path"] = "library"
        stage(db, user, self.form, single, photos, window, execution=ex)
        return adapt(single, self.state, window)

    async def review(self, model, span):
        if not self.retry:
            return None
        if not self.scoped_media:
            return await review_group(
                model,
                self.retry_images,
                photo_context(self.ctx.saved, self.retry),
                self.req.text,
            )
        with span("tool.review_photo"):
            return await self.lookup.explicit(model, self.retry)

    async def plan(self, model, span):
        if (
            self.mode != "meal"
            or self.followup
            or self.bound_replacement
            or self.form.get("planMeal") != "1"
            or (self.route and not self.route.may_plan)
        ):
            return None
        if self.route:
            self.route.stats.update(splitAttempt=1, path="split")
        with span("plan"):
            return await parallel_meal(
                model,
                self.req,
                self.ctx,
                self.state["products"],
                execution=self.execution,
            )

    async def infer(self, model, span, review):
        req, ex, ctx = self.req, self.execution, self.ctx
        if not review and (planned := await self.plan(model, span)) is not None:
            return planned
        if self.route:
            self.route.stats["path"] = "model"
        bill_context = (
            {}
            if self.scoped_media and req.day == req.windowDay and not self.retry
            else None
        )
        result = await Harness(model, span=span).run(
            req,
            ctx,
            photo_review=review,
            bill_context=bill_context,
            tool_stats=ex.context_stats if ex else None,
            correction_row=self.expected_row,
            linked=self.linked,
            trusted_target=self.link.target,
            evidence=ex.projection if self.scoped_media else None,
            route=self.route,
            tool_factory=lambda allow: ToolSession(ex, ctx, req.windowDay, allow),
        )
        if bill_context:
            ex.observations["bill"] = {**bill_context, "until": ex.task.expires}
        return result

    def finish(self, result):
        if self.route:
            remember_question(self.route, result, self.state, self.ctx, self.execution)
            result.pop("missing", None)
        elif self.legacy_replacement:
            result = legacy_followup.finish_replacement(
                self.req,
                result,
                self.state,
                self.bound_replacement,
                self.execution.waiting,
            )
        elif self.expected_row:
            return legacy_followup.verify_followup(
                result, self.expected_row, self.req.day.isoformat()
            )
        row = self.link.target
        if row and result.get("action") == "keep" and not result.get("foods"):
            self.execution.waiting["targets"] = [
                reference(recorded(self.state, row["day"])[row["row"] - 1])
            ]
        return result


@dataclass(frozen=True, repr=False)
class Submission:
    form: dict
    photos: list[dict]
    mode: str
    day: str
    window: str

    @property
    def images(self):
        return [p["data"] for p in self.photos]

    def local_answer(self, state, features, ctx, aside):
        text = self.form.get("text", "").strip()
        if reply := reference_query(text, state):
            return {"action": "keep", "reply": reply, "foods": []}
        can_summarize = (
            self.form.get("draft") in (None, "", "[]")
            or self.form.get("consult") == "1"
        )
        if "nutrition" in features and can_summarize:
            pending = question_from(aside.workspace) if aside else None
            if pending and pending["field"] == "target":
                pairs = list(stable_rows(pending["refs"], state, ctx))
                if query := independent_total(pairs, text):
                    return breakdown(
                        query, self.day, state["entries"], MEALS, requested=True
                    )
            return breakdown(text, self.day, state["entries"], MEALS) or shortcut(
                text, state, self.day
            )
        return shortcut(text, state, self.day)


def move_receipt(db, owner, state, ctx, submission, execution):
    form, day, window = submission.form, submission.day, submission.window
    photos = submission.photos
    require(
        execution
        and "continuity" in execution.features
        and execution.task.kind == "meal"
        and not execution.task.workspace
        and not photos
        and not form.get("retryPhotoTurn")
        and form.get("consult") != "1"
        and ("routing" not in execution.features or not restriction(form))
    )
    result = relocate(
        ctx,
        state,
        prior_refs(db, owner, window, ctx.saved),
        receipt_id=form["moveReceipt"],
        source=window,
        destination=day,
        text=form["text"].strip(),
    )
    return adapt(result, state, window)


def prepare_meal(
    db, user, store, token, submission: Submission, execution
) -> MealRecognition | dict:
    """Return a verified local answer or an isolated request for the model."""
    form, photos, mode, window = (
        submission.form,
        submission.photos,
        submission.mode,
        submission.window,
    )
    text = form.get("text", "").strip()
    owner = user["owner"]
    state, ctx = snapshot_for(db, user, window)
    features = execution.features if execution else frozenset()
    routing = mode == "meal" and "routing" in features
    if routing:
        execution.context_stats.update(
            routeVersion=1,
            entry="turn",
            relation=execution.relation,
            attached=int(execution.relation != "fresh"),
            hasDraft=int(form.get("draft", "[]") != "[]"),
            hasImages=int(bool(photos)),
            clientRouting=int(form.get("routingClient") == "1"),
            path="shortcut",
            restriction=restriction(form, query=execution.task.kind == "query")
            or "none",
            consultHint=int(form.get("consultHint") == "1"),
        )

    if form.get("moveReceipt"):
        require(mode == "meal")
        return move_receipt(db, owner, state, ctx, submission, execution)
    scoped_media = mode == "meal" and "evidence" in features
    review_enabled = execution is None or execution.media_allowed()
    retry = review_selection(form)
    refused = bool(form.get("retryPhotoTurn") and not retry)
    if routing:
        execution.context_stats.update(
            reviewRequested=int(bool(form.get("retryPhotoTurn"))),
            reviewWithheld=int(refused),
        )
    if retry:
        require(review_enabled, "暂时无法复查原图，可继续使用照片解析文字。", 403)
        require(mode == "meal" and not photos)
        raw = [] if scoped_media else read_images(db, owner, window, retry)
        require(scoped_media or raw, "原照片已失效，请重新上传。", 404)
    else:
        raw = []
    if not photos and not retry:
        aside = execution.aside if routing else None
        if local := submission.local_answer(state, features, ctx, aside):
            return local
    req = meal_request(submission, state)
    if routing and photos and not text and not req.draft and not restriction(form):
        # Older clients may omit the new-meal hint on bare image uploads.
        req = req.model_copy(update={"newMeal": True})
    if mode == "meal" and req.photo_draft:
        # Keep personal food references, never let the ledger or client-echoed
        # chat pre-classify a new image. Duplicates are checked at proposal time.
        ctx = ctx.model_copy(update={"saved": [], "entries": []})
        req = req.model_copy(update={"recent": [], "pendingEdit": None})
    elif execution and execution.task.workspace.get("photoDraft") and not scoped_media:
        # Without the evidence index there is no way to prove that an older
        # receipt belongs to this task. Use the canonical draft instead.
        ctx = ctx.model_copy(update={"saved": []})
        req = req.model_copy(update={"recent": []})
    if routing:
        execution.route = Route.start(req, ctx, form, execution)
    meal = MealRecognition(
        req=req,
        ctx=ctx,
        state=state,
        execution=execution,
        mode=mode,
        form=form,
        retry=retry,
        retry_images=raw,
    )
    enabled = review_enabled and not refused
    if scoped_media and (answer := meal.project_media(db, owner, enabled)):
        return answer
    if answer := meal.local_result(db, user, photos):
        return answer
    return meal


async def recognize(
    store, token, form, photos, factory, mode, emit=lambda _: None, *, execution=None
):
    day = form.get("day") or today()
    window = form.get("windowDay") or (
        max(today(), day) if not form.get("interactive") else today()
    )
    text = form.get("text", "").strip()
    require((text or photos) and len(text) <= 6000)
    span = execution.trace.span if execution else nullcontext
    with span("context"), store.transaction() as db:
        purge(db)
        user = identity(db, token)
        owner = user["owner"]
        submission = Submission(form, photos, mode, day, window)
        if mode == "label":
            require(not form.get("retryPhotoTurn") and not form.get("moveReceipt"))
        else:
            meal = prepare_meal(db, user, store, token, submission, execution)
            if isinstance(meal, dict):
                return meal
        require(factory, "当前未开启模型识别", 503)
        if execution is None:
            reserve(db, user)
    if execution:
        execution.day = day
    model = Metered(execution.wrap(factory()) if execution else factory(), emit)
    try:
        if mode == "label":
            async with asyncio.timeout(20):
                msg = await model.generate(
                    "import",
                    messages(
                        PROMPTS["import"],
                        {"text": text},
                        image_parts(submission.images),
                    ),
                    [],
                    1800,
                )
            return label(json.loads(msg.message.content))
        review = await meal.review(model, span)
        result = meal.finish(await meal.infer(model, span, review))
        if review:
            result["photoText"] = review["观察"]
            if execution:
                execution.context_stats["reviewCompleted"] = 1
        await official_foods(result["foods"], form)
        with store.transaction() as db:
            current = identity(db, token)
            require(current["owner"] == owner, "会话已变化", 401)
            if meal.scoped_media:
                execution.observations.update(observed(text, photos, result))
            stage(db, current, form, result, photos, window, execution=execution)
        return adapt(
            result, meal.state, meal.link.target["day"] if meal.link.target else window
        )
    finally:
        if not execution and model.trace:
            with store.transaction() as db:
                tid = uid()
                db.execute(
                    "INSERT INTO turns(owner,id,nonce,digest,day,window_day,result,status) VALUES(?,?,?,?,?,?,?,?)",
                    (owner, tid, tid, "", day, window, "{}", "answered"),
                )
                meter(db, owner, tid, model.trace)
