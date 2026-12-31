import json
import time
from hashlib import sha256
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from test_agent import DAY, FOOD, answer, call
from test_phase2 import LABEL, OK, step

from daybites.database import Sandbox
from daybites.model import Replay, Response
from daybites.web.app import create_app
from daybites.web.journal import uid
from daybites.web.storage import provision

SESSION = "/api/session"
LEDGER = "/api/ledger?day=" + DAY
DATA = "/api/dataset"
LAB = "/api/lab"
CHAT = "/api/chat-day"


@pytest.fixture
def web(tmp_path):
    store = Sandbox(tmp_path)
    code = provision(store, "test")
    admin = provision(store, "本人", admin=True)
    queue = []

    def factory():
        return Replay([Response.model_validate(x) for x in queue.pop(0)])

    app = create_app(store, factory)
    with TestClient(app) as c, TestClient(app) as a:
        for client, secret in [(c, code), (a, admin)]:
            assert client.get(SESSION).json() == {"account": None}
            client.post(SESSION, json={"code": secret}).raise_for_status()
        yield c, a, queue, store


def photo():
    buf = BytesIO()
    im = Image.new("RGB", (8, 9), "green")
    im.save(buf, format="JPEG", comment=b"private metadata")
    return ("photo", ("x.jpg", buf.getvalue(), "image/jpeg"))


def form(**kwargs):
    return {
        "text": "午餐米饭",
        "day": DAY,
        "windowDay": DAY,
        "draft": "[]",
        "interactive": "1",
        **kwargs,
    }


def write(c, kind, **params):
    return (
        c.post(LEDGER, json={"kind": kind, "requestId": uid(), **params})
        .raise_for_status()
        .json()
    )


def item(name="米饭", **extra):
    return {
        "name": name,
        "amount": 100,
        "unit": "g",
        "category": "food",
        "weight": "cooked",
        "note": "",
        "source": "manual",
        "explicitAmount": True,
        "nutrition": {"kcal": 110, "carbs": 25, "fat": 0, "protein": 2},
        **extra,
    }


def save(*foods, **kwargs):
    return {
        "kind": "save",
        "changes": [{"entryId": None, "food": f} for f in foods],
        "day": DAY,
        "meal": "lunch",
        "status": "recorded",
        "requestId": uid(),
        **kwargs,
    }


def test_routes(web):
    c, _, _, _ = web
    expected = {
        ("/api/applications", "POST"),
        ("/api/registration", "GET"),
        ("/api/members", "GET"),
        ("/api/members", "POST"),
        ("/api/analyze", "GET"),
        ("/api/analyze", "POST"),
        ("/api/android", "GET"),
        ("/api/chat-day", "GET"),
        ("/api/chat-day", "POST"),
        ("/api/chat-day/photo", "GET"),
        ("/api/contribution", "POST"),
        ("/api/dataset", "GET"),
        ("/api/dataset", "POST"),
        ("/api/feedback", "POST"),
        ("/api/food-catalog", "POST"),
        ("/api/history", "GET"),
        ("/api/lab", "POST"),
        ("/api/lab/import", "POST"),
        ("/api/ledger", "GET"),
        ("/api/ledger", "POST"),
        ("/api/session", "DELETE"),
        ("/api/session", "GET"),
        ("/api/session", "POST"),
        ("/api/voice/transcribe", "POST"),
    }
    actual = {
        (r.path, m)
        for r in c.app.routes
        if r.path.startswith("/api/")
        for m in r.methods
    }
    assert actual == expected


def test_access(web):
    c, a, _, _ = web
    assert c.post(DATA, json={}).status_code == 403
    assert (
        c.post(LEDGER, json={}, headers={"Origin": "https://wrong.example"}).status_code
        == 403
    )
    c_account = c.get(SESSION).json()["account"]
    a_account = a.get(SESSION).json()["account"]
    assert "users" not in c_account["quota"]["tokens"]
    assert c_account["capabilities"] == {
        "members": False,
        "dataset": False,
        "siteUsage": False,
    }
    assert len(a_account["quota"]["tokens"]["users"]) == 2
    assert a_account["capabilities"] == {
        "members": True,
        "dataset": True,
        "siteUsage": True,
    }
    c.delete(SESSION)
    assert c.get(LEDGER).status_code == 401
    assert c.post(SESSION, json={"code": "bad"}).status_code == 401


