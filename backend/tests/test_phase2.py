import json
from datetime import date

import pytest
from test_agent import DAY, FOOD, answer, call, run

from daybites.model import Call
from daybites.schema import Snapshot
from daybites.tools import Session

YDAY = "2026-12-20"
ROW = {
    "day": DAY,
    "name": "米饭",
    "meal": "lunch",
    "unit": "g",
    "amount": 100,
    "status": "recorded",
    "nutrition": {"kcal": 110, "fiberG": 0},
}
PRODUCT = {
    "name": "大米饭",
    "aliases": ["米饭"],
    "source": "label",
    "basis": {"amount": 100, "unit": "g", "nutrition": {"kcal": 128}},
}
SNAP = {
    "entries": [
        dict(ROW, meal="breakfast", name="蛋"),
        dict(ROW, status="trial"),
        ROW,
        dict(ROW, day=YDAY),
    ],
    "products": [PRODUCT],
}
OK = {"message": {"content": '{"ok":true}'}}


def step(stage, **obj):
    return {"stage": stage, "message": {"content": json.dumps(obj)}}


def test_tools_scope():
    session = Session(Snapshot(**SNAP), date.fromisoformat(DAY), True)

    def invoke(name, **args):
        return json.loads(
            session.execute(
                Call.model_validate(call(name, args)["message"]["tool_calls"][0])
            )
        )

    assert (
        invoke("search_food_library", query="米 饭")[0]["basis"]["nutrition"]["kcal"]
        == 128
    )
    assert len(invoke("search_history", query="饭", days=2)) == 2
    assert "error" in invoke("search_history", query="", days=32)
    row = invoke("calculate_nutrition", day=DAY, row=2, grams=50)
    assert row["kcal"] == 55 and row["fiberG"] == 0 and row["sodiumMg"] is None
    assert "error" in invoke(
        "propose_changes", changes=[{"day": DAY, "row": 2, "remove": True}]
    )
    assert invoke("get_records", day=DAY, meal="lunch")["items"][0]["row"] == 2
    assert "error" in invoke(
        "propose_changes", changes=[{"day": DAY, "row": 1, "remove": True}]
    )


def batch(*changes):
    return run(
        call("get_records", {"day": YDAY}),
        call("propose_changes", {"changes": changes}),
        answer([], action="keep"),
        snapshot=SNAP,
        text="昨天的米饭移到今天午餐",
    ).json()


def test_batch():
    result = batch({"day": YDAY, "row": 1, "toDay": DAY, "grams": 120})
    p = result["preview"]
    assert result["action"] == "revise" and not result["foods"]
    assert p["changes"][0]["after"]["kcal"] == 132 and p["warnings"]
    assert p["changes"][0]["before"]["day"] == YDAY
    assert p["requiresConfirmation"]


@pytest.mark.parametrize(
    "patch",
    [
        {"row": 1},
        {"row": 2},
        {"row": 1, "toDay": "2026-12-22"},
        {"row": 1, "grams": 0},
        {"row": 1, "remove": True, "grams": 100},
    ],
)
def test_atomic(patch):
    assert (
        batch({"day": YDAY, "row": 1, "remove": True}, dict(day=YDAY, **patch))[
            "preview"
        ]
        is None
    )


@pytest.mark.parametrize(
    "op,expected",
    [
        ({"op": "move", "meal": "dinner"}, "dinner"),
        ({"op": "delete"}, None),
        ({"op": "grams", "amount": 60}, "lunch"),
        ({"op": "replace"}, "lunch"),
    ],
)
def test_direct(op, expected):
    data = run(
        answer(
            [dict(FOOD, name="燕麦")] if op["op"] == "replace" else [],
            action="revise",
            revision=op,
            rows=[2],
        ),
        text="修改午餐米饭",
        snapshot=SNAP,
    ).json()
    after = data["preview"]["changes"][0]["after"]
    assert (after and after["meal"]) == expected
    if op["op"] == "replace":
        assert after["name"] == "燕麦"


