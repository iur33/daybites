"""A verified choice can outlive an aside but never a withdrawal."""

import pytest
from test_agent import FOOD, answer
from test_policies import amount, display, send
from test_runtime_web import assert_confirmed, draft, path, propose, show
from test_web import LEDGER, MILK, item, save
from turn_examples import choose, grams, move, unchanged


@pytest.mark.parametrize(
    "reason",
    [
        "第二份，别改了",
        "后面那份，今天先不改了",
        "第2份，取消这次调整",
        "第一条，还是别改了吧",
        "选第二个，但我现在不想改了",
        "第一份，放弃修改",
    ],
)
def test_stop_retires_the_action_through_reload_and_another_selection(meals, reason):
    c, _, _, q, _, _ = meals
    first = choose(c)
    ended = send(c, reason, first)
    assert ended["taskId"] == first["taskId"]
    restored = c.get(path(first)).json()
    assert restored["result"]["kind"] == "answer"
    assert not display(restored).get("editChoices")
    q.append([grams(81, 3)])
    again = send(c, "第二份")
    assert not again["result"].get("proposal")
    assert c.get(LEDGER).json()["entries"][2]["amount"] == 164


@pytest.mark.parametrize(
    "choice,n",
    [
        ("原来分量比较大的那份", 81),
        ("最重的那份", 81),
        ("挑份量更多的那一碗", 81),
        ("一百六十四克的那条", 81),
        ("就第二道吧", 81),
        ("麻烦选第二份，净重改为84克", 84),
        ("可以选第二份，调整到65克吗？", 65),
        ("第二份，别按81克了，改成65克", 65),
        ("能不能选第二份，改到九十克？", 90),
    ],
)
def test_selector_and_new_instruction_are_independent(meals, choice, n):
    c, _, _, q, _, _ = meals
    first = choose(c)
    q.append([grams(n, 3)])
    task = send(c, choice, first)
    assert amount(task) == n
    assert display(task)["rows"][0]["before"]["amount"] == 164


@pytest.mark.parametrize(
    "message", ["第二份，克数先保持不变，移到晚餐", "把第二份挪到晚餐"]
)
def test_selector_move_retires_previous_grams(meals, message):
    c, _, _, q, _, _ = meals
    first = choose(c)
    q.append([move(3)])
    task = send(c, message, first)
    row = display(task)["rows"][0]
    assert row["before"]["amount"] == row["after"]["amount"] == 164
    assert row["after"]["meal"] == "dinner"


@pytest.mark.parametrize(
    "message", ["请帮我另开一餐，记个苹果", "刚加了一杯酸奶当夜宵"]
)
def test_new_meal_does_not_answer_previous_selection(meals, message):
    c, _, _, q, _, _ = meals
    initial = choose(c)
    name = "苹果" if "苹果" in message else "酸奶"
    q.append([answer([dict(FOOD, name=name, sodiumMg=25)])])
    result = send(c, message, initial)
    assert result["taskId"] != initial["taskId"]
    assert display(result)["foods"][0]["name"] == name


@pytest.mark.parametrize("stop", ["别改了", "算了", "取消这次修改", "后者，别改了"])
def test_stopping_a_scope_question_never_discards_the_bound_draft(meals, stop):
    c, _, _, _, _, calls = meals
    start = propose(c, draft(item("麦片", amount=132, note="加了果干")))
    task = send(c, "麦片调到85克", start)
    assert task["status"] == "waiting_input" and display(task).get("heldDraft")
    stopped = send(c, stop, task)
    latest = display(c.get(path(stopped)).json())
    assert latest["foods"] == display(start)["foods"] and "保留" in latest["reply"]
    assert not latest.get("question") and not calls
    unchanged(c)


