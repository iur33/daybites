"""Read an independent total mid-choice without consuming the pending operation."""

import pytest
from test_agent import answer
from test_policies import amount, display, send
from test_routing import POLICY
from test_web import LEDGER, item, save

from daybites.agent.clarification import independent_total


@pytest.mark.parametrize(
    ("choice", "summary"),
    [
        ("第二份，不过我想先看看总热量", "热量合计 330 kcal"),
        ("第一项，但我想先看看全天的总热量", "热量合计 330 kcal"),
        ("更重的那份，顺便问一下午餐蛋白质一共多少", "蛋白质合计 4 g"),
        ("选2，不过想先查一下全天的碳水总量", "碳水合计 75 g"),
    ],
)
def test_number_then_ledger_total_does_not_consume_choice(writable, choice, summary):
    c, _, _, queue, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    menu = [
        item("米糕", amount=100),
        item("米糕", amount=150),
        item("青菜", amount=73),
    ]
    c.post(LEDGER, json=save(*menu[:2])).raise_for_status()
    c.post(LEDGER, json=save(menu[2], meal="dinner")).raise_for_status()
    parent = send(c, "午餐米糕实际是63克")
    assert parent["status"] == "waiting_input"
    before = len(calls)
    queue.append([answer([], action="keep", reply="没有核对账本")])
    side = send(c, choice, parent)
    assert summary in display(side)["reply"]
    assert len(calls) == before
    assert display(side)["preserveTask"]
    assert amount(send(c, "第二份", parent)) == 63
    entries = c.get(LEDGER).json()["entries"]
    assert sorted(row["amount"] for row in entries) == [73, 100, 150]


@pytest.mark.parametrize(
    "message",
    [
        "第二份，但先看看它的总热量",
        "第二份，先看看这份的热量",
        "第二份，改到100克，算一下总热量",
        "第三份，不过先看看总热量",
        "第二份，但我想先看看改完后全天总热量",
        "第二份的总热量多少",
    ],
)
def test_never_substitute_the_whole_day_for_a_specific_item(message):
    pairs = [(None, item("鸡蛋")), (None, item("鸡蛋", amount=75))]
    assert independent_total(pairs, message) is None
