"""DayBites HTTP API for the Next.js frontend."""

import asyncio
import base64
import json
import os
import re
import time
from hashlib import sha256
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse

from ..application.ledger_commands import apply, projection
from ..context import encode
from ..database import Sandbox
from ..infrastructure.conversation import feedback_transcript, put_turn
from ..infrastructure.exports import publish
from ..infrastructure.site_model import SiteModel
from ..lab import digest, session
from ..model import ModelError
from ..schema import Turn
from . import site_model, voice
from .compat import login_hash
from .journal import LedgerError, meal, require, summarize_month, uid, uuid, valid_day
from .lookup import local
from .media import collection, images, jpeg
from .recognition import recognize, resume_preview
from .storage import has_valid_admin, identity, info, is_admin, purge, setup, today

COOKIE = "daybites_session"


def token(req):
    return req.cookies.get(COOKIE, "")


def failure(e):
    if isinstance(e, (HTTPException, LedgerError)):
        return e.status_code, e.detail if isinstance(e.detail, dict) else {
            "error": str(e.detail)
        }
    if isinstance(e, TimeoutError):
        return 504, {"error": "识别超时"}
    if isinstance(e, ModelError):
        return 502, {"error": "未收到有效识别结果"}
    return 400, {"error": "请求数据无效，请核对后重试"}


async def stream(task):
    queue = asyncio.Queue()

    async def work():
        try:
            status, result = (
                200,
                await task(lambda value: queue.put_nowait({"stage": value})),
            )
        except Exception as e:  # noqa: BLE001 - an NDJSON stream must always terminate with a status
            status, result = failure(e)
        queue.put_nowait({"status": status, "data": result})

    pending = asyncio.create_task(work())
    try:
        while True:
            event = await queue.get()
            yield encode(event) + "\n"
            if "status" in event:
                break
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)