def test_journal(web):
    c, a, _, _ = web
    req = save(item(), item("面包", mealHint="dinner"))
    for _ in range(2):
        rows = c.post(LEDGER, json=req).raise_for_status().json()["entries"]
        assert [x["meal"] for x in rows] == ["lunch", "dinner"]
    assert not a.get(LEDGER).json()["entries"]
    assert c.get("/api/history?month=" + DAY[:7]).json()["days"][DAY]["kcal"] == 220
    dup = {**save(item("白米饭")), "duplicateCheck": ""}
    warning = c.post(LEDGER, json=dup)
    assert warning.status_code == 409
    c.post(
        LEDGER, json={**dup, "duplicateCheck": warning.json()["token"]}
    ).raise_for_status()
    ids = [e["id"] for e in c.get(LEDGER).json()["entries"] if e["meal"] == "lunch"]
    rows = write(c, "deleteMeal", day=DAY, meal="lunch", entryIds=ids)["entries"]
    assert len(rows) == 1
    write(c, "delete", entryId=rows[0]["id"])
    write(c, "skip", day=DAY, meal="lunch", skipped=True)
    rows = c.post(LEDGER, json=save(item(), item("鸡蛋"), status="trial")).json()[
        "entries"
    ]
    assert c.get("/api/history?month=" + DAY[:7]).json()["days"] == {}
    result = write(c, "confirm", entryId=rows[0]["id"])
    assert (
        all(x["status"] == "recorded" for x in result["entries"])
        and not result["skipped"]
    )


def test_goals_and_memory(web):
    c, _, _, _ = web
    write(c, "goals", goals=item()["nutrition"])
    write(c, "estimateSettings", settings={"kcal": 75, "protein": 25})
    write(c, "habit", text="不喝汤", remove=False)
    write(c, "measure", value={"name": "米糊", "scoops": 3, "grams": 50}, remove=False)
    c.post(
        LEDGER, json=save(item(), dishChoices=[{"name": "米饭", "fix": True}])
    ).raise_for_status()
    v = write(c, "dish", name="米饭", op="rename", newName="白米饭")
    assert v["dishes"][0]["name"] == "白米饭" and v["estimateSettings"]["protein"] == 25
    assert v["habits"] and v["measures"] and v["goals"]["kcal"] == 110
    write(c, "dish", name="白米饭", op="forget")
    write(c, "habit", text="不喝汤", remove=True)


def test_chat_and_dataset(web, tmp_path):
    c, a, q, store = web
    store.export = tmp_path / "export"
    c.post(
        "/api/contribution", json={"enabled": True, "wording": True}
    ).raise_for_status()
    epoch = c.get(LEDGER).json()["contributionEpoch"]
    groups = [
        {
            "photos": [{"n": 1, "role": "before"}, {"n": 2, "role": "after"}],
            "items": [1],
        },
        {"photos": [{"n": 3, "role": "single"}], "items": [2]},
    ]
    q.append(
        [
            answer(
                [{**FOOD, "explicitAmount": True}, {**FOOD, "name": "面包"}],
                safePhotos=True,
                photoGroups=groups,
            ),
            OK,
        ]
    )
    res = (
        c.post(LAB, data=form(epoch=epoch, chatPhotos="1"), files=[photo()] * 3)
        .raise_for_status()
        .json()
    )
    tid = res["photoTurn"]
    c.post(
        CHAT, json={"day": DAY, "id": tid, "ask": "米饭", "answer": "请确认"}
    ).raise_for_status()
    assert c.get(CHAT + "?day=" + DAY).json()["turns"][0]["photoCount"] == 3
    url = CHAT + "/photo?day=" + DAY + "&id=" + tid + "&index=0"
    assert b"private metadata" not in c.get(url).raise_for_status().content
    assert a.get(url).status_code == 404
    req = save(
        *res["foods"],
        contribution={
            "epoch": epoch,
            "text": "米饭",
            "hasImages": True,
            "corrected": False,
            "usedModel": True,
        },
    )
    c.post(LEDGER, json=req).raise_for_status()
    assert len(list(store.export.rglob("*.jpg"))) == 3
    assert len(list(store.export.rglob("*.jsonl"))) == 1
    page = a.post(DATA, json={}).raise_for_status().json()
    assert (page["total"], page["imageCount"], page["foodCount"]) == (2, 3, 2)
    row = a.post(DATA, json={"kind": "pair"}).json()["rows"][0]
    refs = {"id": row["id"], "version": row["version"]}
    review = {"op": "review", **refs, "previous": "pending", "state": "approved"}
    a.post(DATA, json=review).raise_for_status()
    assert a.post(DATA, json=review).status_code == 409
    assert (
        a.get(DATA, params={**refs, "index": 0})
        .raise_for_status()
        .headers["content-type"]
        == "image/jpeg"
    )
    c.post("/api/contribution", json={"enabled": False}).raise_for_status()
    assert not list(store.export.rglob("*.jpg")) and not list(
        store.export.rglob("*.jsonl")
    )
    assert a.get(DATA, params={**refs, "index": 0}).status_code == 409
    assert a.post(DATA, json={}).json()["total"] == 0
    with store.transaction() as db:
        db.execute("UPDATE media SET expires=0")
    assert c.get(url).status_code == 404


