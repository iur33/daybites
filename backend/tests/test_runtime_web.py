"""Synthetic DayBites pack acceptance. No real credentials, provider or dataset."""

import asyncio
import json
import time
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from test_agent import DAY, answer, call
from test_web import CHAT, LAB, LEDGER, SESSION, form, item, photo, save

from daybites.model import Response
from daybites.web.app import create_app
from daybites.web.journal import uid

ROOT = "/api/v2"
TURNS = ROOT + "/turns"
TASKS = ROOT + "/tasks"
CHAT_DAY = CHAT + "?day=" + DAY
HEAD = {"X-DayBites-Runtime": "2"}


def query(**fields):
    return form(
        **{"clientTurnId": uid(), "text": "今天吃了什么", "kind": "query", **fields}
    )


def test_v2_negotiation_and_boundaries(v2):
    c, b, store, queue, flags, calls = v2
    assert "runtime" not in c.get(CHAT_DAY, headers={"x-daybites-runtime": "1"}).json()
    assert c.get(CHAT_DAY).json()["runtime"]["kinds"] == ["query"]
    assert b.get(CHAT_DAY).json()["runtime"]["kinds"] == []
    data = query()
    assert b.post(TURNS, data=data).status_code == 403
    assert (
        c.post(
            TURNS, data=data, headers={"Origin": "https://wrong.example"}
        ).status_code
        == 403
    )
    assert (
        c.post(
            TURNS, data=data, headers={"User-Agent": "DayBitesAndroid/1.0.0-beta3"}
        ).status_code
        == 426
    )
    assert (
        c.post(TURNS, data=data, headers={"x-daybites-runtime": "1"}).status_code == 422
    )
    assert c.post(TURNS, data=data, files=[photo()]).status_code == 422
    assert c.post(TURNS, data=query(kind="unsafe")).status_code == 422
    with store.connection() as db:
        assert db.execute("select count(*) from agent_tasks").fetchone()[0] == 0
        assert db.execute("pragma user_version").fetchone()[0] == 1
    flags["v2_policy_version"] = "arbitrary"
    assert c.get(CHAT_DAY).json()["runtime"]["kinds"] == []
    assert c.post(TURNS, data=data).status_code == 403
    assert not queue and not calls


@pytest.mark.parametrize(
    "text", ["今天吃了多少", "看我今天的数据", "今天吃了什么", "看我今日的数据"]
)
@pytest.mark.parametrize("seed", [True, False])
def test_v2_deterministic_parity(v2, text, seed):
    c, b, _store, _queue, flags, calls = v2
    if seed:
        c.post(LEDGER, json=save(item(), item("面包"))).raise_for_status()
    before = c.get(LEDGER).json()
    legacy = c.post(LAB, data=form(text=text)).raise_for_status().json()
    data = query(text=text)
    result = c.post(TURNS, data=data).raise_for_status().json()
    assert result["result"] == {"kind": "answer", "display": legacy}
    assert result["status"] == "completed"
    assert c.post(TURNS, data=data).json()["turnId"] == result["turnId"]
    assert c.post(TURNS, data={**data, "text": "其他"}).status_code == 409
    task = TASKS + "/" + result["taskId"]
    assert len(c.get(task + "?after=2").json()["events"]) == 3
    assert b.get(task).status_code == 404
    assert b.get(TURNS + "/" + data["clientTurnId"]).status_code == 404
    assert c.get(LEDGER).json() == before
    assert not calls
    assert c.get(SESSION).json()["account"]["quota"]["used"] == 0
    flags["runtime_assignment"] = "v1"
    assert c.get(task).status_code == 200
    assert c.post(TURNS, data=query()).status_code == 403
    assert c.post(LAB, data=form(text=text)).json() == legacy
    c.delete(SESSION)
    assert c.get(task).status_code == 401


