"""Keep a stated meal when an API client sends no meal picker value."""

import pytest
from test_agent import FOOD, answer
from test_policies import display, send
from test_routing import POLICY
from test_web import LEDGER

from daybites.agent.utterance import stated_meal


@pytest.mark.parametrize(
    "text,expected",
    [
        ("新加一杯牛奶当夜宵", "snack"),
        ("不加糖牛奶当早饭", "breakfast"),
        ("炒面归到晚餐", "dinner"),
        ("补记昨天午饭面条", "lunch"),
        ("昨天宵夜喝了牛奶", "snack"),
        ("中午煎鸡蛋", "lunch"),
        ("吃午餐肉", None),
        ("面包不要算作午餐", None),
        ("不拿水果当早餐", None),
        ("水果当作晚餐吗？", None),
        ("午餐米饭，水果记为加餐", None),
    ],
)
def test_single_marker(text, expected):
    assert stated_meal(text) == expected


@pytest.mark.parametrize(
    "options,expected",
    [({}, "snack"), ({"selectedMeal": "dinner"}, "dinner")],
)
def test_new_draft_has_a_meal_without_overriding_the_explicit_picker(
    writable, options, expected
):
    c, _, _, queue, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    queue.append(
        [
            answer([{**FOOD, "name": "面包"}]),
            {"stage": "audit", "message": {"content": '{"ok":true}'}},
        ]
    )
    result = display(send(c, "刚吃了片面包当宵夜", **options))
    assert result["meal"] == expected
    assert not c.get(LEDGER).json()["entries"]
