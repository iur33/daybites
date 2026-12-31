"""Version negotiation, form conversion and recovery endpoints. No ledger SQL."""

import asyncio
from datetime import date, timedelta
from hashlib import sha256

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from agent_core.contracts import Cancel, Confirm, Display, Envelope, Fault, Input, State
from runtime_adapters.storage import SQLiteStore

from ..agent.intent import ProposalIntent
from ..agent.pack import PACK, VERSION
from ..application import proposals
from ..application.turns import Turns, recover
from ..infrastructure.outbox import flush
from ..infrastructure.rollout import Settings
from ..infrastructure.session import Scope
from ..lab import digest
from ..model import ModelError
from .journal import LedgerError, uuid, valid_day
from .media import images
from .recognition import recognize
from .storage import today


def classify(error):
    if isinstance(error, Fault):
        return error.code
    if isinstance(error, (HTTPException, LedgerError)):
        return {
            400: "invalid_request",
            401: "authentication_required",
            403: "forbidden",
            404: "photo_expired",
            409: "resource_changed",
            422: "invalid_request",
            429: "quota",
            502: "model_error",
            503: "unavailable",
        }.get(error.status_code, "invalid_request")
    if isinstance(error, (TimeoutError, asyncio.CancelledError)):
        return "deadline"
    if isinstance(error, ModelError):
        return "model_error"
    if isinstance(
        error, (ValidationError, ValueError, KeyError, TypeError, IndexError)
    ):
        return "invalid_request"
    return "internal"


ERRORS = {
    "duplicate_review": (409, "请先核对可能重复的菜品。"),
    "explicit_button": (409, "请选中对应的预览，再点卡片上的确认按钮。"),
    "commit_disabled": (403, "当前暂停提交，已保留预览。"),
    "busy": (429, "有请求正在处理，请稍后再试。"),
    "no_change": (409, "这项记录已经符合要求。"),
    "expired": (410, "预览已过期，请重新核对账本。"),
    "focus_changed": (409, "当前已切换到其他任务，请重新打开这份预览。"),
    "invalid_request": (400, "请核对输入。"),
    "authentication_required": (401, "会话已过期，请重新登录。"),
    "forbidden": (403, "当前操作不可用。"),
    "photo_expired": (404, "原照片已失效，可补发照片。"),
    "resource_changed": (409, "原记录已更新，请重新核对。"),
    "quota": (429, "今日识别次数已用完。"),
    "context_limit": (422, "这轮资料较长，请选择要核对的记录。"),
    "tool_timeout": (504, "复查超时，账本未变。"),
    "budget_exhausted": (429, "本次识别已达到处理上限，请分餐发送。"),
    "unavailable": (503, "暂时无法识别。"),
    "deadline": (504, "本次识别超时，未更改账本。"),
    "model_error": (502, "未收到有效识别结果。"),
    "internal": (500, "处理失败，请稍后重试。"),
    "read_only": (422, "这次查询没有修改账本。"),
    "restarted": (409, "服务已重启，原请求未自动重发。"),
    "not_assigned": (403, "当前账号暂未启用这项功能。"),
    "media_disabled": (403, "原图复查暂不可用。"),
    "missing_task": (404, "找不到这项任务。"),
    "missing_turn": (404, "未找到这条消息。"),
    "presentation_required": (409, "预览已变化，请查看最新版本。"),
    "stale_task": (409, "操作已更新，请刷新当前任务。"),
    "idempotency_conflict": (409, "请求编号已用于其他内容。"),
}


def explain(code):
    return ERRORS.get(code, (409, "当前操作已失效，请重新获取任务。"))


def reviewable(task):
    if task.status in (
        State.RECEIVED,
        State.PLANNING,
        State.EXECUTING,
        State.VERIFYING,
    ):
        return True
    display = task.result.get("display") or {}
    return display.get("operation") in ("save", "edit") or bool(
        display.get("heldDraft")
    )


def supported(req):
    return req.headers.get("x-daybites-runtime") == "2"


