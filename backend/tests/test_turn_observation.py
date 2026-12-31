"""Verify context selection and bounded diagnostics on disposable local records."""

import json
from types import SimpleNamespace

import pytest
from test_agent import FOOD, answer, call
from test_ops import summary
from test_policies import display, send, trace_review
from test_routing import POLICY
from test_runtime_web import assert_confirmed, draft, path, propose, show
from test_web import DAY, LEDGER, item, save

from agent_core.contracts import Principal
from daybites.agent.evidence import project, utf16
from daybites.context import build
from daybites.schema import Request, Snapshot, Turn


@pytest.mark.parametrize("detached", [False, True])
@pytest.mark.parametrize("isolated", [False, True])
def test_long_history_keeps_bound_turns_in_order_within_the_real_prompt(
    detached, isolated
):
    owner = Principal(owner="local", session="local", capabilities={"read"})
    context = SimpleNamespace(actor=owner, rt=SimpleNamespace(clock=lambda: 100))
    task = SimpleNamespace(
        id="this", version=1, conversation=DAY, workspace={"photoDraft": isolated}
    )
    execution = SimpleNamespace(
        scope=context,
        task=task,
        features={"routing"},
        aside=task if detached else None,
        context_stats={},
        projection=None,
    )
    req = Request(text="再核对这两项", day=DAY, windowDay=DAY)
    turns = [
        Turn(
            id=str(i),
            day=DAY,
            ask=str(i),
            answer="🥗" * 600,
            photoText="菜品" if i == 7 else None,
        )
        for i in range(140)
    ]
    other = Turn(id="earlier", day="2001-01-01", ask="outside", answer="outside")
    ctx = Snapshot(saved=[other, *turns])
    meta = {
        t.id: (
            "this" if t.ask in {"2", "59"} else "away",
            {},
            99 if t.ask == "15" else 150,
        )
        for t in turns
    }
    project(ctx, req, execution, meta, explicit="7")
    output = build(req, ctx)["当天对话"]
    numbers = [int(json.loads(s)["用户"]) for s in output.splitlines()]
    stats = execution.context_stats
    assert numbers == sorted(set(numbers))
    assert {2, 7, 59} <= set(numbers) and 15 not in numbers
    assert stats["historyKept"] == len(numbers)
    assert stats["historyUnits"] == utf16(output) + 1 <= 72000
    if isolated and not detached:
        assert numbers == [2, 7, 59]
    else:
        assert numbers[-8:] == list(range(132, 140))
        assert stats["historyDropped"] > 32
        assert len(numbers) + stats["historyDropped"] == 139
    assert all(json.loads(line)["回复"] == "🥗" * 600 for line in output.splitlines())


def test_read_propose_reload_confirm_is_one_measured_operation(writable):
    c, _, store, queue, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    c.post(LEDGER, json=save(item("主菜"), item("配菜", amount=50))).raise_for_status()
    queue.append(
        [
            call("get_records", {"day": DAY}),
            call("propose_changes", {"changes": [{"day": DAY, "row": 1, "grams": 75}]}),
            answer([], "keep"),
        ]
    )
    text = "配菜别动，把午餐主菜调到75克，再算算今天蛋白质一共多少"
    task = send(c, text, ask=text, routingClient="1")
    assert "按预览计算" in display(task)["reply"]
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 100
    view = c.get(path(task)).raise_for_status().json()
    assert view["result"]["proposal"] == task["result"]["proposal"]
    proof = show(c, view)
    assert_confirmed(c, view, proof)
    assert_confirmed(c, view, proof)
    stats = summary(store.path)["byPolicy"][POLICY]["routing"]
    assert stats["proposals"] == {"committed": 1}
    assert stats["path"] == {"tool": 1}
    for count in (
        "guarded",
        "get_records",
        "propose_changes",
        "clientRouting",
        "presented",
        "summaryRequested",
        "summaryCompleted",
        "historyRuns",
    ):
        assert stats["counts"][count] == 1, count
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 75
    assert not any(
        token in json.dumps(stats, ensure_ascii=False)
        for token in (task["taskId"], task["turnId"], "主菜", "配菜")
    )
    assert len(calls) >= 2


def test_review_and_draft_counters_distinguish_denial_from_delivery(writable):
    c, _, store, queue, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    queue.append([answer([], "keep", photoText="SYNTHETIC_PRIVATE")])
    photo = display(send(c, "待核对", images=1, consult="1"))["photoTurn"]
    args = {
        "retryPhotoTurn": photo,
        "photoReviewConfirmed": photo,
        "routingClient": "1",
        "consult": "1",
    }
    queue.append([answer([], "keep")])
    send(c, "仅依据文字描述", **args)
    queue.append([trace_review(), answer([], "keep")])
    send(c, "确认数量", **args)
    base = propose(c, draft(item("鲜豆浆")))
    queue.append([answer([{**FOOD, "name": "鲜豆浆", "amount": 922}])])
    send(c, "鲜豆浆是80克，其他不变", base)
    data = summary(store.path)
    counts = data["byPolicy"][POLICY]["routing"]["counts"]
    assert counts["reviewRequested"] == 2
    assert (
        counts["reviewWithheld"]
        == counts["reviewCompleted"]
        == counts["reviewImages"]
        == 1
    )
    assert counts["patchRejected"] == 1
    assert photo not in json.dumps(data) and "SYNTHETIC_PRIVATE" not in json.dumps(data)
