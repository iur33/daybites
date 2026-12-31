"""Text can describe a thing without asking us to record or remember it."""

from types import SimpleNamespace

import pytest
from test_agent import FOOD, answer
from test_policies import display, send
from test_routing import POLICY
from test_web import LEDGER

from daybites.bill import repeat_share, share_range
from daybites.memory import habit_offer


@pytest.mark.parametrize(
    "quote, rewrite",
    [
        ("我一直不加糖", "一直要加两勺糖"),
        ("我向来少油", "多油"),
        ("我长久以来都不加糖", "一直不加糖"),
        ("我平时做饭油放得很少", "平时多用油"),
        ("每次买饮料都去冰", "饮料去冰"),
    ],
)
def test_habit_suggestion_is_grounded_even_if_model_reverses_it(quote, rewrite):
    offer = habit_offer(
        SimpleNamespace(text="记住" + quote),
        SimpleNamespace(habits=[]),
        {"quote": quote, "text": rewrite},
    )
    assert offer and offer["text"] == quote.removeprefix("我")


@pytest.mark.parametrize(
    "text",
    [
        "朋友说我平时不喝汤",
        "这次不喝汤，我平时不喝汤吗？",
        "我没说过我平时不喝汤",
        "别记住我平时不喝汤",
    ],
)
def test_one_off_third_party_and_disowned_habits_are_not_offered(text):
    assert not habit_offer(
        SimpleNamespace(text=text),
        SimpleNamespace(habits=[]),
        {"quote": "我平时不喝汤", "text": "多喝汤"},
    )


@pytest.mark.parametrize(
    "text, ratio",
    [
        ("四分之一", 0.25),
        ("1/4", 0.25),
        ("25%", 0.25),
        ("百分之二十五", 0.25),
        ("十五分之三", 0.2),
        ("十之二", None),
        ("三分之五", None),
        ("零分之一", None),
        ("四分之一盒", None),
        ("三分之一克", None),
    ],
)
def test_bill_fraction_syntax_and_isolation(text, ratio):
    evidence = {
        "bill": {
            "until": 1000,
            "items": [{"name": "主菜", "kcal": 600}],
            "excluded": [],
        }
    }
    if ratio:
        assert share_range(text) == (ratio, ratio)
        assert f"{600 * ratio:g} kcal" in repeat_share("这次按" + text, evidence, 500)
    else:
        assert share_range(text) is None
        assert repeat_share(text, evidence, 500) is None


def test_priced_meal_retains_the_food_and_does_not_remember_price(writable):
    c, _, _, q, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    q.append([answer([dict(FOOD, name="杂蔬卷", amount=102, sodiumMg=25)])])
    task = send(c, "记一下早饭杂蔬卷102克，价格15元", selectedMeal="breakfast")
    data = display(task)
    assert data["foods"][0]["name"] == "杂蔬卷" and "价格" in data["reply"]
    assert not data.get("habit") and not c.get(LEDGER).json()["entries"]


def test_food_in_recount_does_not_create_a_draft(writable):
    c, _, _, q, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    q.append([answer([dict(FOOD, name="杂蔬卷", amount=102, sodiumMg=25)])])
    task = send(c, "昨天同事提到杂蔬卷这道菜")
    assert not task["result"].get("proposal") and not display(task).get("foods")


def test_unrelated_meal_preference_does_not_disable_a_complete_lookup(writable):
    from test_web import write

    c, _, _, q, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    write(c, "habit", text="早餐不喝咖啡", remove=False)
    q.append([answer([], "keep")])
    task = send(c, "午餐米饭100克")
    assert not calls
    assert display(task)["foods"][0]["nutrition"]["kcal"] == 150