def test_import_and_progress(web):
    c, _, q, _ = web
    q.append([step("import", **LABEL)])
    p = c.post(LAB + "/import", data={"text": "营养表"}).raise_for_status().json()
    assert p["basis"]["nutrition"]["kcal"] == 100
    v = write(c, "remember", products=[p])
    write(c, "forget", productId=v["products"][0]["id"])
    q.append([{**answer(), "usage": {"prompt_tokens": 100, "completion_tokens": 50}}])
    res = c.post(LAB, data=form(), headers={"x-meal-progress": "1"})
    stages = [json.loads(x) for x in res.text.splitlines()]
    assert stages[0]["stage"] == "meal" and stages[-1]["status"] == 200
    c.post(LEDGER, json=save(*stages[-1]["data"]["foods"])).raise_for_status()
    q.append(
        [answer([], action="revise", rows=[1], revision={"op": "grams", "amount": 50})]
    )
    change = c.post(LAB, data=form(text="午餐米饭改成50克")).json()["change"]
    assert (
        c.post(LEDGER, json=change).raise_for_status().json()["entries"][0]["amount"]
        == 50
    )
    quota = c.get(SESSION).json()["account"]["quota"]
    assert quota["used"] == 3 and quota["tokens"]["self"]["total"] == 150


def test_feedback_and_release(web):
    c, _, _, store = web
    c.post(
        "/api/feedback", data={"id": uid(), "text": "测试"}, files=[photo()]
    ).raise_for_status()
    path = store.path.parent / "android-release"
    path.mkdir()
    data = b"fixture"
    sha = sha256(data).hexdigest()
    (path / "current.json").write_text(
        json.dumps(
            {
                "sha256": sha,
                "versionName": "test",
                "versionCode": 1,
                "bytes": len(data),
                "notes": "",
            }
        )
    )
    (path / (sha + ".apk")).write_bytes(data)
    assert c.get("/api/android?download=latest").content == data
    assert c.get("/api/android?download=stale").status_code == 409


@pytest.mark.parametrize("headers", [
    {"Prefer": "respond-async"},
    {"Prefer": "wait=10, respond-async"},
    {"x-daybites-provider": "a6"},
])
def test_analysis_polling_is_independent_of_provider(web, headers):
    c, a, q, _ = web
    q.append([answer()])
    res = c.post(
        "/api/analyze",
        headers=headers,
        data=form(meal="lunch", mode="record"),
    )
    assert res.status_code == 202
    h = {"x-daybites-job": res.json()["jobId"]}
    assert a.get("/api/analyze", headers=h).status_code == 404
    for _ in range(20):
        result = c.get("/api/analyze", headers=h)
        if result.status_code != 202:
            break
        time.sleep(0.01)
    assert result.json()["proposal"]["kind"] == "save"


def test_shortcuts_and_duplicate_selection(web):
    c, _, _, _ = web

    def proposal(text):
        return (
            c.post("/api/analyze", data=form(text=text, mode="record", meal="lunch"))
            .raise_for_status()
            .json()["proposal"]
        )

    assert proposal("米饭100g")["changes"][0]["food"]["nutrition"]["kcal"] == 150
    assert proposal("一杯白水")["changes"][0]["food"]["nutrition"]["kcal"] == 0
    c.post(LEDGER, json=save(item(), item(mealHint="dinner"))).raise_for_status()
    assert proposal("米饭改成110g")["kind"] == "select"
    assert proposal("午餐米饭改成110g")["changes"][0]["food"]["amount"] == 110
    assert c.get(SESSION).json()["account"]["quota"]["used"] == 0


def test_quota_and_rollback(web):
    c, _, q, store = web
    with store.transaction() as db:
        db.execute("UPDATE profiles SET daily=1")
    q.append([answer()])
    c.post(LAB, data=form()).raise_for_status()
    assert c.post(LAB, data=form()).status_code == 429
    assert c.post(LAB, data=form(text="今天吃了多少？")).status_code == 200
    invalid = save(item(), item("面条", amount=-3))
    assert c.post(LEDGER, json=invalid).status_code == 400
    assert not c.get(LEDGER).json()["entries"]


def test_import_fixture(web):
    c, _, _, store = web
    c.post(LEDGER, json=save(item())).raise_for_status()
    exported = c.get(LEDGER).json()
    code = provision(store, "import", ledger=exported)
    c.post(SESSION, json={"code": code}).raise_for_status()
    assert c.get(LEDGER).json()["entries"] == exported["entries"]


def test_official_mock():
    import asyncio

    import httpx

    from daybites.web.lookup import MENU, official

    def handle(req):
        assert req.url.host == "www.mcdonalds.com.cn"
        if req.url.path == MENU:
            return httpx.Response(
                200, text='<a href="/product/test"><span class="name">巨无霸</span></a>'
            )
        assert req.url.path == "/product/test"
        table = "".join(
            f"<span>{key}</span><strong>{n}<i>{unit}</i></strong>"
            for key, n, unit in [
                ("能量", 2092, "千焦"),
                ("碳水化合物", 50, "克"),
                ("蛋白质", 20, "克"),
                ("脂肪", 24, "克"),
            ]
        )
        return httpx.Response(
            200,
            text='<h3>巨无霸</h3><div class="classified-table">营养成分<li>1个</li><tbody>'
            + table
            + "</tbody>",
        )

    ref = asyncio.run(official("巨无霸", httpx.MockTransport(handle)))
    assert ref["basis"]["nutrition"]["kcal"] == 500