def test_v2_same_context_reads_meter_once(v2):
    c, _b, store, q, _flags, calls = v2
    text = "我的每日目标是多少？"
    result = answer([], action="keep", reply="目标待设置。")
    result["usage"] = {
        "prompt_tokens": 110,
        "completion_tokens": 35,
        "prompt_cache_hit_tokens": 10,
    }
    q.extend([[call("get_goals"), result]] * 2)
    old = c.post(LAB, data=form(text=text)).raise_for_status().json()
    data = query(text=text)
    got = c.post(TURNS, data=data).raise_for_status().json()
    assert got["result"]["display"] == old
    assert c.post(TURNS, data=data).json()["turnId"] == got["turnId"]
    assert len(calls) == 4 and calls[:2] == calls[2:]
    assert c.get(SESSION).json()["account"]["quota"]["used"] == 2
    with store.connection() as db:
        for table, count in [
            ("agent_steps", 2),
            ("agent_reservations", 1),
            ("usage", 4),
            ("mutations", 0),
            ("contributions", 0),
        ]:
            assert db.execute("select count(*) from " + table).fetchone()[0] == count
        run = db.execute("select payload from agent_runs").fetchone()[0]
        assert text not in run and "目标待设置" not in run and "session" not in run
        assert json.loads(run)["spans"][1]["cached"] == 10
        timeline = json.loads(run)["timeline"]
        executing = next(e for e in timeline if e["name"] == "execute")
        assert {e["name"] for e in timeline if e["parent"] == executing["id"]} >= {
            "context",
            "model.meal",
            "tool.get_goals",
        }
        assert all(e["durationMs"] >= 0 and e["status"] == "ok" for e in timeline)
        assert (
            db.execute(
                "select count(*) from usage where turn=?", (got["turnId"],)
            ).fetchone()[0]
            == 2
        )


def test_v2_query_rejects_mutating_result(v2):
    c, _b, _store, q, _flags, _calls = v2
    q.append([answer()])
    r = c.post(TURNS, data=query(text="一碗米饭"))
    assert r.status_code == 422, r.json()
    assert r.json()["result"]["code"] == "read_only"
    assert not c.get(LEDGER).json()["entries"]


def test_v2_cancel_while_running(v2):
    c, b, _store, q, _flags, calls = v2

    async def slow(*_):
        await asyncio.sleep(0.25)
        return Response.model_validate(answer([], action="keep"))

    q.append(slow)
    data = query(text="查下目标")
    r = c.post(TURNS, data=data, headers={"Prefer": "respond-async"})
    assert r.status_code == 202
    pending = r.json()
    path = TASKS + "/" + pending["taskId"]
    assert c.post(TURNS, data=data).json()["taskId"] == pending["taskId"]
    assert c.get(TASKS + "?day=" + DAY).json()["focus"] == pending["taskId"]
    cancel = {"expectedVersion": pending["version"], "requestId": uid()}
    assert b.post(path + "/cancel", json=cancel).status_code == 404
    assert c.post(path + "/cancel", json=cancel).json()["status"] == "cancelled"
    time.sleep(0.3)
    assert c.post(path + "/cancel", json=cancel).json()["status"] == "cancelled"
    assert c.get(path).json()["status"] == "cancelled"
    assert len(calls) == 1
    assert c.get(CHAT_DAY).json()["turns"] == []
    assert not c.get(LEDGER).json()["entries"]


PROPOSE = ROOT + "/proposals"


def draft(*foods, day=DAY, meal="lunch", parent=None, **options):
    return {
        "windowDay": DAY,
        "clientTurnId": uid(),
        "draft": {
            "foods": list(foods) or [item()],
            "day": day,
            "meal": meal,
            **options,
        },
        **(
            {"taskId": parent["taskId"], "expectedVersion": parent["version"]}
            if parent
            else {}
        ),
    }


def path(task):
    return TASKS + "/" + task["taskId"]


