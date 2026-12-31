"""Translate a recognition result into a durable answer, draft or edit proposal."""

import re
from copy import deepcopy
from datetime import date

from agent_core.contracts import Fault, Output

from ..agent.intent import DraftIntent, EditIntent, Sample
from ..agent.utterance import PRICE, draft_destination, stated_meal
from ..context import MEALS, encode
from ..domain.draft import reconcile, visible
from ..domain.draft_evidence import REMOVE
from ..domain.intake import excluded_foods
from ..domain.mentions import referenced_days
from ..infrastructure.conversation import exchange
from ..infrastructure.photo_lookup import review_selection, text_only_reply
from .proposals import attach, prepare


def bind(task, fields, features):
    """Restore canonical food data and the last preview from the server workspace."""
    fields = dict(fields)
    if "continuity" in features or "evidence" in features:
        # A client echo of a receipt or a user-supplied pending edit is not evidence.
        fields.pop("pendingEdit", None)
        fields.pop("recent", None)
    if "continuity" in features:
        prior = task.workspace.get("mealContext")
        if prior:
            raw = fields.get("ask", fields.get("text", ""))
            if not re.search(
                r"今天|今日|今[早晚]|昨天|昨日|昨[早晚]|前天|\d+[月/-]\d+", raw
            ):
                fields.update(day=prior["day"], targetDay=prior["targetDay"])
            if not re.search(
                "早餐|早饭|午饭|午餐(?!肉)|晚饭|晚餐|加餐|早上|中午|晚上|夜宵|宵夜", raw
            ):
                fields["selectedMeal"] = prior["meal"]

    if draft := task.workspace.get("draft"):
        fields["draft"] = encode(draft["foods"])
        fields["draftMeal"] = draft["meal"]
        if draft["day"]:
            fields["draftDay"] = draft["day"]
        else:
            fields.pop("draftDay", None)
    if task.workspace.get("edit"):
        fields["pendingEdit"] = task.workspace.get("summary", "")[:4000]
    return fields


def sample_for(user, fields, photos, task, execution):
    if (
        not user["epoch"]
        or user["epoch"] != fields.get("epoch")
        or fields.get("retryPhotoTurn")
    ):
        return None
    text = fields.get("ask", fields.get("text", ""))
    previous = task.workspace.get("draft", {}).get("sample")
    if previous and previous.get("epoch") == user["epoch"]:
        data = deepcopy(previous)
        data["corrected"] = True
        data["usedModel"] |= bool(execution.number)
        data["hasImages"] |= bool(photos)
        if user["wording"] and text:
            data["corrections"].append(text[:1200])
        return Sample.model_validate(data)
    if len(text) > 800:
        return None
    return Sample(
        epoch=user["epoch"],
        text=text,
        hasImages=bool(photos),
        usedModel=bool(execution.number),
    )


def merge_update(execution, details, bound, ask, links):
    """Convert a model patch to a full draft. A refusal preserves all metadata."""
    # A malformed patch or model-generated clear must not consume the
    # preview. Reissue the same visible draft with a fresh confirmation.
    clear = details.get("action") == "clear"
    try:
        if clear:
            raise ValueError("discard requires user control")
        offered = details.get("foods") or []
        items, missing = reconcile(bound, offered, ask, links)
        if offered or (missing and items != bound["foods"]):
            if len(items) > 20:
                raise ValueError("too many foods")
            details.update(action="update", foods=items)
            execution.context_stats.update(
                patchApplied=int(items != bound["foods"]),
                missingAddition=int(missing),
            )
            if missing:
                details.pop("question", None)
                details["reply"] = (
                    "请核对草稿。未添加无法确认的食物，请补充名称和份量，或直接在草稿中添加。"
                )
            elif REMOVE.search(ask) or excluded_foods(
                ask, [r["name"] for r in bound["foods"]]
            ):
                details["reply"] = (
                    "只更新了可核对的部分，未删除原有菜品。请在草稿里移除不需要的行。"
                )
            elif items == bound["foods"] and not draft_destination(ask):
                details["reply"] = (
                    "这次没有可核对的变化，保留原草稿。可直接点菜名编辑。"
                )
    except ValueError:
        execution.context_stats["patchRejected"] = 1
        if execution.route:
            execution.route.reject("draft_conflict")
        details.update(
            action="update",
            foods=bound["foods"],
            reply=(
                "已保留原草稿。要清空整份，请点「放弃草稿」。"
                if clear
                else "已保留原草稿。请用菜名或第几项说明怎么改，只吃了一部分也可以补充实际吃下的量。"
            ),
        )
        return False
    return True


