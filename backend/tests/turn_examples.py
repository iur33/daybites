"""Shared server-side inputs and checks for multi-turn meal corrections."""

from test_agent import answer
from test_policies import send
from test_web import LEDGER, item, save


def grams(n=80, row=1):
    return answer([], "revise", rows=[row], revision={"op": "grams", "amount": n})


def move(row):
    return answer([], "revise", rows=[row], revision={"op": "move", "meal": "dinner"})


def unchanged(c):
    assert [r["amount"] for r in c.get(LEDGER).json()["entries"]] == [100, 70]


def choose(c):
    c.post(LEDGER, json=save(item("麦片", amount=164))).raise_for_status()
    task = send(c, "把午餐麦片改成81克")
    assert task["status"] == "waiting_input"
    return task
