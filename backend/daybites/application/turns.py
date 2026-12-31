"""Admission, execution and recovery for the versioned DayBites contract."""

import asyncio
import logging
from dataclasses import dataclass
from typing import Literal

from agent_core.contracts import Fault, Input, State, Task
from agent_core.state import advance, view
from runtime_adapters.storage import SQLiteStore

from ..agent.pack import read_answer, register
from ..agent.utterance import (
    CANCEL,
    EXPLICIT_RECORD,
    compact,
    recorded_scope,
    restriction,
    separate_meal,
)
from ..infrastructure.provider import Execution
from ..infrastructure.rollout import switches
from .meal import bind, meal_output
from .proposals import persist as persist_result

log = logging.getLogger(__name__)
BUSY = {State.RECEIVED, State.PLANNING, State.EXECUTING, State.VERIFYING}


def recover(store):
    """This deployment has a single ASGI worker. Never repeat an ambiguous paid call."""
    from agent_core.contracts import Principal
    from agent_core.runtime import Runtime

    rt = Runtime(SQLiteStore(store.transaction))
    with rt.store.transaction() as tx:
        tx.purge(rt.clock())
        for row in tx.conn.execute("SELECT owner,payload FROM agent_tasks").fetchall():
            task = Task.model_validate_json(row["payload"])
            if task.state == State.CANCELLED:
                run = tx.read("runs", row["owner"], task.turn)
                if run and not run.get("end"):
                    run.update(status="cancelled", end=rt.clock())
                    tx.put(
                        "runs",
                        row["owner"],
                        task.turn,
                        run,
                        task=task.id,
                        expires=task.expires,
                    )
                    tx.conn.execute(
                        "UPDATE turns SET status='cancelled' WHERE owner=? AND id=?",
                        (row["owner"], task.turn),
                    )
                continue
            if task.state not in BUSY:
                continue
            # Startup has no user session. This transition can only seal an unfinished run.
            actor = Principal(owner=row["owner"], session="restart")

            target = State.INTERRUPTED if task.state != State.RECEIVED else State.FAILED
            rt._record(
                tx,
                actor,
                advance(task, target, result={"kind": "error", "code": "restarted"}),
                "restart",
                task,
            )
            run = tx.read("runs", row["owner"], task.turn)
            if run:
                run.update(status="restarted", end=rt.clock())
                tx.conn.execute(
                    "UPDATE turns SET status='restarted' WHERE owner=? AND id=?",
                    (actor.owner, task.turn),
                )
                tx.put(
                    "runs",
                    actor.owner,
                    task.turn,
                    run,
                    task=task.id,
                    expires=task.expires,
                )


@dataclass(frozen=True, slots=True)
class LinkedTurn:
    """A reference may provide context without superseding the referenced task."""

    item: Input
    relation: Literal["fresh", "continue", "aside", "record", "switch"]
    parent: Task | None = None
    version: int | None = None

    def recheck(self, tx, scope, task):
        if not self.parent:
            return
        current = scope.rt._task(tx, scope.actor, self.parent.id)
        if current.version != self.version or current.version != self.parent.version:
            raise Fault("stale_task")
        if (
            current.conversation != task.conversation
            or current.state
            not in (State.WAITING, State.AWAITING, State.INTERRUPTED, State.CONFLICT)
            or current.kind not in ("meal", "edit", "save")
            or (current.pack, current.pack_version) != (task.pack, task.pack_version)
        ):
            raise Fault("invalid_continuation")

    @property
    def initial(self):
        if self.relation != "record":
            return None
        # The original draft stays on its own task.
        return {
            k: v
            for k, v in self.parent.workspace.items()
            if k in ("editQuestion", "mealContext")
        }


def relation_to(parent, fields):
    if "routing" not in switches(parent.policy):
        return "continue"
    text = compact(fields.get("ask") or fields.get("text", ""))
    if CANCEL.fullmatch(text) and fields.get("consult") != "1":
        return "continue"
    if restriction(fields):
        return "aside"
    workspace = parent.workspace
    question = workspace.get("editQuestion", {})
    if workspace.get("draft") and (
        EXPLICIT_RECORD.search(text)
        or (question.get("field") == "scope" and recorded_scope(text))
    ):
        return "record"
    if fields.get("newMeal") == "1" or (
        separate_meal(text) and (question or not workspace.get("draft"))
    ):
        return "switch"
    return "continue"


def linked_input(scope, item, message):
    if not item.task_id or item.event.kind != "meal":
        return LinkedTurn(item, "fresh")
    rt, actor = scope.rt, scope.actor
    with rt.store.transaction() as tx:
        rt.check(tx, actor)
        parent = rt._task(tx, actor, item.task_id)
    # A selection is a new observation. An unanswered question or a single
    # receipt is never permission to apply a different image to that record.
    separate_photo = message.media and (
        message.fields.get("newMeal") == "1"
        or not (message.fields.get("text") or "").strip()
    )
    relation = "switch" if separate_photo else relation_to(parent, message.fields)
    if relation == "continue":
        return LinkedTurn(item, relation)
    # Keep both identifiers in the idempotency digest. Never send them to the model.
    body = {**item.event.body, "contextTaskRef": [item.task_id, item.expected_version]}
    event = item.event.model_copy(update={"body": body})
    detached = item.model_copy(
        update={"task_id": None, "expected_version": None, "event": event}
    )
    return LinkedTurn(detached, relation, parent, item.expected_version)