def test_text_sample_updates(web):
    c, a, _, _ = web
    c.post(
        "/api/contribution", json={"enabled": True, "wording": True}
    ).raise_for_status()
    epoch = c.get(LEDGER).json()["contributionEpoch"]
    payload = {
        "text": "午饭",
        "corrections": ["改成一百克"],
        "hasImages": False,
        "epoch": epoch,
        "corrected": True,
    }
    saved = c.post(LEDGER, json=save(item(), item("面条"), contribution=payload)).json()
    write(c, "delete", entryId=saved["entries"][0]["id"])
    row = a.post(DATA, json={"kind": "text"}).json()["rows"][0]
    assert row["original"] == "午饭" and row["final"] == "面条"
    c.post(
        "/api/contribution", json={"enabled": True, "wording": False}
    ).raise_for_status()
    row = a.post(DATA, json={}).json()["rows"][0]
    assert row["original"] is None and not row["corrections"]


def test_photo_counts(web):
    c, _, q, _ = web
    q.append([answer()])
    files = [("photos", photo()[1]) for _ in range(6)]
    result = c.post("/api/analyze", data=form(mode="record", meal="lunch"), files=files)
    assert result.raise_for_status().json()["proposal"]["kind"] == "save"
    assert (
        c.post(LAB, data=form(), files=[photo() for _ in range(4)]).status_code == 413
    )


def test_legacy_envelope_and_baseline(web):
    from fastapi import HTTPException

    c, _, queue, store = web
    c.post(LEDGER, json=save(item())).raise_for_status()
    state = c.get(LEDGER).json()
    with pytest.raises(HTTPException):
        provision(store, "invalid", ledger={"ledger": {}})
    code = provision(store, "legacy", ledger={"ledger": state, "undo": None})
    with store.transaction() as db:
        db.execute(
            "insert into usage_baseline select owner,100,40,10,2,7,'2026-12-01',0,0 from profiles where name='legacy'"
        )
    c.post(SESSION, json={"code": code}).raise_for_status()
    queue.append(
        [{**answer(), "usage": {"prompt_tokens": 20, "completion_tokens": 10}}]
    )
    c.post(LAB, data=form()).raise_for_status()
    stats = c.get(SESSION).json()["account"]["quota"]["tokens"]["self"]
    assert (stats["total"], stats["requests"], stats["missing"], stats["cached"]) == (
        140,
        8,
        2,
        40,
    )
    assert c.get(LEDGER).json()["entries"] == state["entries"]


def test_android_version_gate(web):
    c, _, _, _ = web
    for version in (1, 2, 3, 4, 10):
        headers = {"user-agent": f"Mozilla/5.0 DayBitesAndroid/1.0.0-beta{version}"}
        assert c.get(LEDGER, headers=headers).status_code == (
            426 if version < 4 else 200
        )
        assert c.get(SESSION, headers=headers).status_code == 200
        assert c.get("/api/android", headers=headers).status_code == 503


def test_voice(web, monkeypatch):
    import struct

    from daybites.web import voice

    c, a, q, store = web
    url = "/api/voice/transcribe"
    headers = {"content-type": "audio/wav"}

    def send(data):
        return c.post(url, headers=headers, content=data)

    pcm = struct.pack("<hh", 1200, -1200) * 8000
    wav = (
        struct.pack(
            "<4sI8sIHHIIHH4sI",
            b"RIFF",
            36 + len(pcm),
            b"WAVEfmt ",
            16,
            1,
            1,
            16000,
            32000,
            2,
            16,
            b"data",
            len(pcm),
        )
        + pcm
    )
    called = []

    async def fake(audio, settings):
        assert audio == wav
        called.append(True)
        return {
            "text": "午餐米饭",
            "usage": {"prompt_tokens": 100, "completion_tokens": 12},
        }

    monkeypatch.setattr(voice, "transcribe", fake)
    with TestClient(c.app) as anon:
        assert anon.post(url, content=wav, headers=headers).status_code == 401
    assert send(wav[:100]).status_code == 422
    assert send(wav[:44] + bytes(len(pcm))).status_code == 422
    assert send(wav[:22] + b"\x02" + wav[23:]).status_code == 422
    assert send(b"0" * (voice.MAX_BYTES + 1)).status_code == 413
    assert send(wav).json() == {"text": "午餐米饭"}
    assert len(called) == 1
    assert not c.get(LEDGER).json()["entries"]
    with store.connection() as db:
        for table in ("chat", "media", "contributions", "staging", "sample_images"):
            assert db.execute(f"select count(*) from {table}").fetchone()[0] == 0
    q.append([{**answer(), "usage": {"prompt_tokens": 100, "completion_tokens": 10}}])
    c.post(LAB, data=form()).raise_for_status()
    quota = c.get(SESSION).json()["account"]["quota"]
    assert quota["used"] == 1
    stats = quota["tokens"]["self"]
    assert stats["total"] == 222 and "yuan" not in stats
    site = a.get(SESSION).json()["account"]["quota"]["tokens"]["site"]
    assert site["total"] == 222 and "yuan" not in site
    for _ in range(5):
        send(b"")
    assert send(wav).status_code == 429