def create_app(
    store=None,
    model_factory=None,
    *,
    runtime_config=None,
    registration_mode=None,
    official_url=None,
):
    store = store or Sandbox()
    setup(store)
    app = FastAPI(
        title="DayBites · Python API", docs_url=None, redoc_url=None, openapi_url=None
    )
    models = SiteModel(store)
    if model_factory is None:
        model_factory = models
        site_model.register(app, store, token, models)
    voice.register(app, store, token, models)

    def account(db, user):
        result = info(db, user)
        if result["account"]:
            result["account"]["modelProvider"] = models.provider
            result["account"]["voiceProviders"] = models.voice_providers
        return result

    from . import catalog, registration

    catalog.register(app, store, token)

    mode = registration.parse_registration_mode(registration_mode)
    if mode == "approval":
        with store.connection() as db:
            if not has_valid_admin(db):
                registration.LOG.warning(
                    "Registration suspended until a valid administrator is configured"
                )
    registration.register(
        app,
        store,
        token,
        mode=mode,
        official_url=registration.parse_official_url(official_url),
    )
    jobs = {}
    origin = os.getenv("DAYBITES_PUBLIC_ORIGIN", "").rstrip("/")

    @app.middleware("http")
    async def protect(req, call_next):
        if (
            req.url.path.startswith("/api/")
            and req.url.path not in ("/api/session", "/api/android")
            and re.search(
                r"(?:^|\s)DayBitesAndroid/1\.0\.0-beta[123](?:\s|$)",
                req.headers.get("user-agent", ""),
            )
        ):
            return JSONResponse(
                {"error": "请先升级到食迹 Beta 4。"},
                426,
                headers={"Cache-Control": "private, no-store"},
            )
        if req.method not in ("GET", "HEAD"):
            if (
                origin
                and req.headers.get("transfer-encoding")
                and "content-length" not in req.headers
            ):
                chunks = bytearray()
                async for chunk in req.stream():
                    if len(chunks) + len(chunk) > 10000000:
                        return JSONResponse({"error": "请求过大"}, 413)
                    chunks.extend(chunk)
                req._body = bytes(chunks)
            if (
                (origin and req.headers.get("origin") != origin)
                or req.headers.get("sec-fetch-site") == "cross-site"
                or req.headers.get("origin", str(req.base_url).rstrip("/"))
                != (origin or str(req.base_url).rstrip("/"))
            ):
                return JSONResponse({"error": "请求来源无效"}, 403)
            if (
                not req.headers.get("content-length", "0").isdigit()
                or int(req.headers.get("content-length", 0)) > 10000000
            ):
                return JSONResponse({"error": "请求过大"}, 413)
        response = await call_next(req)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-DayBites-API"] = "python"
        return response

    async def handler(req, e):
        status, data = failure(e)
        return JSONResponse(data, status)

    for exc in (
        HTTPException,
        RequestValidationError,
        ModelError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        IndexError,
        StopIteration,
        TimeoutError,
        OverflowError,
    ):
        app.add_exception_handler(exc, handler)

    negotiate = None
    if runtime_config is not None:
        from .runtime_api import register

        negotiate = register(app, store, token, model_factory, runtime_config)

    @app.get("/health")
    def health():
        return {"mode": "local-python", "model": bool(model_factory)}

    @app.get("/api/session")
    def current(req: Request):
        with store.transaction() as db:
            return account(db, identity(db, token(req), False))

    @app.post("/api/session")
    async def login(req: Request, response: Response):
        code = (await req.json())["code"].strip()
        require(0 < len(code) <= 128)
        with store.transaction() as db:
            purge(db)
            db.execute("DELETE FROM attempts WHERE at<?", (time.time() - 900,))
            require(
                db.execute("SELECT count(*) FROM attempts").fetchone()[0] < 30,
                "请稍后再试",
                429,
            )
            user = db.execute(
                "SELECT owner FROM accounts JOIN profiles USING(owner) WHERE login_hash=?",
                (login_hash(code),),
            ).fetchone()
            if not user:
                registration.check_status(db, login_hash(code))
                db.execute("INSERT INTO attempts VALUES(?)", (time.time(),))
                return JSONResponse({"error": "登录码或邀请码无效"}, 401)
            registration.check_active(db, user["owner"])
            value = session(db, user["owner"], lifetime=2592000)["token"]
            response.set_cookie(
                COOKIE,
                value,
                max_age=2592000,
                httponly=True,
                samesite="strict",
                secure=origin.startswith("https://") or req.url.scheme == "https",
            )
            return account(db, identity(db, value))

    @app.delete("/api/session")
    def logout(req: Request, response: Response):
        with store.transaction() as db:
            db.execute("DELETE FROM sessions WHERE digest=?", (digest(token(req)),))
        response.delete_cookie(
            COOKIE,
            secure=origin.startswith("https://"),
            httponly=True,
            samesite="strict",
        )
        return {"account": None}

    @app.get("/api/ledger")
    @app.post("/api/ledger")
    async def ledger(req: Request, day: str | None = None):
        d = valid_day(day or today())
        m = await req.json() if req.method == "POST" else None
        with store.transaction() as db:
            p = identity(db, token(req))
            state = (
                apply(db, p, m).state if req.method == "POST" else json.loads(p["data"])
            )
            result = projection(state, d, p, model_factory, models.provider)

        if m and p["epoch"]:
            publish(store)
        if negotiate and "nutrition" in negotiate(req, p).get("runtime", {}).get(
            "features", ()
        ):
            from ..domain.nutrition import daily

            result["metrics"] = daily(result["entries"])
        return result

    @app.get("/api/history")
    def history(req: Request, month: str):
        valid_day(month + "-01")
        with store.connection() as db:
            s = json.loads(identity(db, token(req))["data"])
        return summarize_month(month, s["entries"])

    @app.post("/api/contribution")
    async def consent(req: Request):
        body = await req.json()
        share = body["enabled"]
        require(type(share) is bool)
        wording = share and body.get("wording") is True
        with store.transaction() as db:
            p = identity(db, token(req))
            owner = p["owner"]
            epoch = (p["epoch"] or uid()) if share else None
            db.execute(
                "UPDATE accounts SET epoch=?,wording=? WHERE owner=?",
                (epoch, wording, owner),
            )
            if not share:
                db.execute("DELETE FROM contributions WHERE owner=?", (owner,))
                db.execute("DELETE FROM staging WHERE owner=?", (owner,))
                db.execute("DELETE FROM sample_images WHERE owner=?", (owner,))
            elif not wording:
                for r in db.execute(
                    "SELECT * FROM contributions WHERE owner=?", (owner,)
                ).fetchall():
                    obj = json.loads(r["payload"])
                    obj.update(original=None, corrections=[], manual=[])
                    db.execute(
                        "UPDATE contributions SET payload=? WHERE id=?",
                        (encode(obj), r["id"]),
                    )
        publish(store)
        return {"enabled": share}

    @app.get("/api/dataset")
    @app.post("/api/dataset")
    async def dataset(req: Request):
        args = dict(req.query_params) if req.method == "GET" else await req.json()
        with store.transaction() as db:
            require(
                is_admin(db, identity(db, token(req))["owner"]), "仅管理员可查看", 403
            )
            if req.method == "GET":
                require(args.get("id") and "index" in args and "op" not in args)
            elif args.get("id"):
                require(args.get("op") == "review")
            return collection(db, args)

    @app.get("/api/chat-day")
    @app.post("/api/chat-day")
    async def chat(req: Request, day: str | None = None):
        t = Turn.model_validate(await req.json()) if req.method == "POST" else None
        with store.transaction() as db:
            user = identity(db, token(req))
            owner = user["owner"]
            purge(db)
            if t:
                put_turn(db, owner, t, ignore=True)
                return {"ok": True}
            rows = db.execute(
                """SELECT c.payload,(SELECT COUNT(*) FROM media m WHERE m.owner=c.owner AND m.id=c.id AND m.day=c.day) AS n FROM chat c WHERE owner=? AND day=? ORDER BY rowid""",
                (owner, valid_day(day)),
            )
            letter = db.execute(
                "SELECT id,payload FROM letters WHERE owner=? AND expires>?",
                (owner, int(time.time())),
            ).fetchone()
            turns = [
                {**json.loads(row[0]), **({"photoCount": row[1]} if row[1] else {})}
                for row in rows
            ]
            response = {"turns": turns}
            if negotiate:
                response.update(negotiate(req, user))
            if letter:
                response["letter"] = {
                    **json.loads(letter["payload"]),
                    "id": letter["id"],
                }
            if (
                day == today()
                and turns
                and (resume := resume_preview(turns, json.loads(user["data"]), day))
            ):
                response["resume"] = resume
            return response

    @app.get("/api/chat-day/photo")
    def photo(req: Request, day: str, id: str, index: int):
        with store.transaction() as db:
            purge(db)
            row = db.execute(
                "SELECT jpeg FROM media WHERE owner=? AND day=? AND id=? AND position=?",
                (identity(db, token(req))["owner"], valid_day(day), uuid(id), index),
            ).fetchone()
            return jpeg(row[0] if row else None)

    @app.post("/api/feedback")
    async def feedback(req: Request):
        with store.connection() as db:
            owner = identity(db, token(req))["owner"]
        async with req.form(max_files=3, max_fields=6) as form:
            tid = uuid(form["id"])
            transcript = "turnIds" in form or "day" in form
            if transcript:
                require(
                    set(form) == {"id", "day", "turnIds"}
                    and len(form.multi_items()) == 3
                )
                photos = []
            else:
                photos = await images(form)
                text = form.get("text", "").strip()
                require(len(text) <= 2000 and (text or photos))
            with store.transaction() as db:
                if transcript:
                    if db.execute(
                        "SELECT 1 FROM feedback WHERE owner=? AND id=?", (owner, tid)
                    ).fetchone():
                        return {"ok": True}
                    text = feedback_transcript(db, owner, form["day"], form["turnIds"])
                if db.execute(
                    "INSERT OR IGNORE INTO feedback VALUES(?,?,?)", (owner, tid, text)
                ).rowcount:
                    for i, p in enumerate(photos):
                        db.execute(
                            "INSERT INTO feedback_images VALUES(?,?,?,?)",
                            (owner, tid, i, base64.b64decode(p["data"])),
                        )
        return {"ok": True}

    @app.get("/api/android")
    def android(req: Request, download: str | None = None):
        with store.connection() as db:
            identity(db, token(req))
        folder = Path(
            os.getenv("DAYBITES_ANDROID_DIR", store.path.parent / "android-release")
        )
        try:
            meta = json.loads((folder / "current.json").read_text(encoding="utf-8"))
            sha = meta["sha256"]
            version = meta["versionName"]
            require(
                re.fullmatch("[a-f0-9]{64}", sha)
                and re.fullmatch("[a-zA-Z0-9.-]{1,40}", version)
                and 0 < meta["bytes"] <= 33554432
                and meta["versionCode"] > 0
                and len(meta["notes"]) <= 500,
                status=503,
            )
            if download is None:
                return meta
            require(download in ("latest", sha), "版本已变更", 409)
            data = (folder / (sha + ".apk")).read_bytes()
            require(
                len(data) == meta["bytes"] and sha256(data).hexdigest() == sha,
                status=503,
            )
            return Response(
                data,
                media_type="application/vnd.android.package-archive",
                headers={
                    "Content-Disposition": f'attachment; filename="DayBites-{version}.apk"'
                },
            )
        except (OSError, KeyError, ValueError):
            raise HTTPException(503, "暂无安装包") from None

    @app.get("/api/analyze")
    async def poll(req: Request):
        with store.connection() as db:
            owner = identity(db, token(req))["owner"]
        job = req.headers.get("x-daybites-job")
        require(job in jobs and jobs[job][0] == owner, "分析已过期", 404)
        task = jobs[job][1]
        if not task.done():
            return JSONResponse({"jobId": job}, 202)
        return task.result()

    @app.post("/api/lab")
    @app.post("/api/lab/import")
    @app.post("/api/analyze")
    async def analyze(req: Request):
        with store.connection() as db:
            owner = identity(db, token(req))["owner"]
        legacy = req.url.path == "/api/analyze"
        async with req.form(max_files=6, max_fields=30) as fields:
            photos = await images(
                fields, "photos" if legacy else "photo", 6 if legacy else 3
            )
            form = {k: v for k, v in fields.items() if isinstance(v, str)}
        if legacy:
            require(len(form["text"]) <= 2000)
        mode = (
            "label"
            if req.url.path.endswith("import")
            else form.get("mode", "meal")
            if legacy
            else "meal"
        )
        if legacy and mode != "label":
            require(mode in ("trial", "record", "amend"))
            meal(form["meal"])
            valid_day(form["day"])

        async def execute(emit):
            if legacy and mode != "label":
                with store.connection() as db:
                    state = json.loads(identity(db, token(req))["data"])
                if not photos and not json.loads(form.get("conversation", "[]")):
                    quick = local(form, state)
                    if quick:
                        return quick
            value = await recognize(
                store, token(req), form, photos, model_factory, mode, emit
            )
            if not legacy or mode == "label":
                return value
            changes = [{"entryId": None, "food": f} for f in value["foods"]]
            if form.get("queryOnly") == "true" or not changes:
                proposal = {"kind": "answer", "text": value["reply"]}
            elif mode == "amend":
                selected = set()
                for change in changes:
                    targets = [
                        e
                        for e in state["entries"]
                        if e["day"] == form["day"]
                        and e["meal"] == form["meal"]
                        and e["status"] == "recorded"
                        and e["name"] == change["food"]["name"]
                    ]
                    if len(targets) != 1 or targets[0]["id"] in selected:
                        return {
                            "meal": form["meal"],
                            "proposal": {
                                "kind": "clarify",
                                "question": "请指定需要修改的原菜品和份量。",
                            },
                        }
                    change["entryId"] = targets[0]["id"]
                    selected.add(change["entryId"])
                proposal = {"kind": "save", "changes": changes, "status": "recorded"}
            else:
                proposal = {
                    "kind": "save",
                    "changes": changes,
                    "status": "trial" if mode == "trial" else "recorded",
                }
            return {"proposal": proposal, "meal": form["meal"]}

        # Old clients signaled polling with a provider tag. Neither header
        # chooses the model or changes the configured request destination.
        if legacy and (
            "respond-async" in {
                value.strip().lower() for value in req.headers.get("prefer", "").split(",")
            }
            or req.headers.get("x-daybites-provider") == "a6"
        ):
            pending = [v for v in jobs.values() if not v[1].done()]
            require(
                len(pending) < 16 and sum(v[0] == owner for v in pending) < 3,
                status=429,
            )
            job = uid()
            task = asyncio.create_task(execute(lambda _: None))
            jobs[job] = (owner, task)
            loop = asyncio.get_running_loop()

            def finished(t):
                if not t.cancelled():
                    t.exception()
                loop.call_later(120, jobs.pop, job, None)

            task.add_done_callback(finished)
            return JSONResponse({"jobId": job}, 202)
        if req.headers.get("x-meal-progress") == "1":
            return StreamingResponse(
                stream(execute),
                media_type="application/x-ndjson",
                headers={"X-Accel-Buffering": "no"},
            )
        return await execute(lambda _: None)

    return app
