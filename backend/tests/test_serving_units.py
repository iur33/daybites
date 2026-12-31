"""One serving unit from the current request through review and confirmation."""

from types import SimpleNamespace

import pytest
from test_agent import FOOD, answer, run
from test_phase2 import step
from test_policies import display, send
from test_routing import POLICY
from test_runtime_web import assert_confirmed, draft, propose
from test_web import LEDGER, item

from daybites.memory import Label
from daybites.prompts import MEAL_AUDIT, PROMPTS, SERVING_UNITS, meal_prompt
from daybites.verification import unit_conflicts

DRINK = dict(FOOD, name="燕麦饮", amount=160, unit="mL", category="drink", sodiumMg=32)
OK = {"message": {"content": '{"ok":true}'}}


@pytest.mark.parametrize("count", range(len(PROMPTS["evidence"])))
def test_recognition_and_review_agree_on_units(count):
    for prompt in (meal_prompt(count, count % 2 == 0), MEAL_AUDIT):
        assert prompt.count(SERVING_UNITS) == 1
        assert 'unit（固定为 "g"）' not in prompt
        assert "饮品也用 g" not in prompt


@pytest.mark.parametrize(
    "text,unit",
    [
        ("我喝了燕麦饮，约一百六十毫升", "mL"),
        ("午餐 160ML 燕麦饮", "mL"),
        ("燕麦饮160克", "g"),
        ("喝了燕麦饮，净重160g", "g"),
    ],
)
def test_wrong_unit_reuses_review_and_requires_real_correction(text, unit):
    good = answer([dict(DRINK, unit=unit)])
    bad = answer([dict(DRINK, unit="g" if unit == "mL" else "mL")])
    normal = run(good, text=text).json()
    assert [s["stage"] for s in normal["trace"]] == ["meal"]
    reviewed = run(bad, good, text=text).json()
    assert reviewed["audit"] == "adjusted"
    assert [s["stage"] for s in reviewed["trace"]] == ["meal", "audit"]
    assert reviewed["foods"][0]["unit"] == unit
    for review in (OK, bad, answer([dict(DRINK, name="其他")])):
        rejected = run(bad, review, text=text).json()
        assert rejected["action"] == "keep"
        assert rejected["foods"] == [] and rejected["audit"] == "check"


@pytest.mark.parametrize(
    "text",
    [
        "燕麦饮每100克有多少热量",
        "燕麦饮含蛋白质10克",
        "燕麦饮加15克果仁",
        "燕麦饮，加糖15克",
        "燕麦饮80到100克",
        "别动燕麦饮160克",
        "燕麦饮和酸奶共160克",
        "燕麦饮160克每份5元",
    ],
)
def test_no_implicit_ingredient_price_or_label_as_serving(text):
    assert not unit_conflicts(
        text, [SimpleNamespace(**DRINK), SimpleNamespace(name="酸奶", unit="g")]
    )


def test_review_cannot_break_a_correct_unit():
    foods = [DRINK, dict(FOOD, sodiumMg=0), dict(FOOD, name="水果", sodiumMg=1)]
    data = run(
        answer(foods),
        answer([dict(DRINK, unit="g"), *foods[1:]]),
        text="水果、米饭、燕麦饮160毫升",
    ).json()
    assert data["foods"][0]["unit"] == "mL"
    assert data["audit"] == "check"


@pytest.mark.parametrize("unit", ["mL", "g"])
def test_label_denominator_and_unit_must_be_bound_together(unit):
    label = Label(
        status="label",
        name="坚果露",
        unit=unit,
        amount=100,
        energy=40,
        energyUnit="kcal",
        carbs=4,
        fat=2,
        protein=1.5,
    )
    desc = "坚果露160" + unit + "，每{}" + unit + "能量40千卡，碳水4g脂肪2g蛋白质1.5g"
    valid = label.basis(SimpleNamespace(text=desc.format(100), photos=[]))
    assert (valid.amount, valid.unit) == (100, unit)
    with pytest.raises(ValueError):
        label.basis(SimpleNamespace(text=desc.format(200), photos=[]))


@pytest.mark.parametrize("unit", ["g", "mL"])
def test_label_intake_cannot_override_a_user_measurement(unit):
    label = {
        "status": "label",
        "name": DRINK["name"],
        "amount": 100,
        "unit": unit,
        "energy": 40,
        "energyUnit": "kcal",
        "carbs": 4,
        "fat": 2,
        "protein": 1.5,
        "item": 1,
        "intake": 250,
        "intakeUnit": unit,
    }
    result = run(
        answer([DRINK], hasLabel=True),
        step("verifyLabel", **label),
        text=f"燕麦饮160毫升，每百{unit}能量40千卡，碳水4g脂肪2g蛋白质1.5g",
    ).json()
    food = result["foods"][0]
    assert (food["unit"], food["amount"]) == ("mL", 160)
    assert (food["source"] == "label") == (unit == "mL")
    if unit == "mL":
        assert food["nutrition"]["kcal"] == 64


@pytest.mark.parametrize("corrected", [False, True])
def test_mixed_draft_keeps_edits_while_adding_a_volume(writable, corrected):
    c, _, _, queue, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    existing = [
        item("南瓜", amount=139, note="自己称的"),
        item("豆腐", amount=88),
        item("青菜", amount=70),
    ]
    task = propose(c, draft(*existing, meal="dinner"))
    copy = [
        dict(FOOD, name=f["name"], amount=f["amount"], draftRow=i, sodiumMg=5)
        for i, f in enumerate(existing, 1)
    ]
    text = "我还喝了半杯燕麦饮，约160毫升，帮我补上，其他原样保留"
    extra = dict(DRINK, draftRow=0, changeQuote="还喝了半杯燕麦饮，约160毫升")
    good = answer([*copy, extra])
    bad = answer([*copy, dict(extra, unit="g")])
    # The reviewer corrects the unit but copies an outdated amount for
    # another dish. It has no authority to undo the user's own edit.
    stale = answer([dict(copy[0], amount=121), *copy[1:], extra])
    queue.append([bad, stale] if corrected else [good])
    result = send(c, text, task, ask=text, routingClient="1")
    rows = display(result)["foods"]
    assert len(calls) == (2 if corrected else 1)
    assert len(rows) == 4 and rows[0]["note"] == "自己称的"
    assert [(f["amount"], f["unit"]) for f in rows] == [
        (139, "g"),
        (88, "g"),
        (70, "g"),
        (160, "mL"),
    ]
    assert c.get(LEDGER).json()["entries"] == []
    assert_confirmed(c, result)
    saved = c.get(LEDGER).json()["entries"]
    assert len(saved) == len(rows)
    assert any(e["unit"] == "mL" and e["amount"] == 160 for e in saved)
