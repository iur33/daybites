"""Prepare, verify and commit journal operations under the generic task contract."""

import json
import logging
import sqlite3
from copy import deepcopy

from agent_core.contracts import (
    Decision,
    Envelope,
    Fault,
    Input,
    Output,
    Prepared,
)
from agent_core.state import view

from ..agent.continuity import bind_edit, reference
from ..agent.intent import Sample
from ..agent.pack import PACK, VERSION
from ..agent.turn_plan import restriction
from ..context import MEALS
from ..domain.confirmation import check
from ..domain.draft import pin_origin, visible
from ..domain.journal import uid, uuid, valid_day
from ..domain.nutrition import preview_summary
from ..domain.preview import change_text, day_guards, describe_save, diff
from ..infrastructure.accounts import today
from ..infrastructure.conversation import exchange, store_exchange
from ..infrastructure.ledger import day_limit, simulate, validated_food
from ..infrastructure.rollout import switches
from .draft_merge import merge_drafts, retire_source
from .ledger_commands import apply


def ensure_supported(task):
    if (task.pack, task.pack_version) != (PACK, VERSION):
        raise Fault("unsupported_contract", 409)
    switches(task.policy)


def guard(state, op):
    expected = op.preconditions["days"]
    if not expected or day_guards(state, expected) != expected:
        raise Fault("resource_changed")


def contribution(user, sample):
    if not (sample and user["epoch"] and sample.epoch == user["epoch"]):
        return None
    data = sample.data()
    if not user["wording"]:
        data.update(corrections=[], manualEdits=[])
    return data


def draft_command(user, draft, display, window):
    foods = [validated_food(f) for f in draft.foods]
    display.update(
        operation="save",
        day=draft.day,
        meal=draft.meal,
        foods=foods,
        choices=[item.data() for item in draft.choices],
    )
    if not draft.day:
        return None
    return {
        "kind": "save",
        "status": "recorded",
        "meal": draft.meal,
        "day": day_limit(draft.day, window),
        "handledReferences": True,
        "dishChoices": display["choices"],
        "changes": [{"entryId": None, "food": f} for f in foods],
        "duplicateCheck": "",
        "contribution": contribution(user, draft.sample),
    }


def edit_command(user, edit, display, window):
    day_limit(edit.day, window)
    command = edit.model_dump(mode="json", exclude_none=True, exclude={"requestId"})
    if not user["wording"]:
        command.pop("correctionText", None)
    display.update(operation="edit", day=edit.day, foods=[])
    return command


def prepare(
    user,
    window,
    *,
    draft=None,
    edit=None,
    details=None,
    workspace=None,
    followup="",
    stats=None,
):
    display = deepcopy(details or {})
    private = {}
    if draft:
        cmd = draft_command(user, draft, display, window)
        private["draft"] = visible(display)
        if (workspace or {}).get("photoDraft") or display.get("photoDraft"):
            private["photoDraft"] = display["photoDraft"] = True
            if (workspace or {}).get("photoSeen") or display.get("photoSeen"):
                private["photoSeen"] = display["photoSeen"] = True
        pin_origin(workspace or {}, private["draft"], private, display)
        if sample := contribution(user, draft.sample):
            private["draft"]["sample"] = sample
        if not cmd:
            display.update(reply=display.get("reply") or "请选择用餐日期。")
            return Output(kind="question", display=display, workspace=private)
    else:
        cmd = edit_command(user, edit, display, window)
    state = json.loads(user["data"])
    after, ids, duplicates = simulate(state, cmd)
    rows, days = diff(state, after, ids)
    if any(day > window for day in days):
        raise Fault("invalid_request", 400)
    if edit:
        private["edit"] = cmd
        private.update(bind_edit(state, cmd, rows))
        display["reply"] = "；".join(change_text(pair) for pair in rows)
        if cmd["revision"]["op"] == "replace":
            note = rows[0]["after"].get("note")
            if note:
                display["reply"] += " · " + note
        if details and "可能重复" in details.get("reply", ""):
            display["reply"] += "，可能重复"
        if all(pair["before"] == pair["after"] for pair in rows):
            raise Fault("no_change", 409)
    else:
        display["reply"] = display.get("reply") or "待确认 · " + describe_save(
            [r["after"] for r in rows]
        )
    if followup:
        summary = preview_summary(followup, after["entries"], rows, window, MEALS)
        display["reply"] += "\n" + (
            summary or "未计算后续问题，请说明要汇总的日期、餐次和营养项。"
        )
        if stats is not None:
            stats["summaryCompleted"] = int(summary is not None)
    display.update(rows=rows, affectedDays=days)
    if duplicates:
        display["duplicates"] = duplicates
    return Output(
        kind="proposal",
        workspace=private,
        display=display,
        prepared=Prepared(
            operation=display["operation"],
            command=cmd,
            preconditions={"days": day_guards(state, days)},
            display=display,
        ),
    )


