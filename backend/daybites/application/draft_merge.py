"""Join two explicitly selected, versioned previews. Never move a ledger row."""

from agent_core.contracts import Fault, State
from agent_core.state import advance

from ..agent.intent import DraftIntent
from ..domain.draft import visible


def source(scope, tx, task, ref):
    other = scope.rt._task(tx, scope.actor, ref.taskId)
    if other.version != ref.expectedVersion:
        raise Fault("stale_task")
    if (
        other.id == task.id
        or other.conversation != task.conversation
        or (other.pack, other.pack_version) != (task.pack, task.pack_version)
        or other.state not in (State.AWAITING, State.WAITING)
        or not other.workspace.get("draft")
    ):
        raise Fault("invalid_continuation")
    return other


def combine(base, addition):
    meals = {f.get("mealHint") or base["meal"] for f in base["foods"]}
    if len(meals) != 1:
        raise Fault("invalid_continuation")
    if len(base["foods"]) + len(addition["foods"]) > 20:
        raise Fault("invalid_request", 422)
    # Never coalesce by dish name. Two similar portions may be distinct.
    draft = visible(base)
    draft["meal"] = meals.pop()
    for food in visible(addition)["foods"]:
        food.pop("mealHint", None)
        draft["foods"].append(food)
    return draft


def merge_drafts(scope, tx, task, ref):
    current = task.workspace
    if not current.get("photoDraft") or not current.get("draft"):
        raise Fault("invalid_continuation")
    base = source(scope, tx, task, ref).workspace["draft"]
    joined = combine(base, current["draft"])
    original = current.get("originalDraft") or current["draft"]
    # A reset may restore the original recognised items. It cannot drop
    # the user's other draft, or import consent from another task.
    origin = combine(base, original)
    return DraftIntent.model_validate(joined), {"originalDraft": origin}


def retire_source(scope, tx, task, ref):
    # Check the version again in the transaction that publishes the new
    # proposal. On failure neither the merge nor the cancellation commits.
    other = source(scope, tx, task, ref)
    retired = advance(
        other, State.CANCELLED, result={"kind": "cancelled"}, workspace={}
    )
    scope.rt._record(tx, scope.actor, retired, "cancel", other)
