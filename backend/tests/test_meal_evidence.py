"""Synthetic cases for meal corrections. No contributed text or photos needed."""

import pytest
from pydantic import ValidationError
from test_agent import FOOD, answer, run

from daybites.portion import Price, stated_weights
from daybites.prompts import meal_prompt

PAIR = {"items": [1], "photos": [{"n": 1, "role": "before"}, {"n": 2, "role": "after"}]}
OK = {"message": {"content": '{"ok":true}'}}


def paired(text, portion):
    item = dict(FOOD, portion=portion, explicitAmount=True, sodiumMg=10)
    return run(
        answer([item], photoGroups=[PAIR]), OK, text=text, photos=["/9j/"] * 2
    ).json()


@pytest.mark.parametrize(
    "text,expected",
    [
        ("餐前米饭180g，剩下60g", 120),
        ("一开始180克米饭，剩了一些", 135),
        ("米饭餐前180g，实际吃了80g", 80),
    ],
)
def test_override(text, expected):
    r = paired(text, {"before": 100, "left": 40, "waste": 0, "remainingFraction": 0.25})
    assert r["audit"] == "adjusted"
    f = r["foods"][0]
    assert f["amount"] == expected
    assert f["nutrition"]["kcal"] == pytest.approx(1.5 * expected, abs=0.1)


def test_dont_mix_weights():
    assert stated_weights(
        "餐前米饭160g，剩下40g，鸡肉吃了40g", ["熟白米饭", "鸡肉"]
    ) == [{"before": 160, "left": 40}, {"net": 40}]
    assert stated_weights("原先100g米饭，没吃了100g", ["米饭"]) == [{"before": 100}]
    assert stated_weights("饭前喝了200ml水，鸡腿餐前150g", ["米饭"]) == [{}]
    assert stated_weights("餐前米饭鸡肉共150克", ["米饭", "鸡肉"]) == [{}, {}]


def test_pair_without_model_portion():
    assert paired("米饭餐前180g，剩下40g", None)["foods"][0]["amount"] == 140
    assert paired("米饭餐前180g", None)["action"] == "keep"
    explicit = paired("米饭净摄入100克", {"before": 180, "waste": 0, "left": 60})
    assert explicit["foods"][0]["amount"] == 100
    assert paired("米饭餐前180g，剩下200g", None)["action"] == "keep"
    assert "comparison" not in meal_prompt(2, False)


def test_priced_food_with_free_rice():
    item = dict(
        FOOD,
        name="自选菜",
        sodiumMg=30,
        portion={
            "before": 100,
            "waste": 0,
            "left": 0,
            "price": {"unit": "g", "perGrams": 250, "rate": 10, "paid": 14},
        },
    )
    r = run(
        answer([item, dict(FOOD, sodiumMg=10, explicitAmount=True)]),
        text="自选菜每250g十元，付了14元，另有免费米饭100g",
    ).json()
    assert [x["amount"] for x in r["foods"]] == [350, 100]
    assert "每250克10元" in r["foods"][0]["note"]
    assert Price(unit="两", rate=5, paid=9).gross() == 90
    with pytest.raises(ValidationError):
        Price(unit="g", rate=5, paid=9)


def test_photo_only_remainder_is_a_reviewable_estimate():
    r = paired("米饭餐前180g", {"before": 180, "waste": 0, "left": 90})
    assert r["audit"] == "adjusted" and "约吃了90克" in r["reply"]
    unchanged = paired("米饭餐前180g", {"before": 180, "waste": 0, "left": 80})
    assert unchanged["audit"] == "check" and "约吃了100克" in unchanged["reply"]
    assert "直接修改" in r["reply"]


def test_photo_addition_repaired_by_audit():
    egg = dict(FOOD, name="鸡蛋", amount=150, sodiumMg=100)
    apple = dict(FOOD, name="苹果", sodiumMg=1)
    group = {"photos": [{"n": 1, "role": "single"}], "items": [1]}
    fixed = answer([apple, egg], photoGroups=[group])
    for draft in (
        answer([egg], reply="苹果未计入", photoText="一个苹果"),
        answer([], action="keep", reply="请报克数"),
    ):
        output = run(draft, fixed, text="还有三个鸡蛋", photos=["/9j/"]).json()
        assert output["audit"] == "adjusted"
        assert [f["name"] for f in output["foods"]] == ["苹果", "鸡蛋"]
        assert output["photoGroups"] == [group]


def test_unresolved_omissions_have_a_followup():
    only = answer([dict(FOOD, sodiumMg=1)], reply="图片里的水果未计入")
    r = run(only, OK, text="还有一碗米饭", photos=["/9j/"]).json()
    assert "补齐图中食物" in r["reply"]
    r = run(only, OK, text="只记米饭", photos=["/9j/"]).json()
    assert "补齐图中食物" not in r["reply"]
    r = run(
        answer([], action="keep", orderItems=["米饭"]), text="", photos=["/9j/"]
    ).json()
    assert "订单菜品（未入账）" in r["reply"] and not r["foods"]


def test_estimation_request_with_question_mark():
    assert run(answer(), text="你自己估算一下啊？").json()["action"] == "update"
    assert run(answer(), text="能不能按图估算一下？").json()["action"] == "keep"


def test_share_estimate_does_not_duplicate_bill():
    result = run(answer(), text="面没吃，其余按总量的17%逐项估算").json()
    assert result["action"] == "keep" and not result["foods"] and not result["preview"]


@pytest.mark.parametrize(
    "text,op",
    [
        ("午餐那个煎蛋其实是火腿煎蛋", {"op": "replace"}),
        ("豆芽那个菜只吃了一半，其他吃完了", {"op": "grams", "amount": 50}),
    ],
)
def test_implicit_correction_preview(text, op):
    from test_agent import DAY, GOLD

    name = "煎蛋" if op["op"] == "replace" else "豆芽炒白菜"
    entry = dict(
        GOLD[0]["snapshot"]["entries"][0], day=DAY, name=name, meal="lunch", amount=100
    )
    response = answer(
        [dict(FOOD, name="火腿煎蛋")] if name == "煎蛋" else [],
        action="revise",
        rows=[1],
        revision=op,
    )
    result = run(response, text=text, snapshot={"entries": [entry]}).json()
    assert result["action"] == "revise" and result["preview"]
    assert (
        run(response, text="如果" + text, snapshot={"entries": [entry]}).json()[
            "action"
        ]
        == "keep"
    )


def test_bill_total_uses_whole_table_once():
    from daybites.bill import share_range

    assert share_range("总量的百分之20") == (0.2, 0.2)
    assert share_range("1/0") is None
    assert share_range("20%和30%") is None
    items = [{"name": f"菜{i}", "kcal": 101} for i in range(30)]
    result = run(
        answer(
            [], action="keep", billItems=items, billExcluded=["饮料"], reply="不计饮料"
        ),
        text="按整单的1/6～1/5逐项估算",
    ).json()
    assert result["action"] == "keep" and not result["preview"]
    reply = result["reply"]
    assert "未计入：饮料" in reply
    assert "505–606 kcal（中值 556 kcal）" in reply
    assert (
        sum(
            int(row.split()[-1])
            for row in reply.splitlines()[1].split("：")[1].rstrip("。").split("、")
        )
        == 556
    )
