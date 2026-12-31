"""Translate a recognition result into a durable answer, draft or edit proposal."""

import re
from copy import deepcopy

from agent_core.contracts import Fault, Output

from ..agent.intent import DraftIntent, EditIntent, Sample
from ..agent.utterance import draft_destination
from ..context import MEALS, encode
from ..domain.draft import preserve_edits, visible
from ..infrastructure.conversation import exchange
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
                "早餐|早饭|午饭|午餐|晚饭|晚餐|加餐|早上|中午|晚上|夜宵", raw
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
    previous = bound if execution.resized_draft else None
    if bound and not readonly and not previous and not revision:
        # A malformed patch or model-generated clear must not consume the
        # preview. Reissue the same visible draft with a fresh confirmation.
        try:
            if details.get("action") == "clear":
                raise ValueError("discard requires user control")
            if details.get("foods"):
                items = preserve_edits(bound, details["foods"], ask, links)
                if len(items) > 20:
                    raise ValueError("too many foods")
                details["foods"] = items
        except ValueError:
            previous = bound
            details.update(
                action="update",
                foods=bound["foods"],
                reply="已保留原草稿。请直接编辑对应菜品，需要清空时点「放弃草稿」。",
            )
    reply = details["reply"]
    if execution.aside:
        details["preserveTask"] = True
    if revision and not readonly:
        if user["wording"]:
            revision["correctionText"] = [
                *(task.workspace.get("edit", {}).get("correctionText") or []),
                ask[:1200],
            ]
        edit = EditIntent.model_validate(revision)
        out = prepare(user, window, edit=edit, details=details)
        out.workspace["summary"] = out.display["reply"]
        reply = "拟修改 · " + out.display["reply"]
    elif details.get("foods") and not readonly:
        names = {food["name"] for food in details["foods"]}
        meal = fields.get("selectedMeal", fields.get("draftMeal", "lunch"))
        if previous:
            meal = previous["meal"]
        elif bound and (target := draft_destination(ask)):
            # A whole-draft change applies also to rows omitted by the model.
            # Do not mutate the revision that reset will restore.
            meal = target
            details["foods"] = [
                {**food, "mealHint": None} for food in details["foods"]
            ]
        draft = DraftIntent(
            day=previous["day"] if previous else fields.get("targetDay", fields["day"]),
            meal=meal,
            choices=[c for c in bound["choices"] if c["name"] in names]
            if bound
            else [],
            foods=details["foods"],
            sample=sample_for(user, fields, photos, task, execution),
        )
        out = prepare(
            user, window, draft=draft, details=details, workspace=task.workspace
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
                else fields.get("draftMeal") or fields.get("selectedMeal", "lunch"),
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
    if not isinstance(reply, str):
        raise Fault("invalid_candidate", 422)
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
