import sqlite3
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_agent import DAY, FOOD, answer, call
from test_phase2 import YDAY, step

from daybites.database import Sandbox
from daybites.lab import create_app


@pytest.fixture
def lab(tmp_path):
    store = Sandbox(tmp_path)
    with TestClient(create_app(store)) as c:
        a = c.post("/accounts").json()
        c.headers["Authorization"] = "Bearer " + a["token"]
        yield c, a, store


def body(*responses, text="午餐米饭100克", **kwargs):
    return {
        "text": text,
        "requestId": uuid4().hex,
        "day": DAY,
        "windowDay": DAY,
        "responses": responses or [answer([{**FOOD, "meal": "lunch"}])],
        **kwargs,
    }


def send(c, *responses, **kwargs):
    return (
        c.post("/turns", json=body(*responses, **kwargs))
        .raise_for_status()
        .json()["id"]
    )


def confirm(c, tid, **options):
    return c.post(f"/turns/{tid}/confirm", json=options)


def ledger(c, day=DAY):
    return c.get("/ledger/" + day).json()["已入账明细"]


def usage(c):
    return c.get("/me").json()["usage"]


def consent(c, share=True, wording=True):
    c.put("/consent", json={"share": share, "wording": wording}).raise_for_status()


def test_restart_isolation(lab):
    c, a, store = lab
    tid = send(c)
    assert ledger(c) == []
    b = c.post("/accounts").json()
    c.headers["Authorization"] = "Bearer " + b["token"]
    assert confirm(c, tid).status_code == 404
    assert c.post("/turns", json=body(parent=tid)).status_code == 404
    assert usage(c)["missing"] == 0
    assert c.post("/logout").is_success
    assert c.get("/me").status_code == 401
    token = c.post("/login", json={"code": a["code"]}).json()["token"]
    c.headers["Authorization"] = "Bearer " + token
    confirm(c, tid).raise_for_status()
    with TestClient(create_app(Sandbox(store.path.parent))) as other:
        other.headers.update(c.headers)
        assert ledger(other)[0]["名称"] == "米饭"
        other.headers["Authorization"] = (
            "Bearer " + other.post("/login", json={"code": b["code"]}).json()["token"]
        )
        assert ledger(other) == []


def test_reject_foreign_db(tmp_path):
    path = tmp_path / "daybites-phase3-test.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("create table unrelated(id integer)")
    before = path.read_bytes()
    with pytest.raises(ValueError):
        Sandbox(tmp_path)
    assert path.read_bytes() == before


def test_retry_concurrent(lab):
    c, _, _ = lab
    req = body()
    with ThreadPoolExecutor(4) as pool:
        ids = list(
            pool.map(lambda _: c.post("/turns", json=req).json()["id"], range(4))
        )
        assert len(set(ids)) == 1
        results = list(pool.map(lambda tid: confirm(c, tid).json()["entryIds"], ids))
        assert results.count(results[0]) == 4
    assert len(ledger(c)) == 1 and usage(c)["missing"] == 1
    assert c.post("/turns", json={**req, "text": "不同"}).status_code == 409
    assert confirm(c, ids[0], meal="dinner").status_code == 409


def test_meter(lab):
    c, _, _ = lab
    first = {
        **call(),
        "usage": {
            "prompt_tokens": 100,
            "prompt_cache_hit_tokens": 10,
            "completion_tokens": 30,
        },
    }
    second = {
        **answer(),
        "usage": {
            "prompt_tokens": 50,
            "prompt_tokens_details": {"cached_tokens": 15},
            "completion_tokens": 4,
        },
    }
    third = {**step("supplement", foods=[]), "usage": {"prompt_tokens": 50}}
    tid = send(c, first, second, third)
    assert usage(c) == {
        "requests": 2,
        "input": 150,
        "output": 34,
        "cached": 25,
        "total": 184,
        "missing": 1,
        "yuan": None,
    }
    c.post(f"/turns/{tid}/discard").raise_for_status()
    assert confirm(c, tid).status_code == 409
    assert c.post("/turns", json=body(first)).status_code == 422
    assert usage(c)["total"] == 184 and ledger(c) == []


def test_rollback_duplicate(lab):
    c, _, _ = lab
    consent(c)
    tid = send(c)
    assert confirm(c, tid, accept=[42]).status_code == 422
    assert ledger(c) == [] and c.get("/samples").json() == []
    confirm(c, tid).raise_for_status()
    another = send(c)
    assert confirm(c, another).status_code == 409
    confirm(c, another, allowDuplicates=True).raise_for_status()
    assert len(ledger(c)) == 2