@pytest.mark.parametrize(
    "text", ["如果改成午餐会怎么样？", "不要删除午餐", "米饭100克"]
)
def test_no_edit(text):
    data = run(
        answer([], action="revise", revision={"op": "delete"}, rows=[2]),
        snapshot=SNAP,
        text=text,
    ).json()
    assert data["action"] == "keep" and not data["preview"]


def test_split():
    foods = [dict(FOOD, name=x, meal="snack") for x in ["米饭", "面包", "蛋白粉"]]
    for meals, ok in [
        (["lunch", "dinner", "snack"], True),
        (["breakfast", "dinner", "snack"], False),
        (["lunch"], False),
    ]:
        data = run(
            answer(foods),
            OK,
            step("split", meals=meals),
            text="早饭没吃，中午米饭，晚餐面包，练后蛋白粉",
        ).json()
        assert [f["mealHint"] for f in data["foods"]] == (meals if ok else [])


@pytest.mark.parametrize(
    "patch,expected",
    [
        ({"index": 0, "sodiumMg": 16, "kcal": 1200}, 16),
        ({"index": 1, "sodiumMg": 16}, None),
        ({"index": 0, "sodiumMg": -2}, None),
    ],
)
def test_supplement(patch, expected):
    data = run(answer(), step("supplement", foods=[patch])).json()
    n = data["foods"][0]["nutrition"]
    assert n["sodiumMg"] == expected and n["kcal"] == 150


def test_memory():
    assert run(answer(), snapshot=SNAP).json()["foods"][0]["nutrition"]["kcal"] == 128
    dish = {
        "name": "米饭",
        "fixed": {"kcal": 130},
        "serving": {"unit": "碗", "amount": 1, "grams": 200},
    }
    for different, kcal in [(True, 110), (False, 260)]:
        data = run(
            answer([dict(FOOD, differentRecipe=different)]),
            text="米饭",
            snapshot={"dishes": [dish]},
        ).json()
        assert data["foods"][0]["nutrition"]["kcal"] == kcal


def test_scoop():
    draft = {"name": "米糊", "amount": 70, "unit": "g", "nutrition": {"kcal": 200}}
    data = run(
        answer([dict(FOOD, name="米糊")]),
        text="3勺50克",
        draft=[draft],
        recent=[{"day": DAY, "ask": "3.5勺米糊", "answer": "请确认"}],
    ).json()
    assert data["foods"][0]["amount"] == 58.3
    assert data["offers"] == [
        {"kind": "measure", "name": "米糊", "scoops": 3, "grams": 50}
    ]


def test_consent():
    quote = "我平时吃鸡腿都去皮"
    ans = answer(
        [dict(FOOD, name="鸡腿", dish="new")],
        habit={"quote": quote, "text": "吃鸡腿去皮"},
    )
    assert [o["kind"] for o in run(ans, text=quote).json()["offers"]] == [
        "habit",
        "dish",
    ]
    assert not run(ans, text=quote + "，不要入库").json()["offers"]
    assert [o["kind"] for o in run(ans, text="今天吃鸡腿").json()["offers"]] == ["dish"]


LABEL = {
    "status": "label",
    "name": "米饭",
    "energy": 418.4,
    "energyUnit": "kJ",
    "amount": 100,
    "unit": "g",
    "carbs": 23,
    "protein": 2,
    "fat": 0,
    "sodiumMg": 15,
    "item": 1,
    "intake": 0.5,
    "intakeUnit": "份",
    "portionSize": 150,
}