@pytest.mark.parametrize("with_photo", [True, False])
def test_followup_after_photo_history(web, with_photo):
    c, _, queue, _ = web
    queue.append([answer()])
    first = (
        c.post(LAB, data=form(chatPhotos="1"), files=[photo()])
        .raise_for_status()
        .json()
    )
    c.post(
        CHAT,
        json={"day": DAY, "id": first["photoTurn"], "ask": "照片", "answer": "请确认"},
    ).raise_for_status()
    recent = c.get(CHAT + "?day=" + DAY).json()["turns"]
    assert recent[0]["photoCount"] == 1
    queue.append([answer()])
    text = "蛋白粉一勺30g，配料表给你，我喝了两勺" if with_photo else "你好"
    data = form(text=text, recent=json.dumps(recent))
    result = c.post(LAB, data=data, files=[photo()] if with_photo else None)
    assert result.status_code == 200, result.text
    assert result.json()["foods"] and not queue
    recent[0]["unexpected"] = True
    assert c.post(LAB, data=form(recent=json.dumps(recent))).status_code == 400
    assert not c.get(LEDGER).json()["entries"]


def test_retry_photo_evidence(web, monkeypatch):
    c, other, queue, _ = web
    seen = []
    generate = Replay.generate

    async def capture(self, stage, messages, tools, limit):
        seen.append((stage, messages[1]["content"]))
        return await generate(self, stage, messages, tools, limit)

    monkeypatch.setattr(Replay, "generate", capture)
    groups = [
        {"photos": [{"n": 1, "role": "single"}], "items": [1]},
        {
            "photos": [{"n": 2, "role": "before"}, {"n": 3, "role": "after"}],
            "items": [2],
        },
    ]
    dumpling = dict(FOOD, name="饺子", sodiumMg=100, meal="dinner")
    rice = dict(FOOD, sodiumMg=10, meal="dinner")
    bad = answer([dumpling, rice], photoGroups=groups)
    fixed = answer(
        [dumpling, dict(rice, portion={"before": 180, "waste": 0, "left": 80})],
        photoGroups=groups,
    )
    queue.append([bad, fixed])
    repaired = (
        c.post(LAB, data=form(text="昨天晚餐"), files=[photo()] * 3)
        .raise_for_status()
        .json()
    )
    assert [f["amount"] for f in repaired["foods"]] == [100, 100]
    seen.clear()
    queue.append([bad, OK])
    first = (
        c.post(LAB, data=form(text="昨天晚餐", chatPhotos="1"), files=[photo()] * 3)
        .raise_for_status()
        .json()
    )
    assert first["action"] == "keep"
    assert "校验失败" in seen[1][1][0]["text"]
    retry = form(
        text="昨天晚餐\n第三张是餐后\n你自己估", retryPhotoTurn=first["photoTurn"]
    )
    assert other.post(LAB, data=retry).status_code == 404
    queue.append(
        [
            {
                "stage": "photoReview",
                "message": {"content": "第一张是饺子，第二、三张米饭约吃100g"},
            },
            answer([dumpling, rice]),
        ]
    )
    result = c.post(LAB, data=retry).raise_for_status().json()
    assert seen[2][0] == "photoReview" and len(seen[2][1]) == 4
    assert seen[0][1][1:] == seen[2][1][1:]
    assert seen[3][0] == "meal" and isinstance(seen[3][1], str)
    assert "第一张是饺子" in seen[3][1] and "image_url" not in seen[3][1]
    assert [f["amount"] for f in result["foods"]] == [100, 100]
    assert "photoTurn" not in result and not c.get(LEDGER).json()["entries"]