def test_samples_corrections(lab):
    c, _, _ = lab
    consent(c)
    original = send(c)
    corrected = send(
        c,
        answer([{**FOOD, "meal": "lunch", "amount": 120}]),
        {"message": {"content": '{"ok":true}'}},
        text="米饭改成120克",
        parent=original,
    )
    assert confirm(c, original).status_code == 409
    confirm(c, corrected).raise_for_status()
    samples = c.get("/samples").json()
    assert len(samples) == 1 and samples[0]["inputs"] == [
        "午餐米饭100克",
        "米饭改成120克",
    ]
    assert samples[0]["labels"][0]["amount"] == 120
    edit = send(
        c,
        answer([], action="revise", rows=[1], revision={"op": "grams", "amount": 60}),
        text="午餐米饭改成60克",
    )
    confirm(c, edit).raise_for_status()
    assert c.get("/samples").json()[0]["labels"][0]["amount"] == 60
    consent(c, wording=False)
    assert c.get("/samples").json()[0]["inputs"] is None
    remove = send(
        c,
        answer([], action="revise", rows=[1], revision={"op": "delete"}),
        text="删除午餐米饭",
    )
    confirm(c, remove).raise_for_status()
    assert c.get("/samples").json() == [] and ledger(c) == []


def test_no_backfill(lab):
    c, _, _ = lab
    tid = send(c)
    consent(c)
    confirm(c, tid).raise_for_status()
    assert c.get("/samples").json() == []
    pending = send(c)
    consent(c, False, False)
    consent(c)
    confirm(c, pending, allowDuplicates=True).raise_for_status()
    assert c.get("/samples").json() == []
    confirm(c, send(c), allowDuplicates=True).raise_for_status()
    assert len(c.get("/samples").json()) == 1
    consent(c, False, False)
    consent(c)
    assert c.get("/samples").json() == []


def test_batch_stale(lab):
    c, _, _ = lab
    confirm(c, send(c, day=YDAY)).raise_for_status()

    def move():
        return send(
            c,
            call("get_records", {"day": YDAY}),
            call(
                "propose_changes",
                {
                    "changes": [
                        {"day": YDAY, "row": 1, "toDay": DAY, "toMeal": "dinner"}
                    ]
                },
            ),
            answer([], action="keep"),
            text="昨天午餐移到今天晚餐",
        )

    tid = move()
    confirm(c, send(c)).raise_for_status()
    assert confirm(c, tid).status_code == 409
    assert len(ledger(c, YDAY)) == 1
    confirm(c, move()).raise_for_status()
    assert not ledger(c, YDAY) and {e["餐次"] for e in ledger(c)} == {"午餐", "晚餐"}


def test_offers(lab):
    c, _, _ = lab
    quote = "我平时吃鸡腿都去皮"
    tid = send(
        c,
        answer(
            [{**FOOD, "dish": "new", "name": "鸡腿"}],
            habit={"quote": quote, "text": "鸡腿去皮"},
        ),
        text=quote,
    )
    assert not c.get("/me").json()["memory"]["habits"]
    assert confirm(c, tid, accept=[0]).status_code == 422
    confirm(c, tid, meal="lunch", accept=[0]).raise_for_status()
    memory = c.get("/me").json()["memory"]
    assert memory["habits"] == ["鸡腿去皮"] and not memory["dishes"]


def test_no_photo_collection(lab):
    c, _, store = lab
    consent(c)
    tid = send(c, answer(), {"message": {"content": '{"ok":true}'}}, photos=["/9j/"])
    confirm(c, tid, meal="dinner").raise_for_status()
    assert c.get("/samples").json() == []
    assert b"/9j/" not in store.path.read_bytes()


def test_resume(lab):
    c, _, store = lab
    tid = send(c)
    with TestClient(create_app(Sandbox(store.path.parent))) as other:
        other.headers.update(c.headers)
        saved = other.get("/pending").json()
        assert saved[0]["id"] == tid and saved[0]["foods"][0]["name"] == "米饭"
        confirm(other, tid).raise_for_status()
        assert c.get("/pending").json() == []
        assert len(ledger(c)) == 1


def test_label_then_use(lab):
    from test_phase2 import LABEL

    c, _, _ = lab
    tid = send(
        c,
        answer([], action="keep", hasLabel=True),
        step("verifyLabel", **LABEL),
        text="米饭每100克418.4kJ，碳水23g，蛋白质2g，脂肪0g，钠15mg",
    )
    assert not c.get("/me").json()["memory"]["products"]
    confirm(c, tid, accept=[0]).raise_for_status()
    assert ledger(c) == []
    confirm(c, send(c)).raise_for_status()
    assert ledger(c)[0]["kcal"] == 100


def test_expired_token(lab):
    c, _, store = lab
    with store.transaction() as db:
        db.execute("UPDATE sessions SET expires=0")
    assert c.get("/pending").status_code == 401
    assert c.post("/turns", json=body()).status_code == 401


def test_batch_two_deletions(lab):
    c, _, _ = lab
    confirm(
        c,
        send(
            c,
            answer(
                [{**FOOD, "meal": "lunch"}, {**FOOD, "name": "面条", "meal": "lunch"}]
            ),
        ),
    ).raise_for_status()
    tid = send(
        c,
        answer([], action="revise", rows=[1, 2], revision={"op": "delete"}),
        text="删除午餐",
    )
    confirm(c, tid).raise_for_status()
    assert ledger(c) == []