def propose(c, body):
    response = c.post(PROPOSE, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def show(c, task, activate=False):
    ref = task["result"]["proposal"]
    r = c.post(
        path(task) + "/presented" + ("?activate=true" if activate else ""), json=ref
    )
    assert r.status_code == 200, r.text
    return {**ref, **r.json(), "requestId": uid()}


def confirm(c, task, body=None):
    return c.post(path(task) + "/confirm", json=body or show(c, task))


def assert_confirmed(c, task, body=None):
    r = confirm(c, task, body)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "completed"
    return r.json()["result"]


def test_yesterday_hint_is_owner_scoped_and_omits_the_draft(writable):
    c, b, *_ = writable
    next_day = date.fromisoformat(DAY) + timedelta(days=1)
    tomorrow = TASKS + "?day=" + next_day.isoformat()
    empty = {"previousPending": False, "focus": None, "tasks": []}
    assert c.get(tomorrow).json() == empty
    task = propose(c, draft(item("炖菜")))
    assert c.get(tomorrow).json() == {**empty, "previousPending": True}
    assert b.get(tomorrow).json() == empty
    assert c.get(TASKS + "?day=0001-01-01").json() == empty
    assert_confirmed(c, task)
    assert c.get(tomorrow).json() == empty


def test_two_phase_save_replay_and_boundaries(writable):
    c, b, store, _, flags, _ = writable
    data = draft()
    task = propose(c, data)
    assert task["status"] == "awaiting_confirmation"
    assert propose(c, data) == task
    assert not c.get(LEDGER).json()["entries"]
    ref = task["result"]["proposal"]
    assert (
        c.post(
            path(task) + "/presented", json={**ref, "displayDigest": "different"}
        ).status_code
        == 409
    )
    assert (
        confirm(
            c, task, {**ref, "requestId": uid(), "presentationId": uid()}
        ).status_code
        == 409
    )
    body = show(c, task)
    assert confirm(b, task, body).status_code == 404
    assert confirm(c, task, {**body, "changes": []}).status_code == 400
    flags["v2_commit_enabled"] = False
    assert confirm(c, task, body).status_code == 403
    flags.update(v2_commit_enabled=True, runtime_assignment="v1")
    receipt = assert_confirmed(c, task, body)
    assert "已记入 " in receipt["display"]["reply"]
    assert receipt["display"]["affectedDays"] == [DAY]
    flags["v2_commit_enabled"] = False
    for rid in (body["requestId"], uid()):
        assert assert_confirmed(c, task, {**body, "requestId": rid}) == receipt
        assert c.get(ROOT + "/receipts/" + rid).json() == receipt
        assert b.get(ROOT + "/receipts/" + rid).status_code == 404
    assert len(c.get(LEDGER).json()["entries"]) == 1
    assert len(c.get(CHAT_DAY).json()["turns"]) == 1
    assert not b.get(CHAT_DAY).json()["turns"]
    with store.connection() as db:
        for table in ("agent_receipts", "mutations", "agent_proposals"):
            assert db.execute("select count(*) from " + table).fetchone()[0] == 1


def test_version_adjustment_undated_and_duplicate(writable):
    c = writable[0]
    blank = propose(c, draft(day=""))
    assert blank["status"] == "waiting_input" and "proposal" not in blank["result"]
    first = propose(c, draft(parent=blank))
    old = show(c, first)
    second = propose(c, draft(item("杂粮饭"), parent=first))
    assert second["taskId"] == blank["taskId"]
    assert second["result"]["proposal"]["revision"] == 2
    assert confirm(c, first, old).status_code == 409
    assert c.post(PROPOSE, json=draft(parent=first)).status_code == 409
    assert_confirmed(c, second)
    dup = propose(c, draft(item("杂粮饭")))
    assert dup["result"]["display"]["duplicates"][0]["recorded"] is True
    assert len(c.get(LEDGER).json()["entries"]) == 1
    proof = show(c, dup)
    assert confirm(c, dup, proof).status_code == 409
    assert_confirmed(c, dup, {**proof, "acknowledge": proof["proposalId"]})
    assert len(c.get(LEDGER).json()["entries"]) == 2


@pytest.mark.parametrize("operation", ["grams", "move", "replace", "delete", "batch"])
def test_edit_same_result_as_v1(writable, operation):
    from daybites.web.journal import snapshot

    c, b = writable[:2]
    before = c.post(LEDGER, json=save(item("面"), item("鸡蛋"))).json()["entries"]
    other = b.post(LEDGER, json=save(item("面"), item("鸡蛋"))).json()["entries"]

    def change(rows):
        snap = json.dumps(snapshot(rows))
        ids = [r["id"] for r in rows]
        options = {
            "grams": {"amount": 80},
            "move": {"meal": "breakfast"},
            "replace": {"food": item("米饭")},
            "delete": {},
            "batch": {
                "snapshots": {DAY: snap, "2026-11-30": "[]"},
                "edits": [
                    {"id": ids[0], "day": "2026-11-30", "meal": "dinner"},
                    {"id": ids[1], "remove": True},
                ],
            },
        }
        return {
            "kind": "reviseDay",
            "day": DAY,
            "revision": {"op": operation, **options[operation]},
            "entryIds": ids if operation == "batch" else [ids[0]],
            "snapshot": snap,
            "requestId": uid(),
        }

    task = propose(c, {"clientTurnId": uid(), "windowDay": DAY, "edit": change(before)})
    display = task["result"]["display"]
    assert display["rows"][0]["before"]["name"] == "面"
    assert (
        "snapshot" not in display
        and "change" not in display
        and "entryIds" not in display
    )
    assert c.get(LEDGER).json()["entries"] == before
    receipt = assert_confirmed(c, task)
    b.post(LEDGER, json=change(other)).raise_for_status()

    def rows(client, url):
        return [
            {k: v for k, v in e.items() if k not in ("id", "groupId", "createdAt")}
            for e in client.get(url).json()["entries"]
        ]

    for day in (DAY, "2026-11-30"):
        url = "/api/ledger?day=" + day
        assert rows(b, url) == rows(c, url)
    if operation == "batch":
        assert receipt["display"]["affectedDays"] == ["2026-11-30", DAY]


def test_v1_write_invalidates_v2_preview(writable):
    c = writable[0]
    task = propose(c, draft())
    body = show(c, task)
    c.post(LEDGER, json=save(item("饼干"))).raise_for_status()
    conflict = confirm(c, task, body)
    assert conflict.status_code == 409 and conflict.json()["status"] == "conflict"
    assert confirm(c, task, body).status_code == 409
    assert [e["name"] for e in c.get(LEDGER).json()["entries"]] == ["饼干"]
    assert not c.get(CHAT_DAY).json()["turns"]


def test_rollback_before_receipt(writable, monkeypatch):
    from daybites.application import proposals

    c, _, store = writable[:3]
    task = propose(c, draft())
    real = proposals.store_exchange

    def broken(*args, **kwargs):
        raise ValueError("injected")

    monkeypatch.setattr(proposals, "store_exchange", broken)
    body = show(c, task)
    assert confirm(c, task, body).status_code == 400
    with store.connection() as db:
        for table in ("agent_receipts", "mutations", "chat", "agent_requests"):
            assert not db.execute("select count(*) from " + table).fetchone()[0]
    assert not c.get(LEDGER).json()["entries"]
    monkeypatch.setattr(proposals, "store_exchange", real)
    assert_confirmed(c, task, body)


def test_concurrent_two_confirmations(writable):
    from concurrent.futures import ThreadPoolExecutor

    c = writable[0]
    task = propose(c, draft())
    cmd = [show(c, task), show(c, task)]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda body: assert_confirmed(c, task, body), cmd))
    assert results[0] == results[1]
    assert len(c.get(LEDGER).json()["entries"]) == 1