def test_photo_text_and_same_name_correction(web, monkeypatch):
    c, other, queue, store = web
    seen = []
    generate = Replay.generate

    async def capture(self, stage, messages, tools, limit):
        seen.append((stage, messages[1]["content"]))
        return await generate(self, stage, messages, tools, limit)

    monkeypatch.setattr(Replay, "generate", capture)
    name = "肉沫茄子擂饭"
    food = dict(FOOD, name=name, amount=620, kcal=830, sodiumMg=1300)
    queue.append([answer([food], photoText="两图为同一碗，米饭被配菜遮盖"), OK])
    first = (
        c.post(LAB, data=form(chatPhotos="1"), files=[photo(), photo()])
        .raise_for_status()
        .json()
    )
    turn = {
        "day": DAY,
        "id": first["photoTurn"],
        "ask": "猪肉50g",
        "answer": "请核对",
        "photoText": first["photoText"],
    }
    c.post(CHAT, json=turn).raise_for_status()
    c.post(LEDGER, json=save(*first["foods"])).raise_for_status()
    assert (
        c.get(CHAT + "?day=" + DAY).json()["turns"][0]["photoText"] == turn["photoText"]
    )
    assert not other.get(CHAT + "?day=" + DAY).json()["turns"]
    queue.append([answer([], action="keep")])
    c.post(LAB, data=form(text="米饭多少克")).raise_for_status()
    assert (
        isinstance(seen[-1][1], str)
        and "米饭被配菜遮盖" in seen[-1][1]
        and "image_url" not in seen[-1][1]
    )
    queue.append(
        [
            {
                "stage": "photoReview",
                "message": {"content": "米饭估计约250克，配料为擂椒"},
            },
            answer(
                [dict(food, kcal=780, sodiumMg=900, note="擂椒，米饭约250g")],
                action="revise",
                rows=[1],
                revision={"op": "replace"},
            ),
        ]
    )
    result = (
        c.post(
            LAB,
            data=form(
                text="你再看看米饭到底有多少，以及那个不是酸菜是擂椒",
                retryPhotoTurn=turn["id"],
            ),
        )
        .raise_for_status()
        .json()
    )
    assert "米饭估计约250克" in seen[-1][1]
    assert "当日汇总" not in seen[-2][1][0]["text"]
    assert result["change"]["revision"]["op"] == "replace"
    assert c.get(LEDGER).json()["entries"][0]["nutrition"]["kcal"] == 830
    updated = c.post(LEDGER, json=result["change"]).raise_for_status().json()["entries"]
    assert len(updated) == 1 and updated[0]["nutrition"]["sodiumMg"] == 900
    with store.transaction() as db:
        db.execute("UPDATE media SET expires=0")
    assert c.post(LAB, data=form(retryPhotoTurn=turn["id"])).status_code == 404


MILK = {"name": "暮悠脱脂纯牛奶", "aliases": ["牛奶"], "category": "drink", "source": "label",
            "basis": {"amount": 100, "unit": "mL", "portion": {"unit": "盒", "size": 200},
                       "nutrition": {"kcal": 33.2, "protein": 3.2, "carbs": 5, "fat": 0, "sodiumMg": 50}}}
POWDER = {"name": "蛋白粉", "aliases": [], "category": "supplement", "source": "label",
              "basis": {"amount": 100, "unit": "g", "portion": {"unit": "勺", "size": 30},
                         "nutrition": {"kcal": 378.4, "protein": 73, "carbs": 16.2, "fat": 1.8, "sodiumMg": 101}}}


def test_packaged_meal_single_and_parallel(web, monkeypatch):
    import asyncio

    c, _, q, _ = web
    write(c, "remember", products=[MILK, POWDER])
    data = c.post(LAB, data=form(text="一盒牛奶")).raise_for_status().json()
    assert "200 mL" in data["reply"]
    assert data["foods"][0]["nutrition"]["kcal"] == 66.4
    assert c.get(SESSION).json()["account"]["quota"]["used"] == 0

    generate = Replay.generate
    finished = []
    contexts = []
    c.post(LEDGER, json=save(item("米饭", note="熟重"))).raise_for_status()

    async def capture(self, stage, messages, tools, limit):
        contexts.append(json.loads(messages[1]["content"]))
        response = await generate(self, stage, messages, tools, limit)
        if stage == "meal":
            name = json.loads(response.message.content)["foods"][0]["name"]
            if name == "蛋白粉":
                await asyncio.sleep(0.05)
            finished.append(name)
        return response

    monkeypatch.setattr(Replay, "generate", capture)
    q.append([step("mealPlan", parts=["2勺蛋白粉", "一盒牛奶"]),
              answer([dict(FOOD, name="蛋白粉", sodiumMg=10)]),
              answer([dict(FOOD, name="牛奶", amount=250, sodiumMg=125)])])
    recent = [{"day": DAY, "ask": "午餐", "answer": "米饭", "photoText": "一碗米饭"}]
    data = c.post(LAB, data=form(text="2勺蛋白粉一盒牛奶", planMeal="1", recent=json.dumps(recent))).raise_for_status().json()
    assert "一碗米饭" in contexts[0]["近期对话"]
    for ctx in contexts[1:]:
        assert "一碗米饭" in ctx["当天对话"]
        assert ctx["整餐原文（仅供理解本项）"] == "2勺蛋白粉一盒牛奶"
        assert ctx["当日汇总"]["已入账明细"][0]["记录说明"] == "熟重"
        assert not ctx["允许改账"]
    assert finished == ["牛奶", "蛋白粉"]
    assert [(f["amount"], f["unit"]) for f in data["foods"]] == [(60, "g"), (200, "mL")]
    assert round(sum(f["nutrition"]["kcal"] for f in data["foods"])) == 293
    assert "250" not in data["reply"]
    assert c.get(SESSION).json()["account"]["quota"]["used"] == 1


def test_plan_preserves_quantities():
    from daybites.web.meal_plan import library_portion, valid_parts

    assert not valid_parts("2勺蛋白粉一盒牛奶", ["蛋白粉", "牛奶"])
    assert not valid_parts("牛奶和鸡蛋", ["鸡蛋", "牛奶"])
    assert valid_parts("牛奶和鸡蛋", ["牛奶", "鸡蛋"])
    assert library_portion("牛奶两盒", [MILK])["amount"] == 400
    assert not library_portion("牛奶250毫升", [MILK])
    assert not library_portion("一盒牛奶", [MILK, MILK])