def restore_after_aside(tx, scope, execution):
    """Only restore the previous focus if nothing else won the race."""
    parent = execution.aside
    if not parent:
        return
    actor, rt, task = scope.actor, scope.rt, execution.task
    focus = tx.read("conversations", actor.owner, task.conversation)
    current = tx.read("tasks", actor.owner, parent.id)
    if (
        focus
        and focus["task"] == task.id
        and current
        and current["version"] == parent.version
        and parent.expires > rt.clock()
    ):
        # Rotate the presentation generation: the old confirmation proof is stale.
        rt._focus(tx, actor, parent)
        if parent.proposal:
            # "好" may acknowledge the answer to the aside. Require a button
            # until the user explicitly changes focus or creates a new revision.
            fresh = tx.read("conversations", actor.owner, task.conversation)
            fresh["buttonOnly"] = True
            tx.put(
                "conversations",
                actor.owner,
                task.conversation,
                fresh,
                task=parent.id,
                expires=parent.expires,
            )


class Turns:
    def __init__(self, execute, classify):
        self.registry = register()
        self.execute = execute
        self.classify = classify
        self.workers = {}
        self.slots = asyncio.Semaphore(8)

    def admit(self, scope, item, photos):
        message = self.registry.validate(item.event)
        flags = scope.settings.read()
        rt, actor = scope.rt, scope.actor
        if item.event.kind == "query" and (photos or item.task_id):
            raise Fault("read_only", 422)
        link = linked_input(scope, item, message)
        item = link.item

        def prepare(tx, task):
            scope.clean(tx)
            link.recheck(tx, scope, task)
            if not item.task_id and not flags.permits(scope.name, item.event.kind):
                raise Fault("not_assigned", 403)
            if (
                len(self.workers) >= 16
                or sum(owner == actor.owner for owner, _ in self.workers) >= 3
            ):
                raise Fault("busy", 429)
            switches(task.policy)
            if item.event.kind == "meal":
                if not item.task_id and (
                    not {"save", "edit"} <= flags.v2_enabled_kinds
                    or not flags.v2_commit_enabled
                ):
                    raise Fault("not_assigned", 403)
                if task.kind not in ("meal", "edit", "save") or (
                    item.task_id and message.fields.get("newMeal") == "1"
                ):
                    raise Fault("invalid_continuation")

        policy = (
            link.parent.policy
            if link.relation in ("aside", "record")
            else flags.v2_policy_version
        )
        run = rt.accept(
            actor, item, policy=policy, prepare=prepare, initial=link.initial
        )
        if not run.fresh:
            return view(run.task), None
        task = rt.start(actor, run.task)
        execution = Execution(scope, task, switches(task.policy), slots=self.slots)
        execution.relation = link.relation
        if link.relation == "aside":
            execution.aside = link.parent
        worker = asyncio.create_task(self.work(scope, task, message, photos, execution))
        key = (actor.owner, task.turn)
        self.workers[key] = (worker, execution)

        def remove(done):
            self.workers.pop(key, None)
            if not done.cancelled():
                done.exception()

        worker.add_done_callback(remove)
        return view(task), worker

    async def work(self, scope, task, message, photos, execution):
        actor, rt = scope.actor, scope.rt
        try:
            async with asyncio.timeout(execution.budget.remaining()):
                with execution.trace.span("bind"):
                    fields = bind(task, message.fields, execution.features)
                    if execution.aside:
                        fields["consult"] = "1"
                    elif execution.relation in ("record", "switch"):
                        if execution.relation == "switch":
                            fields["newMeal"] = "1"
                        fields["draft"] = "[]"
                        fields.pop("draftMeal", None)
                        fields.pop("draftDay", None)
                with execution.trace.span("execute"):
                    result = await self.execute(scope, fields, photos, execution)
                with execution.trace.span("verify"):
                    out = (
                        await read_answer(result, execution.budget)
                        if task.kind == "query"
                        else meal_output(scope, execution, fields, photos, result)
                    )

            def persist(tx, final):
                with execution.trace.span("persist"):
                    if execution.pending_media:
                        execution.pending_media.persist(tx.conn, scope.user(tx.conn))
                    persist_result(scope, tx, final, out, execution.observations)
                    restore_after_aside(tx, scope, execution)
                if "routing" in execution.features:
                    execution.context_stats["outcome"] = (
                        out.display.get("operation") or out.kind
                    )
                execution.finish(tx, final.state.value)

            return rt.finish(actor, task, out, on_result=persist)
        except (Exception, asyncio.CancelledError) as error:  # noqa: BLE001 - close a detached worker without leaking input
            code = self.classify(error)
            if code == "internal":
                log.error(
                    "DayBites task failure type=%s turn=%s",
                    type(error).__name__,
                    task.turn,
                )
            # Sealing a failed worker needs no live cookie. It can never submit a
            # proposal, reveal data or overwrite a newer generation (including cancel).
            with rt.store.transaction() as tx:
                data = tx.read("tasks", actor.owner, task.id)
                current = Task.model_validate(data) if data else None
                status = code
                if current == task and task.expires > rt.clock() and task.state in BUSY:
                    target = (
                        State.INTERRUPTED
                        if task.workspace
                        and code
                        in {
                            "deadline",
                            "unavailable",
                            "model_error",
                            "context_limit",
                            "budget_exhausted",
                            "restarted",
                            "quota",
                        }
                        else State.FAILED
                    )
                    final = advance(
                        task, target, result={"kind": "error", "code": code}
                    )
                    rt._record(tx, actor, final, "stop", task)
                elif current:
                    status = (
                        "cancelled"
                        if current.state == State.CANCELLED
                        else "superseded"
                    )
                restore_after_aside(tx, scope, execution)
                execution.finish(tx, status)
            # Reading the original task still requires a current, authorized session.
            return rt.lookup(actor, task.id)[0]

    def progress(self, actor, turn):
        running = self.workers.get((actor.owner, turn))
        return running[1].progress if running else None