def attach(out, turn):
    display = {**out.display, "exchange": turn}
    op = out.prepared.model_copy(update={"display": display}) if out.prepared else None
    return out.model_copy(update={"display": display, "prepared": op})


def persist(scope, tx, final, out, observations=None):
    if out.prepared:
        guard(json.loads(scope.user(tx.conn)["data"]), out.prepared)
    if turn := out.display.get("exchange"):
        store_exchange(tx, scope.actor.owner, final, turn, observations=observations)


def presented(scope, task_id, display, *, activate):
    """Count an acknowledged revision once, even if it is re-opened on another tab."""
    rt, actor = scope.rt, scope.actor
    receipt = rt.present(actor, task_id, display, activate=activate)
    try:
        # The task may already have advanced. Match the verified revision's
        # event, not the task's current turn. The presentation itself expires
        # earlier than the run. Only keep a bit for the run's normal lifetime.
        with rt.store.transaction() as tx:
            event = tx.read(
                "events", actor.owner, f"{task_id}/{display.expected_version}"
            )
            if event and event["event"] == "proposal":
                run = tx.read("runs", actor.owner, event["turn"])
                if run and run.get("context", {}).get("routeVersion") == 1:
                    tx.conn.execute(
                        "UPDATE agent_runs SET payload=json_set(payload,'$.context.presented',1) "
                        "WHERE owner=? AND key=? AND task=?",
                        (actor.owner, event["turn"], task_id),
                    )
    except sqlite3.Error:
        # Failure to count an already accepted presentation cannot revoke it.
        logging.getLogger(__name__).warning("Presentation counter unavailable")
    return receipt


def manual(scope, intent):
    actor, rt = scope.actor, scope.rt
    window = valid_day(intent.windowDay)
    kind = "edit" if intent.edit else "save"
    item = Input(
        client_turn_id=uuid(intent.clientTurnId),
        conversation_id=window,
        task_id=intent.taskId,
        expected_version=intent.expectedVersion,
        event=Envelope(pack=PACK, version=VERSION, kind=kind, body=intent.data()),
    )
    flags = scope.settings.read()
    proposals = []

    def preflight(tx, task):
        scope.clean(tx)
        ensure_supported(task)
        if (not intent.taskId and not flags.permits(scope.name, kind)) or (
            intent.taskId and task.kind not in (kind, "meal")
        ):
            raise Fault("not_assigned", 403)
        if not flags.v2_commit_enabled:
            raise Fault("commit_disabled", 403)
        if "routing" in switches(task.policy):
            if intent.ask and restriction({"ask": intent.ask}) and intent.edit:
                raise Fault("read_only", 422)
            run = tx.read("runs", actor.owner, task.turn)
            run["context"] = {
                "routeVersion": 1,
                "entry": "shortcut" if intent.ask is not None else "manual",
                "relation": "continue" if intent.taskId else "fresh",
                "attached": int(bool(intent.taskId)),
                "outcome": kind,
            }
            tx.put(
                "runs", actor.owner, task.turn, run, task=task.id, expires=task.expires
            )
        user = scope.user(tx.conn)
        draft, workspace = intent.draft, task.workspace
        if intent.merge:
            draft, workspace = merge_drafts(scope, tx, task, intent.merge)
        elif draft and task.workspace.get("draft"):
            previous = task.workspace["draft"].get("sample")
            if previous and previous.get("epoch") == user["epoch"]:
                # The browser never needs the original sample text after reconnect.
                # Keep its provenance and accept only the current manual corrections.
                saved = Sample.model_validate(previous)
                updates = {"corrected": True}
                if (
                    draft.sample
                    and draft.sample.epoch == saved.epoch
                    and user["wording"]
                ):
                    updates.update(
                        manualEdits=draft.sample.manualEdits,
                        corrections=draft.sample.corrections,
                    )
                draft = draft.model_copy(
                    update={"sample": saved.model_copy(update=updates)}
                )
            else:
                draft = draft.model_copy(update={"sample": None})
        details = {"routingVersion": 1} if "routing" in switches(task.policy) else None
        out = prepare(
            user,
            window,
            draft=draft,
            edit=intent.edit,
            details=details,
            workspace=workspace,
        )
        if intent.ask is not None:
            reply = ("拟修改 · " if intent.edit else "") + out.display["reply"]
            out = attach(
                out, exchange(task, intent.ask, reply, foods=out.display.get("foods"))
            )
        proposals.append(out)

    run = rt.accept(actor, item, policy=flags.v2_policy_version, prepare=preflight)
    if not run.fresh:
        return view(run.task)
    task = rt.start(actor, run.task)
    out = proposals[0]

    def publish(tx, final):
        persist(scope, tx, final, out)
        if intent.merge:
            retire_source(scope, tx, final, intent.merge)

    try:
        return rt.finish(actor, task, out, on_result=publish)
    except Fault as error:
        rt.stop(actor, task, code=error.code)
        raise