@pytest.mark.parametrize("reply", ["需要", "给你权限", "就按你估的", "改吧"])
def test_followup_previews_once_without_model(web, reply):
    c, _, q, _ = web
    c.post(LEDGER, json=save(item("双椒鸡捞面", amount=400))).raise_for_status()
    recent = [{"day": DAY, "ask": "餐后还剩多少", "answer": (
        "双椒鸡捞面剩余约100g，原入账400g，实际约300g。需要调整吗？"
    )}]
    result = c.post(LAB, data=form(text=reply, recent=json.dumps(recent), planMeal="1")).raise_for_status().json()
    assert "400g" in result["reply"] and "300g" in result["reply"]
    assert not q and not result["foods"]
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 400
    assert c.post(LEDGER, json=result["change"]).raise_for_status().json()["entries"][0]["amount"] == 300


def test_followup_cancellation_ambiguity_and_topic_change(web):
    c, _, q, _ = web
    c.post(LEDGER, json=save(item("捞面", amount=400), item("捞面", amount=450))).raise_for_status()
    recent = [{"day": DAY, "ask": "没吃完", "answer": "捞面实际约300克，需要调整吗？"}]

    def send(text):
        return c.post(LAB, data=form(text=text, recent=json.dumps(recent), planMeal="1")).raise_for_status().json()

    assert "不变" in send("不用了")["reply"]
    assert "多条" in send("需要")["reply"]
    recent.append({"day": DAY, "ask": "晚饭推荐", "answer": "需要晚饭建议吗？"})
    q.append([answer([], action="keep", reply="晚饭建议")])
    assert send("需要")["reply"] == "晚饭建议"
    assert [e["amount"] for e in c.get(LEDGER).json()["entries"]] == [400, 450]


def test_after_meal_photo_with_receipt_and_text_followup(web):
    c, _, q, _ = web
    c.post(LEDGER, json=save(item("双椒鸡捞面", amount=400), meal="dinner")).raise_for_status()
    turns = [{"day": DAY, "ask": "", "answer": f"已记入 {DAY} 晚餐 · 双椒鸡捞面 · 690 kcal"}]
    description = "双椒鸡捞面餐后剩下辣椒、蒜片和少量面条"
    q.append([answer([], action="keep", photoText=description, leftoverGrams=100)])
    data = c.post(LAB, files=[photo()], data=form(text="", recent=json.dumps(turns), chatPhotos="1")).raise_for_status().json()
    assert data["photoText"] == description
    assert data["change"]["revision"]["edits"][0]["grams"] == 300
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 400
    turns.append({"day": DAY, "ask": "1 张照片", "answer": description+"，需要按剩余量生成改账预览吗？", "photoText": description})
    q.append([answer([], action="revise", rows=[1], revision={"op": "grams", "amount": 305})])
    data = c.post(LAB, data=form(text="需要", recent=json.dumps(turns), planMeal="1")).raise_for_status().json()
    assert data["change"]["revision"]["edits"][0]["grams"] == 305
    turns.append({"day": DAY, "ask": "需要", "answer": "双椒鸡捞面原入账400g，实际约300g，需要把第5行改为300g，确认后我再生成待确认的改账预览。"})
    data = c.post(LAB, data=form(text="确认，直接改", recent=json.dumps(turns))).raise_for_status().json()
    assert data["change"]["revision"]["edits"][0]["grams"] == 300
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 400


def test_followup_rejects_stale_amount_or_unrelated_model_edit(web):
    c, _, q, _ = web
    c.post(LEDGER, json=save(item("双椒鸡捞面", amount=330), item("牛奶"))).raise_for_status()
    turn = {"day": DAY, "ask": "剩这么多", "answer": "双椒鸡捞面原入账400g，实际约300g，需要改账吗？"}
    data = c.post(LAB, data=form(text="需要", recent=json.dumps([turn]))).raise_for_status().json()
    assert "330" in data["reply"] and "change" not in data
    turn["answer"] = "双椒鸡捞面剩了一部分，需要按餐后照调整吗？"
    q.append([answer([], action="revise", rows=[2], revision={"op": "delete"})])
    data = c.post(LAB, data=form(text="需要", recent=json.dumps([turn]))).raise_for_status().json()
    assert "change" not in data
    assert len(c.get(LEDGER).json()["entries"]) == 2


