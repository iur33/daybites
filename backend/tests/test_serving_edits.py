"""One serving grammar for drafts, ledger changes and read-only comparisons."""

import pytest
from test_agent import answer, call
from test_policies import amount, display, send
from test_runtime_web import draft, path, propose
from test_web import DAY, item
from turn_examples import grams, unchanged


@pytest.mark.parametrize(
    "message",
    [
        "午餐麦片有80克碳水",
        "午餐麦片含碳水80克",
        "午餐麦片标签每份80克",
        "麦片不是80克",
        "午餐麦片改成70到80克",
        "午餐麦片不想改成80克",
        "我朋友建议改成80克的麦片",
        "不打算把午餐麦片改成80克",
    ],
)
def test_nutritional_facts_ranges_and_disowned_amounts_never_prove_a_portion(
    meals, message
):
    c, _, _, q, _, _ = meals
    q.append([grams()])
    task = send(c, message)
    assert not task["result"].get("proposal")
    unchanged(c)


def test_draft_resize_shortcut_and_total_keep_the_original_date_and_meal(meals):
    c, _, _, _, _, calls = meals
    first = propose(c, draft(item("面饼"), meal="dinner"))
    task = send(
        c, "草稿面饼改成80克，再告诉我这餐热量有多少", first, selectedMeal="lunch"
    )
    result = display(task)
    assert result["meal"] == "dinner" and result["day"] == DAY
    assert result["foods"][0]["amount"] == 80
    assert "热量合计 88 kcal" in result["reply"]
    assert "晚餐" in result["reply"] and not calls
    unchanged(c)


def test_measurement_aside_does_not_move_the_source_day(meals):
    c, _, _, queue, _, _ = meals
    queue.append(
        [
            call("get_records", {"day": DAY}),
            call("propose_changes", {"changes": [{"day": DAY, "row": 1, "grams": 80}]}),
            answer([], "keep"),
        ]
    )
    text = "昨天称过了，今天中午的麦片是八十克，麻烦更正"
    task = send(c, text, ask=text, multipleDays="1", routingClient="1")
    assert amount(task) == 80
    row = display(task)["rows"][0]
    assert row["before"]["day"] == row["after"]["day"] == DAY
    unchanged(c)


def test_single_unambiguous_draft_measurement_does_not_require_a_model(meals):
    c, _, _, _, _, calls = meals
    task = propose(c, draft(item("米糕", note="带包装")))
    result = send(c, "刚刚核对了，米糕净重八十五克", task)
    food = display(result)["foods"][0]
    assert (food["amount"], food["note"]) == (85, "带包装")
    assert not calls
    unchanged(c)


@pytest.mark.parametrize(
    "quote,delta,value,valid",
    [
        ("二十克", "subtract", 80, False),
        ("实际净重20克", "add", 120, False),
        ("实际净重20克", None, 80, False),
        ("再加20克", "subtract", 80, False),
        ("再加20克", "add", 120, True),
        ("分给同伴二十克", "add", 120, False),
        ("分给同伴二十克", "subtract", 80, True),
        ("吃掉了20克", None, 20, True),
    ],
)
def test_model_cannot_pick_the_sign_of_a_quantity(meals, quote, delta, value, valid):
    c, _, _, q, _, _ = meals
    q.append(
        [
            answer(
                [],
                "revise",
                rows=[1],
                revision={"op": "grams", "amount": value},
                intent={
                    "kind": "revise_record",
                    "target": ["r1"],
                    "delta": delta,
                    "quote": quote,
                },
            )
        ]
    )
    task = send(c, "中午的麦片，" + quote)
    if valid:
        assert amount(task) == value
    else:
        assert not task["result"].get("proposal")
    unchanged(c)