@pytest.mark.parametrize(
    "request_text",
    [
        "午餐麦片的餐次不对",
        "把麦片算到夜里的那顿饭",
        "想把这份麦片换个餐次",
    ],
)
def test_clarify_destination_preserves_the_row_after_reload_and_aside(
    meals, request_text
):
    c, _, _, q, _, calls = meals
    pending = send(c, request_text)
    assert pending["status"] == "waiting_input" and not calls
    held = c.get(path(pending)).json()
    assert display(held)["mealFrom"] == "lunch"
    q.append([answer([], "keep")])
    aside = send(c, "先问问这一餐有多少蛋白质", held)
    assert display(aside)["preserveTask"]
    again = send(c, "午餐", held)
    assert again["status"] == "waiting_input" and not again["result"].get("proposal")
    preview = send(c, "夜宵", again)
    row = display(preview)["rows"][0]
    assert row["before"]["name"] == row["after"]["name"] == "麦片"
    assert row["after"]["meal"] == "snack"
    assert row["after"]["amount"] == row["before"]["amount"] == 100
    unchanged(c)


def test_meal_choice_cancel_does_not_enter_a_new_task(meals):
    c, _, _, _, _, calls = meals
    choice = send(c, "我想调整餐次，午餐的麦片")
    assert display(choice)["mealFrom"] == "lunch"
    ended = send(c, "这次先算了", choice)
    assert ended["status"] == "completed"
    assert not display(ended).get("mealFrom") and not calls
    assert not display(c.get(path(choice)).json()).get("mealFrom")
    unchanged(c)


@pytest.mark.parametrize(
    "text", ["把麦片放到杯里", "早餐把麦片转到更大的碗里", "午餐有麦片"]
)
def test_non_meal_destinations_never_prompt_for_a_meal(meals, text):
    c, _, _, queue, _, _ = meals
    queue.append([answer([], "keep")])
    task = send(c, text)
    assert not display(task).get("mealFrom") and not task["result"].get("proposal")
    unchanged(c)


def test_select_then_rename_does_not_reuse_old_amount_or_reestimate(meals):

    c, _, _, _, _, calls = meals
    initial = choose(c)
    old = c.get(LEDGER).json()["entries"]
    request = send(c, "第二份，不是要改克数，是想换个名字", initial)
    assert request["status"] == "waiting_input"
    assert (
        "新名称" in display(request)["reply"]
        and "多少克" not in display(request)["reply"]
    )
    reload = c.get(path(request)).raise_for_status().json()
    task = send(c, "改名为原味麦片", reload)
    before, after = (display(task)["rows"][0][key] for key in ("before", "after"))
    assert after == {**before, "name": "原味麦片"} and after["amount"] == 164
    assert c.get(LEDGER).json()["entries"] == old
    assert_confirmed(c, task, show(c, task))
    assert c.get(LEDGER).json()["entries"] == [
        *old[:-1],
        {**old[-1], "name": "原味麦片"},
    ]
    assert not calls


def test_label_question_preserves_sources_and_does_not_accept_an_unrelated_answer(
    meals,
):
    c, _, _, _, _, calls = meals
    pending = send(c, "午餐麦片换个名字")
    assert (
        pending["status"] == "waiting_input" and "新名称" in display(pending)["reply"]
    )
    held = send(c, "还没想好", pending)
    assert held["status"] == "waiting_input" and not held["result"].get("proposal")
    stopped = send(c, "别改了", held)
    assert stopped["status"] == "completed" and not calls
    unchanged(c)


def test_label_only_edit_preserves_the_entire_food_and_display_name(meals):

    c, _, _, _, _, calls = meals
    drink = item(
        "早餐奶",
        amount=200,
        unit="mL",
        category="drink",
        note="自己写的规格",
        source="label",
        basis=MILK["basis"],
    )
    c.post(LEDGER, json=save(drink)).raise_for_status()
    old = c.get(LEDGER).json()["entries"]
    task = send(c, "请把早餐奶改名为Low Fat 牛奶")
    row = display(task)["rows"][0]
    assert row["after"] == {**row["before"], "name": "Low Fat 牛奶"}
    assert not calls
    assert_confirmed(c, task, show(c, task))
    assert c.get(LEDGER).json()["entries"] == [
        *old[:-1],
        {**old[-1], "name": "Low Fat 牛奶"},
    ]