def test_reference_question_uses_site_rice_estimate_without_rewriting_history(writable):
    c, _, _, _, _, calls = writable
    c.post(LEDGER, json=save(item())).raise_for_status()
    result = (
        c.post(TURNS, data=query(text="200克米饭多少热量？")).raise_for_status().json()
    )
    assert "300 千卡" in result["result"]["display"]["reply"]
    assert c.get(LEDGER).json()["entries"][0]["nutrition"]["kcal"] == 110
    assert not calls


def test_v2_recognition_and_recovery(writable):
    c, _, store, q, flags, calls = writable
    from test_phase2 import step

    q.append([answer(), step("supplement", foods=[{"index": 0, "sodiumMg": 4}])])
    formdata = query(kind="meal", text="午餐米饭", selectedMeal="lunch")
    r = c.post(TURNS, data=formdata)
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["result"]["display"]["foods"][0]["nutrition"]["kcal"] == 150
    assert len(c.get(CHAT_DAY).json()["turns"]) == 1
    assert c.post(TURNS, data=formdata).json()["taskId"] == first["taskId"]
    assert [s for s, *_ in calls] == ["meal", "supplement"]
    assert c.get(SESSION).json()["account"]["quota"]["used"] == 1
    assert first["result"]["display"]["foods"][0]["nutrition"]["sodiumMg"] == 4
    app = create_app(store, runtime_config=flags)
    with TestClient(app, headers=HEAD) as client:
        client.cookies.update(c.cookies)
        restored = client.get(TASKS + "?day=" + DAY).json()["tasks"][0]
        assert restored["result"] == first["result"]
        assert_confirmed(client, restored)
    assert len(c.get(CHAT_DAY).json()["turns"]) == 2
    assert c.get(LEDGER).json()["entries"][0]["nutrition"]["kcal"] == 150