@pytest.mark.parametrize("structured", [True, False])
def test_only_user_can_select_an_existing_group(web, monkeypatch, structured):
    c, other, queue, store = web
    seen = []
    generate = Replay.generate

    async def capture(self, stage, messages, tools, limit):
        seen.append((stage, json.dumps(messages, ensure_ascii=False).count("data:image/"),
                     any(t["function"]["name"] == "review_photo" for t in tools)))
        return await generate(self, stage, messages, tools, limit)

    monkeypatch.setattr(Replay, "generate", capture)
    for index in (1, 2):
        queue.append([answer([], action="keep", photoText="有配菜")])
        first = c.post(LAB, data=form(chatPhotos="1"), files=[photo()] * index).raise_for_status().json()
        c.post(CHAT, json={"day": DAY, "id": first["photoTurn"], "ask": f"{index} 张照片",
                               "answer": "已解析", "photoText": "有配菜"}).raise_for_status()
    seen.clear()
    request = (answer([], action="keep", reviewPhotoGroup=2) if structured
               else call("review_photo", {"group": 2}))
    queue.append([request])
    data = c.post(LAB, data=form(text="后面那组碗底是什么？")).raise_for_status().json()
    assert not data.get("photoText") and seen == [("meal", 0, False)]
    seen.clear()
    queue.append([{"stage": "photoReview", "message": {"content": "碗底还有青菜"}},
                  answer([], action="keep", reply="青菜")])
    data = c.post(LAB, data=form(text="碗底是什么？", retryPhotoTurn=first["photoTurn"])).raise_for_status().json()
    assert data["photoText"] == "碗底还有青菜"
    assert seen == [("photoReview", 2, False), ("meal", 0, False)]
    seen.clear()
    for client, text in [(c, "今天蛋白质够吗？"), (c, "不用再看照片，只看文字"), (other, "上次是什么？")]:
        queue.append([answer([], action="keep")])
        client.post(LAB, data=form(text=text)).raise_for_status()
    assert seen == [("meal", 0, False)] * 3
    with store.transaction() as db:
        db.execute("UPDATE media SET expires=0")
    queue.append([answer([], action="keep")])
    c.post(LAB, data=form(text="刚才是什么？")).raise_for_status()
    assert seen[-1] == ("meal", 0, False)


def test_private_letter_stays_out_of_chat(web):
    c, other, _, store = web
    with store.transaction() as db:
        db.execute("INSERT INTO letters SELECT owner,?,?,? FROM profiles WHERE name='test'",
                   (uid(), json.dumps({"title": "private"}), int(time.time()) + 600))
    path = CHAT + "?day=" + DAY
    data = c.get(path).json()
    assert data["letter"]["title"] == "private" and not data["turns"]
    assert "letter" not in other.get(path).json()
    with store.transaction() as db:
        db.execute("UPDATE letters SET expires=0")
    assert "letter" not in c.get(path).json()


def test_resume_grams_after_repeated_failure(web, monkeypatch):
    from daybites.web.followup import FAILED
    monkeypatch.setattr("daybites.web.app.today", lambda: DAY)
    c, other, _, _ = web
    c.post(LEDGER, json=save(item("双椒鸡捞面", amount=400), meal="dinner")).raise_for_status()
    path = CHAT + "?day=" + DAY

    def add(ask, answer):
        c.post(CHAT, json={"day": DAY, "id": uid(), "ask": ask, "answer": answer}).raise_for_status()

    add("给你权限", "双椒鸡捞面原入账400g，实际约300g，需把第5行改为300g，确认后再生成改账预览。")
    add("确认，直接改", FAILED)
    text = "那现在能改了吗，刚刚那碗面"
    data = c.post(LAB, data=form(text=text, planMeal="1")).raise_for_status().json()
    assert data["change"]["revision"]["edits"][0]["grams"] == 300
    add(text, FAILED)
    add("这碗面，这是吃完的，给我改", FAILED)
    data = c.get(path).raise_for_status().json()
    assert "resume" not in other.get(path).json()
    assert data["resume"]["turnId"] == data["turns"][-1]["id"]
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 400
    change = data["resume"]["change"]
    add("那碗饭，帮我改", FAILED)
    assert "resume" not in c.get(path).json()
    add("取消修改", "已取消，账本未变。")
    add("直接改", FAILED)
    assert "resume" not in c.get(path).json()
    assert c.post(LEDGER, json=change).raise_for_status().json()["entries"][0]["amount"] == 300


def test_retry_with_photo_after_failed_preview(web):
    from daybites.web.followup import FAILED
    c, _, queue, _ = web
    c.post(LEDGER, json=save(item("双椒鸡捞面", amount=400), meal="dinner")).raise_for_status()
    recent = [
        {"day": DAY, "ask": "需要", "answer": "双椒鸡捞面原入账400g，实际约300g，生成改账预览吗？"},
        {"day": DAY, "ask": "确认，直接改", "answer": FAILED},
        {"day": DAY, "ask": "那现在能改了吗，刚刚那碗面", "answer": FAILED},
    ]
    queue.append([answer([], action="revise", rows=[1], revision={"op":"grams","amount":320},
                         photoText="餐后剩下约80克")])
    result = c.post(LAB, data=form(text="这碗面，这是吃完的，给我改", recent=json.dumps(recent)),
                    files=[photo()]).raise_for_status().json()
    assert result["change"]["revision"]["edits"][0]["grams"] == 320
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 400