@pytest.mark.parametrize(
    "instruction,expected",
    [
        ("减十五克", 105),
        ("加15克", 135),
        ("能不能加15克", 135),
        ("扣15克", 105),
        ("调整到15克", 15),
        ("加到15克", 15),
        ("减到15克", 15),
        ("剩下的是15克", 105),
        ("比原来少了15克", 105),
        ("比原来多了15克", 135),
        ("差不多15克", 15),
        ("多记了15克", 105),
        ("少记十五克", 135),
        ("记少了15克", 135),
        ("多算了15克", 105),
        ("少填了15克", 135),
        ("记多了，实际是15克", 15),
        ("2026-12-31实称净重15克", 15),
        ("减掉的净重是15克", 105),
        ("请帮我少记15克", 105),
    ],
)
def test_same_operation_for_draft_and_ledger(instruction, expected):
    from daybites.agent.utterance import compute, quantity
    from daybites.domain.amounts import explicit_amount

    row = item("山药", amount=120)
    text = "山药" + instruction
    assert explicit_amount(text, row) == (expected, "g")
    assert compute(quantity(text), row) == expected
    drink = item("鲜奶", amount=120, unit="mL")
    assert explicit_amount(instruction.replace("克", "毫升"), drink) == (expected, "mL")


@pytest.mark.parametrize(
    "instruction,n",
    [
        ("少算了十五克", 115),
        ("记多了15克", 85),
        ("加15克", 115),
        ("减15克", 85),
        ("减到15克", 15),
    ],
)
def test_record_correction_direction_at_the_turn_boundary(meals, instruction, n):
    c, _, _, q, _, _ = meals
    q.append([grams(n)])
    task = send(c, "午餐麦片" + instruction)
    assert amount(task) == n
    unchanged(c)


@pytest.mark.parametrize(
    "instruction,n",
    [
        ("不要减15克", 15),
        ("别再减十五克", 85),
        ("不用加15克", 115),
        ("不许加到15克", 15),
        ("不超过15克", 15),
        ("至少十五克", 15),
        ("至多15克", 115),
        ("多记15克", 115),
        ("60毫升还是15克", 15),
        ("加了香料15克", 115),
        ("加15克酱料", 115),
        ("六十到八十克", 80),
        ("调整为−15克", 15),
        ("调整为60g-80g", 60),
        ("少记了15克", 15),
        ("减15克", 15),
    ],
)
def test_uncertain_or_inverted_amount_never_goes_to_confirmation(meals, instruction, n):
    c, _, _, q, _, _ = meals
    q.append([grams(n)])
    task = send(c, "午餐麦片" + instruction)
    assert not task["result"].get("proposal")
    assert not display(task).get("rows")
    unchanged(c)


def test_guarded_subject_is_retained_for_a_read_only_trial(meals):
    c, _, _, _, _, calls = meals
    response = send(c, "先别改麦片，按八十克算一下")
    assert "100 克到 80 克" in display(response)["reply"]
    assert "110 到 88 kcal" in display(response)["reply"]
    assert not response["result"].get("proposal") and not calls
    unchanged(c)


@pytest.mark.parametrize(
    "food,unit,told", [("玉米粒", "g", "八十克"), ("燕麦奶", "mL", "80毫升")]
)
def test_draft_trial_uses_original_serving_without_making_a_revision(
    meals, food, unit, told
):
    c, _, _, _, _, calls = meals
    base = propose(c, draft(item(food, unit=unit, note="自定义备注")))
    response = send(c, f"要是把{food}调至{told}呢？", base)
    assert "110 到 88 kcal" in display(response)["reply"]
    assert "草稿" in display(response)["reply"] and display(response)["preserveTask"]
    assert not calls and not response["result"].get("proposal")
    again = c.get(path(base)).raise_for_status().json()
    assert again["result"] == base["result"] and again["version"] == base["version"]
    unchanged(c)


def test_trial_does_not_assume_ledger_over_a_same_named_draft(meals):
    c, _, _, _, _, calls = meals
    base = propose(c, draft(item("麦片", amount=125)))
    response = send(c, "如果麦片是80克，热量差多少？", base)
    assert "草稿，还是已入账" in display(response)["reply"]
    assert "kcal" not in display(response)["reply"]
    response = send(c, "如果草稿的麦片只有80克呢", base)
    assert "125 克到 80 克" in display(response)["reply"]
    assert not calls
    unchanged(c)