def commit(scope, tx, actor, task, op, rid, *, text=None, acknowledge=None):
    # Receipt replay happens in Runtime before this method. The kill switch is
    # checked on real writes only, including proposals prepared before rollback.
    ensure_supported(task)
    if not scope.settings.read().v2_commit_enabled:
        raise Fault("commit_disabled", 403)
    multiple = text is not None and any(
        t["id"] != task.id
        and t["expires"] > scope.rt.clock()
        and t["state"]
        in ("awaiting_confirmation", "waiting_input", "executing", "planning")
        for t in tx.rows("tasks", actor.owner, task.conversation)
    )
    if text is not None and "routing" in switches(task.policy):
        focus = tx.read("conversations", actor.owner, task.conversation)
        if focus and focus.get("buttonOnly"):
            raise Fault("explicit_button")
    check(op, task, text, acknowledge, multiple=multiple, clock_day=today())
    user = scope.user(tx.conn)
    guard(json.loads(user["data"]), op)
    expected = {"save": "save", "edit": "reviseDay"}.get(op.operation)
    if not expected or op.command.get("kind") != expected:
        raise Fault("invalid_operation")
    command = {**op.command, "requestId": uuid(rid)}
    mutation = apply(tx.conn, user, command, strict=True)
    before = json.loads(user["data"])
    rows, days = diff(before, mutation.state, mutation.changed)
    if rows != op.display["rows"] or days != op.display["affectedDays"]:
        raise Fault("resource_changed")
    records = [e for e in mutation.state["entries"] if e["id"] in mutation.changed]
    refs = [reference(row) for row in records]
    reply = (
        "已记入 " + describe_save(records)
        if op.operation == "save"
        else "已确认修改 · " + op.display["reply"]
    )
    turn = exchange(
        task,
        text or ("确认记入" if op.operation == "save" else "确认修改"),
        reply,
        foods=records,
        turn_id=uid(),
    )
    outcome = {
        "operation": op.operation,
        "affectedDays": days,
        "exchange": turn,
        "reply": reply,
    }
    if user["epoch"]:
        tx.put(
            "outbox",
            actor.owner,
            rid,
            {"kind": "publish", "request": rid},
            task=task.id,
            new=True,
        )
    outcome["references"] = refs
    return Decision(outcome=outcome, changed=mutation.changed)


def confirm(scope, task_id, item, text=None, acknowledge=None):
    from ..infrastructure.ledger import guarded_commit

    actor, rt = scope.actor, scope.rt

    def completed(tx, task):
        display = task.result["display"]
        store_exchange(
            tx, actor.owner, task, display["exchange"], refs=display["references"]
        )

    try:
        return rt.confirm(
            actor,
            task_id,
            item,
            lambda *args: guarded_commit(
                lambda: commit(scope, *args, text=text, acknowledge=acknowledge)
            ),
            on_commit=completed,
        )
    except Fault as error:
        if error.code == "resource_changed":
            return rt.conflict(actor, task_id, item)
        raise