def meal_output(scope, execution, fields, photos, data):
    task = execution.task
    window = task.conversation
    with scope.store.connection() as db:
        user = scope.user(db)
    ask = fields.get("ask", fields.get("text", ""))
    caption = " · ".join(
        p for p in (f"{len(photos)} 张照片" if photos else "", ask) if p
    )
    details = deepcopy(data)
    if photos and fields.get("newMeal") == "1":
        details["photoDraft"] = True
    if "routing" in execution.features:
        details["routingVersion"] = 1
    revision = details.pop("change", None)
    links = details.pop("draftRows", None)
    bound = task.workspace.get("draft")
    readonly = fields.get("consult") == "1" or bool(
        execution.route and execution.route.readonly
    )
    patch_ok = True
    if bound and not readonly and not execution.resized_draft and not revision:
        patch_ok = merge_update(execution, details, bound, ask, links)
    if execution.aside:
        details["preserveTask"] = True
    if (
        bound
        and execution.end_context
        and execution.route
        and execution.route.plan.stop
    ):
        # Retire only the pending instruction. The user has not discarded
        # this draft, and its old confirmation must not survive the new turn.
        out = prepare(
            user,
            window,
            draft=DraftIntent.model_validate(bound),
            details={
                "action": "update",
                "reply": "已取消这次调整，原草稿保留，账本未变。",
                "routingVersion": 1,
            },
            workspace=task.workspace,
        )
    elif revision and not readonly:
        if user["wording"]:
            revision["correctionText"] = [
                *(task.workspace.get("edit", {}).get("correctionText") or []),
                ask[:1200],
            ]
        edit = EditIntent.model_validate(revision)
        out = prepare(
            user,
            window,
            edit=edit,
            details=details,
            followup=execution.route.plan.followup if execution.route else "",
            stats=execution.context_stats,
        )
        out.workspace["summary"] = out.display["reply"]
    elif details.get("foods") and not readonly:
        if PRICE.search(ask):
            details["reply"] += " 本次只记录餐食，不保存价格。"
        names = {food["name"] for food in details["foods"]}
        meal = (
            bound["meal"]
            if bound
            else fields.get("selectedMeal")
            or stated_meal(ask)
            or fields.get("draftMeal")
            or "lunch"
        )
        if bound and patch_ok and (target := draft_destination(ask)):
            # A whole-draft change applies also to rows omitted by the model.
            # Do not mutate the revision that reset will restore.
            meal = target
            details["foods"] = [{**food, "mealHint": None} for food in details["foods"]]
        day = fields.get("targetDay", fields["day"])
        if bound:
            # A client can infer a different meal or date from a question
            # about the result. Only the edit itself may change these fields.
            clause = execution.route.plan.text if execution.route else ask
            days = referenced_days(clause, date.fromisoformat(window))
            day = days[0].isoformat() if patch_ok and len(days) == 1 else bound["day"]
        draft = DraftIntent(
            day=day,
            meal=meal,
            choices=[c for c in bound["choices"] if c["name"] in names]
            if bound
            else [],
            foods=details["foods"],
            sample=sample_for(user, fields, photos, task, execution),
        )
        out = prepare(
            user,
            window,
            draft=draft,
            details=details,
            workspace=task.workspace,
            followup=execution.route.plan.followup
            if execution.route and patch_ok
            else "",
            stats=execution.context_stats,
        )
    else:
        if readonly:
            details.update(foods=[], action="keep", offers=[])
            details.pop("question", None)
            details.pop("habit", None)
        pending = {} if execution.end_context or readonly else deepcopy(task.workspace)
        pending.update(execution.waiting)
        if details.get("photoDraft") and not readonly:
            pending["photoDraft"] = True
            if details.get("photoSeen"):
                pending["photoSeen"] = True
        if (
            "continuity" in execution.features
            and not readonly
            and not execution.end_context
            and details.get("action") == "keep"
            and (photos or details.get("question") or pending)
        ):
            raw = fields.get("ask", fields.get("text", ""))
            labels = [k for k, label in MEALS.items() if label in raw]
            pending["mealContext"] = {
                "day": fields["day"],
                "targetDay": fields.get("targetDay", fields["day"]),
                "meal": labels[0]
                if len(labels) == 1
                else stated_meal(raw)
                or fields.get("draftMeal")
                or fields.get("selectedMeal", "lunch"),
            }
        more = bool(details.get("question")) or bool(
            pending and details.get("action") == "keep" and not readonly
        )
        if more and (held := pending.get("draft")):
            # A clarification invalidates the old confirmation. Restore the
            # visible draft on reload without exposing its private sample.
            details["heldDraft"] = visible(held)
            if pending.get("photoDraft"):
                details["photoDraft"] = True
                if pending.get("photoSeen"):
                    details["photoSeen"] = True
            if first := pending.get("originalDraft"):
                details["originalDraft"] = visible(first)
        out = Output(
            kind="question" if more else "answer",
            display=details,
            workspace=pending if more else {},
        )
    reply = out.display["reply"]
    if not isinstance(reply, str):
        raise Fault("invalid_candidate", 422)
    if not photos and not review_selection(fields) and out.kind != "proposal":
        reply = text_only_reply(reply, withheld=bool(fields.get("retryPhotoTurn")))
        out.display["reply"] = reply
    if revision and not readonly:
        reply = "拟修改 · " + reply
    turn = exchange(
        task,
        caption,
        reply,
        foods=out.display.get("foods", []),
        photo_text=details.get("photoText"),
        turn_id=details.get("photoTurn"),
        photo_count=len(photos),
    )
    return attach(out, turn)