@pytest.mark.parametrize("revoke", [False, True])
def test_photo_and_consent_separate_from_task(writable, revoke):
    from test_agent import FOOD

    c, b, store, q, _, _ = writable
    c.post(
        "/api/contribution", json={"enabled": True, "wording": True}
    ).raise_for_status()
    epoch = c.get(LEDGER).json()["contributionEpoch"]
    q.append(
        [answer([dict(FOOD, sodiumMg=5)], safePhotos=True, photoText="餐前，约一碗")]
    )
    data = query(kind="meal", text="午餐一碗", epoch=epoch, chatPhotos="1")
    result = c.post(TURNS, files=[photo()], data=data)
    assert result.status_code == 200, result.text
    task = result.json()
    display = task["result"]["display"]
    assert display["exchange"]["photoCount"] == 1
    assert "data:image" not in result.text and "image_url" not in result.text
    tid = display["photoTurn"]
    assert len(c.get(CHAT_DAY).json()["turns"]) == 1
    url = f"{CHAT}/photo?day={DAY}&id={tid}&index=0"
    assert c.get(url).status_code == 200 and b.get(url).status_code == 404
    if revoke:
        c.post("/api/contribution", json={"enabled": False}).raise_for_status()
    assert_confirmed(c, task)
    with store.connection() as db:
        for table in ("contributions", "sample_images"):
            assert db.execute("select count(*) from " + table).fetchone()[0] == int(
                not revoke
            )
        assert not db.execute("select count(*) from agent_outbox").fetchone()[0]
        assert (
            db.execute("select expires from media where id=?", (tid,)).fetchone()[0]
            > time.time() + 86000
        )
    assert c.get(url).status_code == 200
    with store.transaction() as db:
        db.execute("update media set expires=1")
    assert c.get(url).status_code == 404


def test_export_error_never_replays_commit(writable, monkeypatch):
    from daybites.infrastructure import outbox

    c, _, store = writable[:3]
    c.post(
        "/api/contribution", json={"enabled": True, "wording": False}
    ).raise_for_status()
    epoch = c.get(LEDGER).json()["contributionEpoch"]
    initial = outbox.publish

    def unavailable(store):
        raise OSError("offline")

    monkeypatch.setattr(outbox, "publish", unavailable)
    task = propose(
        c, draft(sample={"epoch": epoch, "hasImages": False, "text": "午餐"})
    )
    body = show(c, task)
    receipt = assert_confirmed(c, task, body)
    with store.connection() as db:
        assert db.execute("select count(*) from agent_outbox").fetchone()[0] == 1
        sample = json.loads(
            db.execute("select payload from contributions").fetchone()[0]
        )
        assert sample["original"] is None
    monkeypatch.setattr(outbox, "publish", initial)
    assert assert_confirmed(c, task, body) == receipt
    with store.connection() as db:
        assert not db.execute("select count(*) from agent_outbox").fetchone()[0]
        assert db.execute("select count(*) from mutations").fetchone()[0] == 1


