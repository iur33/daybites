"""Cross-cutting invariants at the authenticated turn boundary, using synthetic data."""

import pytest
from test_agent import FOOD, answer
from test_policies import amount, display, send
from test_runtime_web import draft, path, propose
from test_web import item
from turn_examples import grams, unchanged


@pytest.mark.parametrize(
    "message",
    [
        "如果方便，请把午餐麦片改成80克",
        "先别改晚饭，只把午饭麦片改成80克",
        "把午餐麦片改成80克，晚餐别动",
        "果仁不要动，只把中午的麦片调到80克",
        "麦片按八十克，其余不动",
        "麦片，净重八十克，其余的原样",
        "今天午餐麦片的实称净重八十克",
    ],
)
def test_scoped_positive_keeps_edit_tools(meals, message):
    c, _, _, q, _, calls = meals
    q.append([grams()])
    result = send(c, message, ask=message, consultHint="1")
    assert amount(result) == 80
    assert not calls or "propose_changes" in str(calls[0][2])
    unchanged(c)


@pytest.mark.parametrize(
    "message,n",
    [
        ("午餐麦片实际是八十克", 750),
        ("午餐麦片其实称了一百零六克", 160),
        ("午餐麦片", 340),
        ("午餐麦片很香", 300),
        ("麦片还是按原来的量就好", 80),
        ("我没说过要把午餐麦片改到80克", 80),
        ("同学说“把午餐麦片改成80克”，他指的是他自己", 80),
        ("上次我提到过把麦片改到80克这件事", 80),
        ("午餐麦片别动，只把果仁改成80克", 80),
        ("麦片改成80克，再把它移到晚餐", 80),
        ("把麦片改成80克，果仁改为60克", 79),
        ("把麦片改成80克，果仁改为之前那份量", 80),
        ("明天午餐的麦片改成80克", 80),
        ("可别帮我把麦片弄成80克", 80),
        ("麦片中的蛋白质和碳水加起来有80克吗", 80),
        ("这碗麦片按80克算会超标吗", 80),
        ("麦片改成80克并挪到当晚", 80),
        ("麦片改成80克，其实先不用调整了", 80),
    ],
)
def test_wrong_or_incomplete_proposals_never_get_confirmation(meals, message, n):
    c, _, _, q, _, _ = meals
    q.append([grams(n)])
    task = send(c, message, ask=message)
    assert not task["result"].get("proposal")
    assert not display(task).get("operation")
    unchanged(c)


def test_record_scope_preserves_the_draft_as_a_separate_task(meals):
    c, _, _, q, _, _ = meals
    initial = propose(c, draft(item("麦片", amount=72)))
    q.append([grams()])
    t = send(c, "中午登记的麦片其实是80克", initial)
    assert t["taskId"] != initial["taskId"] and amount(t) == 80
    assert display(c.get(path(initial)).json())["foods"][0]["amount"] == 72
    unchanged(c)


@pytest.mark.parametrize(
    "message,food",
    [
        ("麦片看起来真好吃", "芝麻饼"),
        ("麦片今天很香", "麦片"),
        ("午餐麦片的名字挺有意思", "挂面"),
        ("午餐麦片其实是小米粥", "蛋炒饭"),
        ("午餐麦片换成小米粥", "麦片"),
        ("午餐麦片的名字有意思", "麦片"),
        ("午餐麦片的配料里还有葡萄干", "红茶"),
        ("把午餐麦片改成80克", "土豆"),
        ("午餐麦片的配料里还有葡萄干", "蓝莓麦片"),
    ],
)
def test_replacement_must_be_grounded_in_the_instruction(meals, message, food):
    c, _, _, q, _, _ = meals
    q.append(
        [
            answer(
                [dict(FOOD, name=food)],
                action="revise",
                rows=[1],
                revision={"op": "replace"},
            )
        ]
    )
    task = send(c, message, ask=message)
    assert not task["result"].get("proposal")
    unchanged(c)


@pytest.mark.parametrize(
    "message,food",
    [
        ("午餐麦片其实是小米粥", "小米粥"),
        ("把午餐麦片改成小米粥", "小米粥"),
        ("午餐麦片里漏算了葡萄干", "葡萄干麦片"),
        ("把午餐麦片换成葡萄干麦片", "葡萄干麦片"),
    ],
)
def test_replacement_can_be_a_new_food_or_revised_recipe(meals, message, food):
    c, _, _, q, _, _ = meals
    q.append(
        [
            answer(
                [dict(FOOD, name=food)],
                action="revise",
                rows=[1],
                revision={"op": "replace"},
            )
        ]
    )
    assert display(send(c, message, ask=message))["rows"][0]["after"]["name"] == food
    unchanged(c)


@pytest.mark.parametrize("message", ["饭后散步了", "今天午餐的麦片挺好吃的"])
def test_model_guess_does_not_open_an_unrelated_choice(meals, message):
    c, _, _, queue, _, _ = meals
    queue.append([grams(730)])
    task = send(c, message)
    assert task["status"] == "completed"
    assert not task["result"].get("proposal") and not display(task).get("editChoices")
    unchanged(c)


def test_protected_main_does_not_prevent_a_separate_new_serving(meals):
    c, _, _, queue, _, _ = meals
    base = propose(c, draft(item("米糕", amount=110)))
    queue.append([answer([dict(FOOD, name="甜橙", amount=57, sodiumMg=2)])])
    task = send(c, "别动米糕，只要另外记一个甜橙", base)
    assert [(r["name"], r["amount"]) for r in display(task)["foods"]] == [
        ("米糕", 110),
        ("甜橙", 57),
    ]
    unchanged(c)