def register(app, store, token, factory, source):
    settings = Settings(source)
    SQLiteStore(store.transaction).install()
    recover(store)
    flush(store)

    async def execute(scope, fields, photos, execution):
        return await recognize(
            store,
            scope.token,
            fields,
            photos,
            factory,
            "meal",
            execution.mark,
            execution=execution,
        )

    runs = Turns(execute, classify)

    def scope(req):
        if not supported(req):
            raise Fault("unsupported_contract", 422)
        s = Scope(store, token(req), settings)
        current = req.headers.get("x-daybites-scope")
        if current is not None and current != binding(req, s.actor.owner):
            raise Fault("authentication_required", 401)
        return s

    def payload(s, v):
        body = v.data()
        if stage := runs.progress(s.actor, v.turn):
            body["stage"] = stage
        if v.result.get("kind") == "error":
            body["error"] = explain(v.result["code"])[1]
        return body

    @app.exception_handler(Fault)
    async def fault(req, e):
        return JSONResponse({"error": explain(e.code)[1], "code": e.code}, e.status)

    @app.post("/api/v2/turns")
    async def submit(req: Request):
        s = scope(req)
        async with req.form(max_files=3, max_fields=32) as data:
            photos = await images(data)
            fields = {k: v for k, v in data.items() if isinstance(v, str)}
        day = valid_day(fields.get("windowDay") or today())
        fields["windowDay"] = day
        fields["day"] = valid_day(fields.get("day") or day)
        kind = fields.pop("kind")
        key = uuid(fields.pop("clientTurnId"))
        tid = fields.pop("taskId", None)
        version = fields.pop("expectedVersion", None)
        if tid:
            uuid(tid)
        item = Input(
            client_turn_id=key,
            conversation_id=day,
            task_id=tid,
            expected_version=int(version) if version else None,
            event=Envelope(
                pack=PACK,
                version=VERSION,
                kind=kind,
                body={
                    "fields": fields,
                    "media": [sha256(p["data"].encode()).hexdigest() for p in photos],
                },
            ),
        )
        result, worker = runs.admit(s, item, photos)
        if worker and req.headers.get("prefer") != "respond-async":
            result = await asyncio.shield(worker)
        body = payload(s, result)
        status = 202 if result.status in (State.PLANNING, State.EXECUTING) else 200
        if result.status in (State.FAILED, State.INTERRUPTED):
            status = explain(result.result["code"])[0]
        return JSONResponse(body, status)

    @app.get("/api/v2/turns/{client_id}")
    def by_turn(req: Request, client_id: str):
        s = scope(req)
        return payload(s, s.rt.by_client(s.actor, uuid(client_id)))

    @app.get("/api/v2/tasks")
    def active(req: Request, day: str):
        s = scope(req)
        day = valid_day(day)
        current = date.fromisoformat(day)
        previous = (
            (current - timedelta(days=1)).isoformat() if current > date.min else None
        )
        with s.rt.store.transaction() as tx:
            s.rt.check(tx, s.actor)
            s.clean(tx)
            focus = tx.read("conversations", s.actor.owner, day) or {}
            prior = previous and tx.read("conversations", s.actor.owner, previous)
        # Only advertise that work remains. Loading another day's food, photos or
        # presentation proofs requires explicitly opening that conversation.
        pending = bool(prior) and any(
            reviewable(task) for task in s.rt.active(s.actor, previous)
        )
        return {
            "previousPending": pending,
            "focus": focus.get("task"),
            "tasks": [payload(s, v) for v in s.rt.active(s.actor, day)],
        }

    @app.get("/api/v2/tasks/{task_id}")
    def task(req: Request, task_id: str, after: int | None = None):
        s = scope(req)
        result, events = s.rt.lookup(s.actor, uuid(task_id), after=after)
        return {**payload(s, result), "events": events}

    @app.post("/api/v2/tasks/{task_id}/park")
    async def park(req: Request, task_id: str):
        s = scope(req)
        event = Cancel.model_validate(await req.json())
        result = s.rt.park(
            s.actor, uuid(task_id), event.expected_version, event.request_id
        )
        return payload(s, result)

    @app.post("/api/v2/tasks/{task_id}/cancel")
    async def cancel(req: Request, task_id: str):
        s = scope(req)
        result = s.rt.cancel(
            s.actor, uuid(task_id), Cancel.model_validate(await req.json())
        )
        return payload(s, result)

    @app.post("/api/v2/proposals")
    async def propose(req: Request):
        s = scope(req)
        intent = ProposalIntent.model_validate(await req.json())
        return payload(s, proposals.manual(s, intent))

    @app.post("/api/v2/tasks/{task_id}/presented")
    async def present(req: Request, task_id: str, activate: bool = False):
        s = scope(req)
        receipt = proposals.presented(
            s,
            uuid(task_id),
            Display.model_validate(await req.json()),
            activate=activate,
        )
        return {"presentationId": receipt}

    @app.post("/api/v2/tasks/{task_id}/confirm")
    async def confirm(req: Request, task_id: str):
        s = scope(req)
        body = await req.json()
        text, ack = body.pop("text", None), body.pop("acknowledge", None)
        item = Confirm.model_validate(body)
        result = proposals.confirm(s, uuid(task_id), item, text, ack)
        if result.status == State.COMPLETED:
            await asyncio.to_thread(flush, store)
        body = payload(s, result)
        if result.status == State.CONFLICT:
            return JSONResponse(
                {
                    **body,
                    "code": "resource_changed",
                    "error": explain("resource_changed")[1],
                },
                409,
            )
        return body

    @app.get("/api/v2/receipts/{request_id}")
    def receipt(req: Request, request_id: str):
        s = scope(req)
        return s.rt.receipt(s.actor, uuid(request_id))

    def binding(req, owner):
        return digest("workspace-v2/" + owner + "/" + digest(token(req)))

    def negotiate(req, user):
        if not supported(req):
            return {}
        return {
            "runtime": {
                **settings.read().capabilities(user["name"]),
                "scope": binding(req, user["owner"]),
            }
        }

    return negotiate