def test_receipt_amount_with_single_photo(writable):
    c, _, _, q, _, _ = writable
    noodle = item(
        "双椒鸡捞面",
        amount=400,
        nutrition={
            "kcal": 690,
            "carbs": 75,
            "protein": 32,
            "fat": 29,
            "sodiumMg": 1000,
        },
    )
    initial = propose(c, draft(noodle, meal="dinner"))
    assert_confirmed(c, initial)
    q.append(
        [
            answer(
                [],
                action="keep",
                photoText="双椒鸡捞面餐后剩下辣椒、蒜片和少量面条",
                leftoverGrams=100,
            )
        ]
    )
    result = c.post(
        TURNS, files=[photo()], data=query(kind="meal", text="", chatPhotos="1")
    )
    assert result.status_code == 200, result.text
    task = result.json()
    display = task["result"]["display"]
    assert display["operation"] == "edit" and "change" not in display
    assert display["rows"][0]["after"]["amount"] == 300
    assert display["rows"][0]["after"]["nutrition"]["kcal"] == 517.5
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 400
    assert_confirmed(c, task)
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 300


@pytest.mark.parametrize("mode", ["cancel", "logout", "timeout"])
def test_interrupted_usage_without_chat_or_media(writable, mode):
    from threading import Event

    from test_agent import FOOD

    c, _, store, q, _, _ = writable
    dispatched, release = Event(), Event()

    async def slow(*_):
        dispatched.set()
        while not release.is_set():
            await asyncio.sleep(0.01)
        if mode == "timeout":
            raise TimeoutError
        return Response.model_validate(
            {
                **answer([FOOD], safePhotos=True, photoText="一份餐食"),
                "usage": {"prompt_tokens": 79, "completion_tokens": 17},
            }
        )

    q.append(slow)
    data = query(kind="meal", text="按图估算", chatPhotos="1")
    try:
        pending = (
            c.post(
                TURNS, data=data, files=[photo()], headers={"Prefer": "respond-async"}
            )
            .raise_for_status()
            .json()
        )
        assert dispatched.wait(3)
        with store.connection() as db:
            assert db.execute("SELECT missing FROM usage").fetchone()[0] == 1
        if mode == "logout":
            c.delete(SESSION).raise_for_status()
        if mode == "cancel":
            c.post(
                path(pending) + "/cancel",
                json={"expectedVersion": pending["version"], "requestId": uid()},
            ).raise_for_status()
    finally:
        release.set()
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        with store.connection() as db:
            run = json.loads(db.execute("SELECT payload FROM agent_runs").fetchone()[0])
        if run.get("end"):
            break
        time.sleep(0.02)
    assert run.get("end"), run
    with store.connection() as db:
        for name in [
            "chat",
            "media",
            "sample_images",
            "staging",
            "agent_proposals",
            "mutations",
        ]:
            assert not db.execute("SELECT 1 FROM " + name).fetchone()
        status = json.loads(
            db.execute("SELECT payload FROM agent_tasks").fetchone()[0]
        )["state"]
        assert status == ("cancelled" if mode == "cancel" else "failed")
        rows = [tuple(r) for r in db.execute("SELECT input,output,missing FROM usage")]
        assert rows == ([(0, 0, 1)] if mode == "timeout" else [(79, 17, 0)])
        assert db.execute("SELECT sum(n) FROM reservations").fetchone()[0] == 1
        assert (
            run["status"]
            == {
                "logout": "authentication_required",
                "cancel": "cancelled",
                "timeout": "deadline",
            }[mode]
        )


