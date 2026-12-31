import asyncio
import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from daybites.api import app
from daybites.context import history
from daybites.harness import Harness, Policy
from daybites.model import ChatModel, ModelError, Replay
from daybites.schema import Request, Snapshot, Turn

GOLD = json.loads(Path(__file__).with_name("golden.json").read_text())
DAY = "2026-12-21"
BASE = {"text": "米饭100克", "day": DAY, "windowDay": DAY}
FOOD = {
    "name": "米饭",
    "unit": "g",
    "amount": 100,
    "kcal": [100, 120],
    "protein": [2, 4],
    "carbs": 24,
    "fat": 0.4,
    "fiberG": 1,
}


def request(method, url, **kwargs):
    async def send():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            return await client.request(method, url, **kwargs)

    return asyncio.run(send())


def answer(foods=None, action="update", **extra):
    body = {
        "action": action,
        "reply": "请核对",
        "foods": [FOOD] if foods is None else foods,
        **extra,
    }
    return {"message": {"content": json.dumps(body, ensure_ascii=False)}}


def call(name="get_goals", args=None):
    return {
        "message": {
            "tool_calls": [
                {
                    "id": "x",
                    "function": {"name": name, "arguments": json.dumps(args or {})},
                }
            ]
        }
    }


def run(*steps, snapshot=None, **fields):
    return request(
        "POST",
        "/lab/replay",
        json={
            "request": {**BASE, **fields},
            "snapshot": snapshot or {},
            "responses": steps,
        },
    )


@pytest.mark.parametrize("case", GOLD)
def test_ts_context(case):
    res = request(
        "POST", "/lab/context", json={k: case[k] for k in ("request", "snapshot")}
    )
    assert res.status_code == 200
    assert res.json() == case["expected"]


def test_complete_turns_with_surrogate_pairs():
    day = date.fromisoformat(DAY)
    t = Turn(day=day, ask="🍎", answer="0")
    line = history([t], [], day)
    assert history([t], [], day, len(line) + 1) == ""
    assert history([t, t], [], day, len(line) + 2) == line


def test_unknown_not_zero():
    row = GOLD[0]["snapshot"]["entries"][0]
    data = request(
        "POST",
        "/lab/context",
        json={"request": GOLD[0]["request"], "snapshot": {"entries": [row]}},
    ).json()
    assert data["当日汇总"]["已知合计"]["sodiumMg"] is None
    assert data["当日汇总"]["已知合计"]["fiberG"] == 0


@pytest.mark.parametrize(
    "text", ["今天还差多少蛋白质？", "如果换成馒头会怎样", "今天的饮食总结"]
)
def test_question_protects_draft(text):
    data = run(answer(), text=text).json()
    assert data["action"] == "keep" and not data["foods"]


def test_estimates():
    data = run(
        answer([dict(FOOD, name="燕麦")]),
        text="燕麦100克",
        snapshot={"kcalPercent": 75, "proteinPercent": 25},
    ).json()
    n = data["foods"][0]["nutrition"]
    assert (n["kcal"], n["protein"], n["sodiumMg"]) == (115, 2.5, None)


def test_no_writes():
    assert run(answer(action="revise")).json()["action"] == "keep"
    assert request("POST", "/api/ledger", json={}).status_code == 404
    assert request("GET", "/health").json() == {
        "writes": False,
        "mode": "replay",
        "network_model": False,
    }


def test_multi():
    text = "早饭没吃，中午米饭，晚餐面包，练后蛋白粉"
    correct = [
        {**FOOD, "name": name, "meal": meal}
        for meal, name in zip(("lunch", "dinner", "snack"), ("米饭", "面包", "蛋白粉"))
    ]
    ok = {"message": {"content": '{"ok":true}'}}
    assert (
        run(answer([{**f, "meal": "snack"} for f in correct]), ok, text=text).json()[
            "action"
        ]
        == "keep"
    )
    data = run(answer(), answer(correct), text=text).json()
    assert data["audit"] == "adjusted"
    assert [f["mealHint"] for f in data["foods"]] == ["lunch", "dinner", "snack"]


def test_bad_audit_keeps_draft_with_warning():
    data = run(answer(), {"message": {"content": "broken"}}, photos=["/9j/"]).json()
    assert data["audit"] == "check" and data["foods"][0]["amount"] == 100


def test_order_photo():
    data = run(answer(orderItems=["面包"]), text="", photos=["/9j/"]).json()
    assert data["action"] == "keep"