def test_label():
    data = run(
        answer(hasLabel=True),
        OK,
        step("verifyLabel", **dict(LABEL, partialSoup=True)),
        text="米饭吃了半包",
        photos=["/9j/"],
    ).json()
    assert data["offers"][0]["basis"]["nutrition"]["kcal"] == 100
    food = data["foods"][0]
    assert (
        food["amount"] == 75
        and food["nutrition"]["kcal"] == 75
        and food["nutrition"]["sodiumMg"] is None
    )
    text = "米饭每100克418.4kJ，碳水23g，蛋白质2g，脂肪0g，钠15mg"
    for raw, ok in [
        (LABEL, True),
        (dict(LABEL, protein=3), False),
        (dict(LABEL, energy=9999), False),
    ]:
        data = run(
            answer([], action="keep", hasLabel=True),
            step("verifyLabel", **raw),
            text=text,
        ).json()
        assert bool(data["offers"]) == ok and not data["foods"]


def test_pair():
    group = {
        "items": [1],
        "photos": [{"n": 1, "role": "before"}, {"n": 2, "role": "after"}],
    }
    portion = {"before": 200, "waste": 20, "left": 30}
    for p, expected in [
        (portion, 150),
        (None, None),
        (dict(portion, left=190), None),
        (dict(portion, remainingFraction=0.5), 90),
    ]:
        data = run(
            answer([dict(FOOD, portion=p)], photoGroups=[group]),
            OK,
            text="餐前200克",
            photos=["/9j/"] * 2,
        ).json()
        assert (data["foods"][0]["amount"] if data["foods"] else None) == expected


@pytest.mark.parametrize(
    "visual,text,expected",
    [(100, "米饭", 125), (100, "米饭100克", 100), (400, "米饭", None)],
)
def test_fusion(visual, text, expected):
    data = run(
        answer([dict(FOOD, amount=visual, measures={"count": 1})]),
        OK,
        text=text,
        photos=["/9j/"],
    ).json()
    assert (data["foods"][0]["amount"] if data["foods"] else None) == expected


def test_revision_recovery():
    result = run(
        answer([], action="keep"),
        step("revision", rows=[2], revision={"op": "grams", "amount": 150}),
        snapshot=SNAP,
        text="午餐米饭改成150克",
    ).json()
    assert result["preview"]["changes"][0]["after"]["kcal"] == 165
    assert result["trace"][-1]["stage"] == "revision"


def test_reject_unread_and_same_round():
    proposal = call(
        "propose_changes", {"changes": [{"day": DAY, "row": 1, "remove": True}]}
    )
    args = {"snapshot": SNAP, "text": "删除早餐"}
    assert run(proposal, answer(), **args).json()["action"] == "keep"
    both = call("get_records", {"day": DAY})
    both["message"]["tool_calls"].append(
        {**proposal["message"]["tool_calls"][0], "id": "y"}
    )
    assert run(both, answer(), **args).status_code == 422


def test_changed_snapshot():
    from daybites.tools import fingerprint

    p = batch({"day": YDAY, "row": 1, "toDay": DAY})["preview"]
    state = Snapshot(**SNAP)
    assert sorted(p["snapshots"]) == [YDAY, DAY]
    state.entries[0].amount = 130
    for day in (DAY, YDAY):
        assert (fingerprint(state, date.fromisoformat(day)) == p["snapshots"][day]) == (
            day == YDAY
        )


@pytest.mark.parametrize("marked", [False, True])
def test_explicit_amount_over_label(marked):
    data = run(
        answer([dict(FOOD, explicitAmount=marked)], hasLabel=True),
        OK,
        step("verifyLabel", **LABEL),
        text="米饭100克",
        photos=["/9j/"],
    ).json()
    assert data["foods"][0]["amount"] == 100


def test_physical_and_history():
    food = dict(
        FOOD,
        amount=150,
        measures={"vessel": {"capacityMl": 200, "fill": 1}, "count": 1},
    )
    snap = {"entries": [dict(ROW, amount=160, explicitAmount=True)] * 3}
    data = run(
        answer([food]), OK, text="200ml碗米饭", photos=["/9j/"], snapshot=snap
    ).json()
    assert data["foods"][0]["amount"] == 150.8