def test_media_and_chat_commit_as_one(writable, monkeypatch):
    from test_agent import FOOD

    from daybites.application import proposals

    c, _, store, q, _, calls = writable
    c.post(
        "/api/contribution", json={"enabled": True, "wording": True}
    ).raise_for_status()
    epoch = c.get(LEDGER).json()["contributionEpoch"]
    q.append([answer([dict(FOOD, sodiumMg=5)], safePhotos=True, photoText="一份餐食")])

    def fail(*args, **kw):
        raise ValueError("synthetic failure")

    monkeypatch.setattr(proposals, "store_exchange", fail)
    r = c.post(
        TURNS,
        data=query(kind="meal", text="午餐一碗", epoch=epoch, chatPhotos="1"),
        files=[photo()],
    )
    assert r.status_code == 400
    with store.connection() as db:
        for name in [
            "chat",
            "media",
            "sample_images",
            "staging",
            "agent_proposals",
            "mutations",
        ]:
            assert not db.execute("SELECT 1 FROM " + name).fetchone()
        assert db.execute("SELECT count(*) FROM usage").fetchone()[0] == len(calls) > 0
        assert db.execute("SELECT sum(n) FROM reservations").fetchone()[0] == 1


@pytest.mark.parametrize("restore", ["enabled", "disabled", "changed"])
def test_sample_provenance_on_reconnect(writable, restore):
    from test_agent import FOOD

    c, _, store, q, _, _ = writable

    def consent(enabled):
        c.post(
            "/api/contribution", json={"enabled": enabled, "wording": enabled}
        ).raise_for_status()

    consent(True)
    epoch = c.get(LEDGER).json()["contributionEpoch"]
    q.append([answer([dict(FOOD, sodiumMg=5)], safePhotos=True, photoText="一份餐食")])
    t = (
        c.post(
            TURNS,
            data=query(kind="meal", text="午餐一碗", epoch=epoch, chatPhotos="1"),
            files=[photo()],
        )
        .raise_for_status()
        .json()
    )
    got = c.get(path(t)).json()["result"]["display"]
    assert "sample" not in got
    if restore != "enabled":
        consent(False)
        if restore == "changed":
            consent(True)
    task = propose(c, draft(*got["foods"], parent=t, meal="dinner"))
    assert_confirmed(c, task)
    with store.connection() as db:
        for name in ("contributions", "sample_images"):
            assert db.execute("select count(*) from " + name).fetchone()[0] == int(
                restore == "enabled"
            )


@pytest.mark.parametrize("key", ["pack", "pack_version", "policy"])
def test_future_task_can_only_be_read_or_cancelled(writable, key):
    c, _, store = writable[:3]
    task = propose(c, draft())
    seen = show(c, task)
    with store.transaction() as db:
        data = json.loads(db.execute("select payload from agent_tasks").fetchone()[0])
        assert key in data
        data[key] = "unsupported-version"
        db.execute("update agent_tasks set payload=?", (json.dumps(data),))
    assert confirm(c, task, seen).status_code == 409
    assert c.post(PROPOSE, json=draft(parent=task)).status_code == 409
    assert c.get(path(task)).json()["version"] == task["version"]
    assert (
        c.post(
            path(task) + "/cancel",
            json={"expectedVersion": task["version"], "requestId": uid()},
        ).json()["status"]
        == "cancelled"
    )
    assert not c.get(LEDGER).json()["entries"]


def test_old_traffic_expires_dormant_assignment(writable):
    c, _, store, _, flags, _ = writable
    old = propose(c, draft())
    flags["runtime_assignment"] = "v1"
    with store.transaction() as db:
        db.execute("update agent_tasks set expires=1")
    c.get(CHAT_DAY, headers={"X-DayBites-Runtime": "1"}).raise_for_status()
    assert c.get(path(old)).status_code == 404


def test_multimodal_budget_counts_text_and_each_image():
    from daybites.infrastructure.provider import estimate_units

    def img(size):
        return {"type": "image_url", "image_url": {"url": "x" * size}}

    prompt = [
        {
            "role": "user",
            "content": [{"type": "text", "text": "字" * 5000}, img(15000), img(150000)],
        }
    ]
    assert 9096 < estimate_units(prompt) < 9300
    assert estimate_units(img(1)) == estimate_units(img(150000)) == 2048