def test_tool_limits():
    assert run(call(), call(), call(), answer()).status_code == 200
    assert run(call(), call(), call(), call(), answer()).status_code == 422
    assert run(call(), answer(), photos=["/9j/"]).status_code == 422
    duplicate = call()
    duplicate["message"]["tool_calls"] *= 2
    assert run(duplicate, answer()).status_code == 422


def test_validation_and_errors():
    for res in (
        run(answer(), photos=["invalid"]),
        run(answer(), answer()),
        run(answer([{**FOOD, "kcal": [200, 2]}])),
        run(answer(), day="2026-12-22"),
        run(answer(), text="z" * 2401),
    ):
        assert res.status_code == 422
        assert "zzz" not in res.text


def test_chat_model_mock_roundtrip():
    requests = []

    def handler(request):
        assert request.url.host == "api.deepseek.com"
        body = json.loads(request.content)
        requests.append(body)
        sent = [
            call("propose_changes"),
            call("get_records", {"day": "2026-12-20"}),
            answer([], action="keep"),
        ]
        return httpx.Response(
            200,
            json={
                "choices": [sent[len(requests) - 1]],
                "usage": {"prompt_tokens": 22, "completion_tokens": 7},
            },
        )

    adapter = ChatModel(
        "mock", SecretStr("fixture"), httpx.MockTransport(handler), provider="deepseek"
    )
    result = asyncio.run(
        Harness(adapter).run(Request(**BASE), Snapshot(**GOLD[0]["snapshot"]))
    )
    assert (
        len(requests) == 3
        and sum(t["usage"]["prompt_tokens"] for t in result["trace"]) == 66
    )
    assert "propose_changes" not in str(requests[0]["tools"])
    assert not json.loads(requests[0]["messages"][1]["content"])["允许改账"]
    assert "工具未开放" in requests[1]["messages"][-1]["content"]
    rows = json.loads(requests[2]["messages"][-1]["content"])["items"]
    assert [x["row"] for x in rows] == [1, 2]
    assert "米饭" not in str(result["trace"])


def test_timeout():
    class Slow:
        async def generate(self, *args):
            await asyncio.sleep(1)

    with pytest.raises(TimeoutError):
        asyncio.run(
            Harness(Slow(), Policy(seconds=0.005)).run(Request(**BASE), Snapshot())
        )


def test_incomplete_replay():
    with pytest.raises(ModelError):
        asyncio.run(Harness(Replay([])).run(Request(**BASE), Snapshot()))


def test_tool_scope_and_week_gaps():
    from daybites.model import Call
    from daybites.tools import execute

    def invoke(name, args):
        return json.loads(
            execute(
                Call.model_validate(call(name, args)["message"]["tool_calls"][0]),
                Snapshot(**GOLD[0]["snapshot"]),
                date.fromisoformat(DAY),
            )
        )

    assert "error" in invoke("get_records", {"day": "2026-12-22"})
    assert "error" in invoke("get_records", {"day": DAY, "account": "other"})
    assert (
        len(invoke("get_records", {"day": "2026-12-20", "meal": "snack"})["items"]) == 2
    )
    week = invoke("get_week", {})
    assert len(week) == 7 and week[-1]["已知合计"] is None
    assert invoke("get_goals", {})["goals"]["protein"] == 100


def test_audit_honors_cancel():
    class Cancel:
        async def generate(self, stage, *args):
            if stage == "audit":
                raise asyncio.CancelledError
            from daybites.model import Response

            return Response.model_validate(answer())

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(Harness(Cancel()).run(Request(**BASE, photos=["/9j/"]), Snapshot()))


def test_mock_cannot_redirect():
    def redirect(req):
        return httpx.Response(302, headers={"Location": "https://example.invalid"})

    adapter = ChatModel(
        "mock", SecretStr("fixture"), httpx.MockTransport(redirect), provider="openai"
    )
    with pytest.raises(ModelError, match="model request failed"):
        asyncio.run(Harness(adapter).run(Request(**BASE), Snapshot()))


def test_interleaved_snapshots():
    async def pair():
        cases = [
            {"request": BASE, "snapshot": {"habits": [word]}}
            for word in ("早餐不喝汤", "吃鸡腿去皮")
        ]
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            results = await asyncio.gather(
                *(c.post("/lab/context", json=x) for x in cases)
            )
        for case, res in zip(cases, results, strict=True):
            assert res.json()["已确认饮食习惯"] == case["snapshot"]["habits"]

    asyncio.run(pair())
