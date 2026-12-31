"""Partial replies, compound operations, source citations and atomic previews."""

import pytest
from test_agent import answer, call
from test_policies import amount, display, send
from test_runtime_web import assert_confirmed, path, show
from test_web import DAY, LEDGER
from turn_examples import grams, unchanged


@pytest.mark.parametrize("complete", [True, False])
def test_all_requested_fields_required_after_the_record_read(meals, complete):
    c, _, _, q, _, _ = meals
    changes = {"day": DAY, "row": 1, "grams": 80}
    if complete:
        changes["toMeal"] = "dinner"
    q.append(
        [
            call("get_records", {"day": DAY}),
            call("propose_changes", {"changes": [changes]}),
            answer([], "keep"),
        ]
    )
    t = send(c, "把午餐麦片移到晚餐，同时把份量改成80克")
    if complete:
        assert amount(t) == 80 and display(t)["rows"][0]["after"]["meal"] == "dinner"
    else:
        assert not t["result"].get("proposal")
    unchanged(c)


@pytest.mark.parametrize(
    "message,expected",
    [
        ("把午餐麦片改成80克，再告诉我全天吃了多少", "198 kcal"),
        ("午饭麦片改为八十克，接着统计全天的热量", "198 kcal"),
        ("麦片改为80克再算这顿蛋白质", "3.6 g"),
        ("午餐麦片调到80克，再算算这餐蛋白质一共多少", "3.6 g"),
    ],
)
def test_edit_then_query_uses_simulated_ledger(meals, message, expected):
    c, _, _, q, _, calls = meals
    q.append([grams()])
    task = send(c, message, ask=message, consultHint="1")
    assert amount(task) == 80 and "propose_changes" in str(calls[0][2])
    data = display(task)
    assert expected in data["reply"] and "预览" in data["reply"]
    assert expected in display(c.get(path(task)).json())["reply"]
    unchanged(c)


def batch_turn(meals, text, changes, actions):
    c, _, _, q, _, _ = meals
    q.append(
        [
            call("get_records", {"day": DAY}),
            call(
                "propose_changes",
                {
                    "changes": [
                        {"day": DAY, "row": i + 1, **op} for i, op in enumerate(changes)
                    ]
                },
            ),
            answer([], "keep", intent={"kind": "revise_record", "actions": actions}),
        ]
    )
    return send(c, text, ask=text, routingClient="1")


@pytest.mark.parametrize(
    "annotations",
    [
        "full",
        "omitted",
        "wrong_row",
        "wrong_field",
        "missing",
        "invented",
        "duplicated",
        "wrong_meal",
    ],
)
def test_separate_instructions_bind_distinct_destinations_and_original_quotes(
    meals, annotations
):
    first = "把午餐麦片移到早饭"
    second = "果仁改到晚上"
    actions = [
        {"target": "r1", "field": "meal", "quote": first},
        {"target": "r2", "field": "meal", "quote": second},
    ]
    changes = [{"toMeal": "breakfast"}, {"toMeal": "dinner"}]
    if annotations == "omitted":
        actions = None
    elif annotations == "wrong_row":
        actions[1]["target"] = "r1"
    elif annotations == "wrong_field":
        actions[1]["field"] = "portion"
    elif annotations == "missing":
        actions.pop()
    elif annotations == "invented":
        actions[0]["quote"] = "午餐麦片改到早餐"
    elif annotations == "duplicated":
        actions.append(actions[0])
    elif annotations == "wrong_meal":
        changes[1]["toMeal"] = "breakfast"
    task = batch_turn(meals, first + "，" + second, changes, actions)
    if annotations in ("full", "omitted"):
        assert [r["after"]["meal"] for r in display(task)["rows"]] == [
            "breakfast",
            "dinner",
        ]
    else:
        assert not task["result"].get("proposal")
    unchanged(meals[0])


@pytest.mark.parametrize("wrong_amount", [False, True])
def test_one_action_cannot_borrow_a_quantity_from_a_sibling_clause(meals, wrong_amount):
    first = "午餐麦片改成七十七克"
    second = "果仁移到晚餐"
    text = first + "，" + second + "，最后看一下全天热量多少"
    actions = [
        {"target": "r1", "field": "portion", "quote": first},
        {"target": "r2", "field": "meal", "quote": second},
        {"field": "summary", "quote": "全天热量多少"},
    ]
    changes = [{"grams": 77}, {"toMeal": "dinner"}]
    if wrong_amount:
        changes[1]["grams"] = 77
        actions.append({"target": "r2", "field": "portion", "quote": first})
    task = batch_turn(meals, text, changes, actions)
    if wrong_amount:
        assert not task["result"].get("proposal")
    else:
        assert "按预览计算" in display(task)["reply"]
        assert [
            (r["after"]["meal"], r["after"]["amount"]) for r in display(task)["rows"]
        ] == [("lunch", 77), ("dinner", 70)]
    unchanged(meals[0])


@pytest.mark.parametrize(
    "message",
    [
        "把麦片改成80克，果仁改为60克",
        "改麦片为八十克，果仁则调到六十克",
        "请把果仁调整为60g，午餐的麦片改为80g，再算算这顿热量多少",
    ],
)
def test_single_model_row_is_never_the_entire_batch(meals, message):
    import json

    c, _, store, q, _, calls = meals
    q.append([grams(80)])
    task = send(c, message)
    result = display(task)
    assert [(r["after"]["name"], r["after"]["amount"]) for r in result["rows"]] == [
        ("麦片", 80),
        ("果仁", 60),
    ]
    assert len(calls) == 1
    if "热量" in message:
        assert "按预览计算" in result["reply"]
    with store.connection() as db:
        stats = json.loads(
            db.execute(
                "select payload from agent_runs where key=?", (task["turnId"],)
            ).fetchone()[0]
        )["context"]
        assert (
            stats["get_records"]
            == stats["propose_changes"]
            == stats["recoveredBatch"]
            == 1
        )
    unchanged(c)
    view = c.get(path(task)).raise_for_status().json()
    assert view["result"]["proposal"] == task["result"]["proposal"]
    proof = show(c, view)
    assert_confirmed(c, view, proof)
    assert_confirmed(c, view, proof)
    assert [r["amount"] for r in c.get(LEDGER).json()["entries"]] == [80, 60]


@pytest.mark.parametrize(
    "message",
    [
        "麦片改成80克，果仁要不要改到60克",
        "麦片改成80克，果仁改到70到80克",
        "麦片改成80克，果仁改成60克换到晚上",
        "麦片改成80克，果仁按上次一样",
        "麦片改成80克，果仁改为60克，先别改",
        "麦片改成80克，果仁改到60克，两样都加点油",
    ],
)
def test_incomplete_model_does_not_grant_ambiguous_batch(meals, message):
    c, _, _, q, _, _ = meals
    q.append([grams(80)])
    task = send(c, message)
    assert not task["result"].get("proposal") and not display(task).get("rows")
    unchanged(c)
