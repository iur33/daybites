"""Paraphrases from a synthetic menu. Assert actions and ledger state, not prose."""

import json
from pathlib import Path

import pytest
from test_agent import DAY, FOOD, answer, call
from test_policies import amount, display, send
from test_runtime_web import (
    TURNS,
    assert_confirmed,
    confirm,
    draft,
    path,
    propose,
    query,
    show,
)
from test_web import LEDGER, item, save

POLICY = "v2.continuity.portions.evidence.nutrition.routing"
CASES = json.loads(Path(__file__).with_name("routing_cases.json").read_text("utf-8"))


@pytest.fixture
def menu(writable):
    c, _, _, _, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    c.post(LEDGER, json=save(item(), item("煎蛋", amount=70))).raise_for_status()
    return writable


def correction(kind="grams", row=None):
    food = []
    if kind in ("replace", "follow"):
        op = {"op": "replace"}
        food = [{**FOOD, "name": "火腿煎蛋", "amount": 70}]
    elif kind == "move":
        op = {"op": "move", "meal": "dinner"}
    elif kind == "delete":
        op = {"op": "delete"}
    else:
        op = {"op": "grams", "amount": 50 if kind == "half" else 80}
    return answer(food, action="revise", rows=[row or (2 if food else 1)], revision=op)


def ask():
    return answer([], "keep", reply="火腿包含在原份量里吗？")


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_same_intent(menu, case):
    c, _, _, queue, _, calls = menu
    _, kind, text, *follow = case
    before = c.get(LEDGER).json()["entries"]
    parent = None
    if follow:
        queue.append([ask()])
        parent = send(c, text)
        assert parent["status"] == "waiting_input"
        text = follow[0]
    queue.append([correction(kind)])
    t = send(c, text, parent, consultHint="1" if text.endswith("？") else "0")
    assert c.get(LEDGER).json()["entries"] == before
    if kind == "protect":
        assert t["result"]["kind"] == "answer"
        assert not display(t).get("foods")
        assert all(
            tool["function"]["name"] != "propose_changes"
            for _, _, tools, _ in calls
            for tool in tools
        )
        return
    assert t["result"]["kind"] == "proposal", display(t)
    assert display(t)["operation"] == "edit"
    (change,) = display(t)["rows"]
    old, new = change["before"], change["after"]
    if kind in ("follow", "replace"):
        assert old["name"] == "煎蛋"
        assert new["name"] == "火腿煎蛋" and new["amount"] == 70
    else:
        assert old["name"] == "米饭" and old["amount"] == 100
        if kind == "delete":
            assert new is None
        else:
            assert new["meal"] == ("dinner" if kind == "move" else "lunch")
            assert new["amount"] == {"grams": 80, "half": 50, "move": 100}[kind]
    if follow:
        assert t["taskId"] == parent["taskId"]


def test_tool_path_without_verb(menu):
    c, _, _, queue, _, calls = menu
    queue.append(
        [
            call("get_records", {"day": DAY}),
            call("propose_changes", {"changes": [{"day": DAY, "row": 1, "grams": 80}]}),
            answer([], "keep"),
        ]
    )
    result = send(c, "中午那份米饭记多了，应为80克", planMeal="1")
    assert amount(result) == 80
    assert [x[0] for x in calls] == ["meal"] * 3
    assert any(t["function"]["name"] == "propose_changes" for t in calls[0][2])
    assert_confirmed(c, result)
    assert [r["amount"] for r in c.get(LEDGER).json()["entries"]] == [80, 70]


def test_new_meal_with_existing_records(menu):
    c, _, _, queue, _, calls = menu
    queue.append([answer([{**FOOD, "name": "紫米饭", "sodiumMg": 2}])])
    t = send(c, "晚餐吃了100克紫米饭", selectedMeal="dinner")
    assert display(t)["operation"] == "save"
    assert display(t)["foods"][0]["name"] == "紫米饭"
    assert len(calls) == 1
    assert len(c.get(LEDGER).json()["entries"]) == 2


@pytest.mark.parametrize(
    ("text", "meal"),
    [
        ("米饭归早饭吧，我上班路上就吃完了。", "breakfast"),
        ("米饭这笔算晚餐", "dinner"),
        ("把米饭记作夜宵", "snack"),
        ("米饭那条，晚饭那栏才对", "dinner"),
        ("米饭在早饭那一格才合理", "breakfast"),
    ],
)
def test_meal_named_as_destination_does_not_filter_out_the_source(menu, text, meal):
    c, _, _, q, _, _ = menu
    q.append([answer([], "revise", rows=[1], revision={"op": "move", "meal": meal})])
    task = send(c, text)
    (change,) = display(task)["rows"]
    assert change["before"]["meal"] == "lunch"
    assert change["after"]["meal"] == meal
    assert_confirmed(c, task)
    assert [x["meal"] for x in c.get(LEDGER).json()["entries"]] == [meal, "lunch"]


@pytest.mark.parametrize(
    ("text", "action"),
    [
        ("早饭那份米饭归晚餐", "move"),
        ("去掉早饭里的米饭", "delete"),
        ("米饭不要归晚饭", "move"),
        ("米饭别算晚餐", "move"),
        ("米饭别放晚餐那一栏", "move"),
        ("米饭那条，早餐那栏才对", "move"),
        ("米饭那条，晚饭那栏才对", "delete"),
        ("米饭那条，晚饭那栏才对", "grams"),
    ],
)
def test_wrong_source_or_negated_assignment_has_no_preview(menu, text, action):
    c, _, _, q, _, _ = menu
    q.append([correction(action)])
    task = send(c, text)
    assert not task["result"].get("proposal")
    assert len(c.get(LEDGER).json()["entries"]) == 2


def test_destination_alone_does_not_choose_between_two_servings(menu):
    c, _, _, q, _, _ = menu
    c.post(LEDGER, json=save(item(amount=150))).raise_for_status()
    q.append([correction("move")])
    assert not send(c, "米饭那条，晚饭那栏才对")["result"].get("proposal")


def test_destination_does_not_justify_a_second_change_in_the_same_tool_call(menu):
    c, _, _, q, _, _ = menu
    change = {"day": DAY, "row": 1, "toMeal": "dinner", "grams": 80}
    q.append(
        [
            call("get_records", {"day": DAY}),
            call("propose_changes", {"changes": [change]}),
            answer([], "keep"),
        ]
    )
    assert not send(c, "米饭那条，晚饭那栏才对")["result"].get("proposal")
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 100


@pytest.mark.parametrize(
    ("message", "choosing"),
    [
        ("顺便问一句，我今天吃了几样东西？", True),
        ("午饭都有哪几种食物？", False),
        ("今天一共吃了几顿", False),
    ],
)
def test_information_question_does_not_answer_an_open_choice(menu, message, choosing):
    c, _, _, q, _, _ = menu
    if choosing:
        c.post(LEDGER, json=save(item(amount=150))).raise_for_status()
    else:
        q.append([correction()])
    parent = send(c, "午餐米饭调到80克")
    q.append([answer([], "keep", reply="我看了今天已经入账的记录。")])
    aside = send(c, message, parent)
    assert aside["taskId"] != parent["taskId"]
    assert display(aside)["preserveTask"] and aside["result"]["kind"] == "answer"
    if choosing:
        follow = send(c, "150克那份", parent)
        assert amount(follow) == 80
    else:
        text = "在刚才那个数上再减15克"
        q.append([grams_response(65, text)])
        follow = send(c, text, parent)
        assert amount(follow) == 65
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 100


@pytest.mark.parametrize("text", ["我刚吃了几个草莓", "刚才吃的草莓，十几克"])
def test_indefinite_count_is_not_a_question(menu, text):
    c, _, _, q, _, _ = menu
    q.append([answer([{**FOOD, "name": "草莓", "amount": 15}])])
    assert display(send(c, text))["operation"] == "save"


def test_follow_after_aside(menu):
    c, _, _, q, _, _ = menu
    # Even a plausible clarification may carry an impossible draft/ledger
    # choice from the model. Only the ledger exists in this scenario.
    q.append(
        [
            answer(
                [],
                "keep",
                reply="火腿包含在原份量里吗？",
                intent={"kind": "clarify", "missing": "scope"},
            )
        ]
    )
    parent = send(c, "午餐煎蛋其实是火腿煎蛋")
    q.append([answer([], "keep", reply="这是试算结果。")])
    aside = send(c, "要是额外加10克，热量差多少？", parent, consultHint="1")
    assert aside["taskId"] != parent["taskId"]
    assert aside["result"]["kind"] == "answer" and display(aside)["preserveTask"]
    active = c.get("/api/v2/tasks", params={"day": DAY}).json()
    assert active["focus"] == parent["taskId"]
    assert active["tasks"][0]["version"] == parent["version"]
    q.clear()
    q.append([correction("replace")])
    result = send(c, "那个分量已经算进去了", parent)
    assert amount(result) == 70
    assert display(result)["rows"][0]["after"]["name"] == "火腿煎蛋"


def test_stale_confirmation_rejected_after_aside(menu):
    c, _, _, q, _, _ = menu
    q.append([correction()])
    parent = send(c, "午餐米饭应为80克")
    proof = show(c, parent)
    q.clear()
    q.append([answer([], "keep", reply="仍为原重量。")])
    aside = send(c, "如果按90克算会怎样？", parent)
    assert display(aside)["preserveTask"]
    assert confirm(c, parent, proof).status_code == 409
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 100
    assert_confirmed(c, parent)


def test_draft_only_keeps_meal_and_other_foods(writable):
    c, _, _, _, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    start = propose(c, draft(item(), item("豆腐"), meal="dinner"))
    result = send(c, "米饭调到80克", start)
    foods = display(result)["foods"]
    assert display(result)["operation"] == "save"
    assert display(result)["meal"] == "dinner"
    assert [(r["name"], r["amount"]) for r in foods] == [("米饭", 80), ("豆腐", 100)]
    assert foods[0]["nutrition"]["kcal"] == 88
    assert not c.get(LEDGER).json()["entries"] and not calls


@pytest.mark.parametrize("which", ["草稿", "已入账的那份"])
def test_disambiguate_scope_after_reload(menu, which):
    c, _, _, _, _, calls = menu
    start = propose(c, draft(item(amount=130)))
    proof = show(c, start)
    pending = send(c, "米饭调到80克", start)
    assert pending["status"] == "waiting_input"
    held = display(c.get(path(pending)).json())["heldDraft"]
    assert set(held) == {"day", "meal", "foods", "choices"}
    assert held["foods"][0]["amount"] == 130
    assert confirm(c, start, proof).status_code == 409
    t = send(c, which, pending)
    if which == "草稿":
        assert display(t)["operation"] == "save"
        assert display(t)["foods"][0]["amount"] == 80
    else:
        assert amount(t) == 80
        assert display(t)["rows"][0]["before"]["amount"] == 100
        assert t["taskId"] != pending["taskId"]
        assert display(c.get(path(pending)).json())["heldDraft"] == held
    assert not calls and len(c.get(LEDGER).json()["entries"]) == 2


@pytest.mark.parametrize(
    ("choice", "expected"),
    [
        ("150克那份", 80),
        ("150g的", 80),
        ("第二份，改成65克", 65),
        ("第二份改到六十五克", 65),
        ("第二份，现在要改成九十克", 90),
        ("第二份，现在想调整为九十四克", 94),
        ("后面那份改为92g", 92),
        ("150克那份调整到一百零三克", 103),
        ("150克那一份，改为75克", 75),
        ("第二份，按之前说的", 80),
    ],
)
def test_selection_is_not_the_new_weight(menu, choice, expected):
    c, _, _, _, _, calls = menu
    c.post(LEDGER, json=save(item(amount=150))).raise_for_status()
    first = send(c, "午餐米饭调到80克")
    t = send(c, choice, first)
    assert display(t)["rows"][0]["before"]["amount"] == 150
    assert amount(t) == expected and not calls
    assert [x["amount"] for x in c.get(LEDGER).json()["entries"]] == [100, 70, 150]


@pytest.mark.parametrize("name", ["杏鲍菇", "杂粮粥"])
def test_countermand_selects_a_row_but_retires_the_old_operation(menu, name):
    c, _, _, _, _, calls = menu
    c.post(LEDGER, json=save(item(name, amount=110), item(name, amount=175))).raise_for_status()
    first = send(c, f"午餐{name}调到85克")
    changed = send(c, "后面那份，不是要改成85克", first)
    assert changed["status"] == "waiting_input" and not changed["result"].get("proposal")
    after = send(c, "123克", changed)
    assert display(after)["rows"][0]["before"]["amount"] == 175
    assert amount(after) == 123 and not calls
    assert c.get(LEDGER).json()["entries"][-1]["amount"] == 175


def test_new_operation_after_a_selection_does_not_also_resize(menu):
    c, _, _, q, _, _ = menu
    c.post(LEDGER, json=save(item(amount=185))).raise_for_status()
    first = send(c, "午餐米饭调到82克")
    q.append([correction("move", row=3)])
    after = send(c, "第二份移到晚餐", first)
    row = display(after)["rows"][0]
    assert row["before"]["meal"] == "lunch" and row["after"]["meal"] == "dinner"
    assert row["before"]["amount"] == row["after"]["amount"] == 185
    assert c.get(LEDGER).json()["entries"][-1]["meal"] == "lunch"


@pytest.mark.parametrize("change", ["最后秤上显示九十四克", "归到晚餐", "等我想清楚"])
def test_model_may_not_reintroduce_a_stale_value(menu, change):
    c, _, _, q, _, _ = menu
    c.post(LEDGER, json=save(item(amount=185))).raise_for_status()
    first = send(c, "午餐米饭调到80克")
    q.append([correction("grams", row=3)])
    after = send(c, "第二份，" + change, first)
    assert not after["result"].get("proposal")
    assert c.get(LEDGER).json()["entries"][-1]["amount"] == 185


def test_unmatched_or_nonunique_weight_does_not_replace_the_pending_value(menu):
    c, _, _, _, _, calls = menu
    c.post(LEDGER, json=save(item(amount=100))).raise_for_status()
    first = send(c, "午餐米饭调到80克")
    for choice in ("100克那份", "175克的"):
        first = send(c, choice, first)
        assert first["status"] == "waiting_input" and not first["result"].get(
            "proposal"
        )
    assert amount(send(c, "第二份", first)) == 80 and not calls


def test_same_name_preserves_amount_and_selected_row(menu):
    c, _, _, _, _, calls = menu
    c.post(LEDGER, json=save(item(amount=150))).raise_for_status()
    first = send(c, "午餐米饭调到80克")
    assert "100" in display(first)["reply"] and "150" in display(first)["reply"]
    retry = send(c, "第九份", first)
    assert retry["status"] == "waiting_input"
    result = send(c, "后面那份", retry)
    assert display(result)["rows"][0]["before"]["amount"] == 150
    assert amount(result) == 80 and not calls
    proof = show(c, result)
    receipt = assert_confirmed(c, result, proof)
    assert assert_confirmed(c, result, proof) == receipt
    assert [x["amount"] for x in c.get(LEDGER).json()["entries"]] == [100, 70, 80]


@pytest.mark.parametrize(
    ("text", "expected"), [("还剩20克", 80), ("只吃了20克", 20), ("少吃20克", 80)]
)
def test_three_quantity_meanings(menu, text, expected):
    c, _, _, _, _, calls = menu
    t = send(c, "午餐米饭" + text)
    assert amount(t) == expected and not calls


def test_switch_from_question_to_dinner(menu):
    c, _, _, q, _, _ = menu
    q.append([ask()])
    initial = send(c, "午餐煎蛋其实是火腿煎蛋")
    q.append([answer([{**FOOD, "name": "紫米饭", "sodiumMg": 2}])])
    t = send(c, "晚餐吃了100克紫米饭", initial, selectedMeal="dinner")
    assert t["taskId"] != initial["taskId"] and display(t)["operation"] == "save"
    assert display(t)["meal"] == "dinner" and display(t)["foods"][0]["name"] == "紫米饭"
    assert c.get(path(initial)).json()["version"] == initial["version"]
    assert len(c.get(LEDGER).json()["entries"]) == 2


def test_cancel_supersedes_confirmation(menu):
    c, _, _, q, _, _ = menu
    q.append([correction()])
    t = send(c, "午餐米饭调到80克")
    proof = show(c, t)
    cancelled = send(c, "算了别动了", t)
    assert cancelled["taskId"] == t["taskId"] and cancelled["status"] == "completed"
    assert confirm(c, t, proof).status_code == 409
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 100


def test_cross_day_move_requires_read_and_guards_both_days(menu):
    c, _, _, q, _, _ = menu
    prev = "2026-12-20"
    c.post(LEDGER, json=save(item("荞麦面"), day=prev)).raise_for_status()
    q.append(
        [
            call("get_records", {"day": prev}),
            call(
                "propose_changes",
                {
                    "changes": [
                        {"day": prev, "row": 1, "toDay": DAY, "toMeal": "dinner"}
                    ]
                },
            ),
            answer([], "keep"),
        ]
    )
    t = send(c, "昨天中午那份归到今天晚饭")
    row = display(t)["rows"][0]
    assert row["before"]["day"] == prev and row["after"]["day"] == DAY
    assert row["after"]["name"] == "荞麦面" and row["after"]["meal"] == "dinner"
    proof = show(c, t)
    c.post(LEDGER, json=save(item("牛肉"))).raise_for_status()
    conflict = confirm(c, t, proof)
    assert conflict.status_code == 409 and conflict.json()["code"] == "resource_changed"
    assert any(
        x["name"] == "荞麦面" and x["day"] == prev
        for x in c.get(LEDGER.replace(DAY, prev)).json()["entries"]
    )


def test_scope_only_lunch(menu):
    c, _, _, q, _, _ = menu
    c.post(LEDGER, json=save(item(amount=59), meal="breakfast")).raise_for_status()
    q.append([correction()])
    t = send(c, "别改早餐，只把午餐的米饭调到80克")
    assert amount(t) == 80
    assert_confirmed(c, t)
    assert [x["amount"] for x in c.get(LEDGER).json()["entries"]] == [80, 70, 59]


def test_no_price_memory_or_spurious_draft(menu):
    c, _, _, q, _, calls = menu
    q.append([answer([], action="keep", reply="每500克12元。")])
    send(c, "这家米饭的单价是每500克12元")
    t = send(c, "那你记住这个")
    assert "暂不支持" in display(t)["reply"] and t["result"]["kind"] == "answer"
    assert not display(t)["foods"] and len(calls) == 1


def test_another_actor_cannot_borrow_a_question_even_for_a_read(menu):
    c, b, _, q, flags, _ = menu
    flags["accounts"].append("other")
    q.append([ask()])
    t = send(c, "午餐煎蛋其实是火腿煎蛋")
    for text in ("包含在内", "如果多10克呢？"):
        r = b.post(
            TURNS,
            data=query(
                kind="meal",
                text=text,
                taskId=t["taskId"],
                expectedVersion=t["version"],
                allowEdit="1",
                consultHint="0",
            ),
        )
        assert r.status_code in (403, 404, 409) and "煎蛋" not in r.text
    assert c.get(path(t)).json()["version"] == t["version"]


@pytest.mark.parametrize(
    "bad",
    [
        correction("delete"),
        correction("move"),
        correction("half"),
        correction("grams", 2),
        answer(
            [],
            action="revise",
            revision={"op": "grams", "amount": 80},
            rows=[1],
            intent={"kind": "revise_record", "target": "r1", "quote": "杜撰的原话"},
        ),
    ],
)
def test_direct_rejects_inconsistent_candidates(menu, bad):
    c, _, _, q, _, _ = menu
    q.append([bad])
    t = send(c, "午餐米饭应为80克")
    assert t["result"]["kind"] != "proposal"
    assert [x["amount"] for x in c.get(LEDGER).json()["entries"]] == [100, 70]


def test_no_progress_tool_loop_is_bounded(menu):
    c, _, store, q, _, calls = menu
    read = call("get_records", {"day": DAY})
    q.append([read, read, answer([], action="keep", reply="米饭要改到多少克？")])
    t = send(c, "午餐米饭可能记多了")
    assert t["status"] == "waiting_input"
    assert len(calls) == 3 and not calls[-1][2]
    with store.connection() as db:
        info = json.loads(
            db.execute(
                "select payload from agent_runs where key=?", (t["turnId"],)
            ).fetchone()[0]
        )["context"]
    assert info["lastToolError"] == "no_progress" and info["toolAttempts"] == 2
    assert amount(send(c, "80克", t)) == 80


def test_repair_unread_proposal(menu):
    c, _, _, q, _, calls = menu
    op = call("propose_changes", {"changes": [{"day": DAY, "row": 1, "grams": 80}]})
    q.append([op, call("get_records", {"day": DAY}), op, answer([], action="keep")])
    t = send(c, "把午餐米饭定在80克就行")
    assert amount(t) == 80 and "needs_read" in str(calls[-1])


def test_observe_only_enumerated_counts_and_proposal_lifecycle(menu):
    from test_ops import summary

    c, _, store, q, _, _ = menu
    entry = propose(c, draft(item("SYNTHETIC_PRIVATE")))
    q.append([correction()])
    t = send(c, "能不能把午餐米饭调到80克？", consultHint="1", routingClient="1")
    first = summary(store.path)["byPolicy"][POLICY]["routing"]
    assert first["entry"] == {"manual": 1, "turn": 1}
    assert first["proposals"] == {"not_presented": 2}
    assert first["counts"]["visibleProposal"] == first["counts"]["consultHint"] == 1
    show(c, t)
    show(c, t)
    second = summary(store.path)["byPolicy"][POLICY]["routing"]
    assert second["proposals"] == {"unconfirmed": 1, "not_presented": 1}
    assert second["counts"]["presented"] == 1
    assert_confirmed(c, t)
    with store.transaction() as db:
        db.execute(
            "update agent_runs set payload=json_set(payload,'$.context.path','SYNTHETIC_PRIVATE','$.context.toolAttempts',5001)"
        )
    data = summary(store.path)
    route = data["byPolicy"][POLICY]["routing"]
    assert route["proposals"] == {"committed": 1, "not_presented": 1}
    assert route["path"] == {"other": 2}
    assert all(
        s not in json.dumps(data, ensure_ascii=False)
        for s in ("SYNTHETIC_PRIVATE", "米饭", "5001", t["turnId"], entry["taskId"])
    )


def test_aside_reply_cannot_confirm_newly_focused_preview(menu, monkeypatch):
    monkeypatch.setattr("daybites.application.proposals.today", lambda: DAY)
    c, *_ = menu
    t = propose(c, draft(item("馄饨")))
    original = show(c, t)
    x = send(c, "今天吃了什么", t)
    assert display(x)["preserveTask"]
    assert confirm(c, t, original).status_code == 409
    ref = show(c, t)
    result = confirm(c, t, {**ref, "text": "好"})
    assert result.status_code == 409 and result.json()["code"] == "explicit_button"
    assert_confirmed(c, t)
    assert len(c.get(LEDGER).json()["entries"]) == 3


def test_readonly_photo_verification_has_one_image_call_and_no_proposal(menu):
    c, _, _, q, _, calls = menu
    q.append([answer([], "keep", photoText="盘内有三块")])
    first = send(c, "拍了个盘子", images=1, consult="1")
    calls.clear()
    q.append([answer([], "keep", reviewPhotoGroup=1)])
    send(
        c,
        "不用再看照片，只根据文字回答",
        consult="1",
        retryPhotoTurn=display(first)["photoTurn"],
    )
    assert len(calls) == 1 and "review_photo" not in str(calls[0][2])
    calls.clear()
    q.append([call("review_photo", {"group": 1})])
    blocked = send(c, "盘里到底有几块？请按画面核实", consult="1")
    assert [stage for stage, *_ in calls] == ["meal"]
    assert not display(blocked).get("photoText") and "image_url" not in str(calls)
    calls.clear()
    q.append(
        [
            {"stage": "photoReview", "message": {"content": "三块"}},
            answer([], "keep", reply="三块"),
        ]
    )
    t = send(c, "盘里到底有几块？请按画面核实", consult="1",
             retryPhotoTurn=display(first)["photoTurn"])
    assert display(t)["photoText"] == "三块" and not t["result"].get("proposal")
    assert [stage for stage, *_ in calls] == ["photoReview", "meal"]
    assert "review_photo" not in str(calls[-1][2])
    for stage, inputs, tools, _ in calls:
        assert "propose_changes" not in str(tools)
        assert ("image_url" in str(inputs)) == (stage == "photoReview")


@pytest.mark.parametrize("revoked", [True, False])
def test_stale_or_disabled_review_never_opens_media(menu, revoked):
    c, _, store, q, flags, calls = menu
    q.append([answer([], "keep", reply="看到了。", photoText="一只盘子")])
    t = send(c, "只看盘子，不记账", images=1)
    key = display(t)["photoTurn"]
    calls.clear()
    if revoked:
        flags["v2_media_review"] = False
    else:
        with store.transaction() as db:
            db.execute("UPDATE media SET expires=0")
    send(c, "再看看那张图", retryPhotoTurn=key, expect=403 if revoked else 404)
    assert not calls


def test_typed_memory_cannot_directly_persist_or_add_food(menu):
    c, _, _, q, _, _ = menu
    q.append(
        [
            answer(
                [],
                action="keep",
                intent={"kind": "remember"},
                habit={"quote": "我平时不喝汤", "text": "平时不喝汤"},
            )
        ]
    )
    t = send(c, "记住我平时不喝汤")
    assert display(t)["habit"] == "平时不喝汤" and not display(t)["foods"]
    assert not c.get(LEDGER).json().get("habits")
    q.append(
        [
            answer(
                [],
                action="keep",
                intent={"kind": "remember"},
                habit={"quote": "我平时吃饭少油", "text": "少油"},
            )
        ]
    )
    mismatch = send(c, "记住我平时不喝汤")
    assert not display(mismatch).get("habit")


def test_typed_unseen_expression_and_legacy_consult(menu):
    c, _, _, q, _, calls = menu
    q.append(
        [
            answer(
                [],
                action="revise",
                revision={"op": "grams", "amount": 80},
                intent={"kind": "revise_record", "target": "r1", "quote": "按80克算"},
            )
        ]
    )
    a = send(c, "中午那笔米饭按80克算就行了，可以吧？", consultHint="1")
    assert amount(a) == 80
    calls.clear()
    q.append([correction()])
    blocked = send(c, "午餐米饭调到80克", consult="1", canPropose="1")
    assert blocked["result"]["kind"] == "answer"
    assert "propose_changes" not in [t["function"]["name"] for t in calls[-1][2]]


def test_same_row_changed_before_answer_does_not_rebind(menu):
    c, _, _, q, _, _ = menu
    q.append([ask()])
    original = send(c, "午餐煎蛋其实是火腿煎蛋")
    q.append(
        [answer([], action="revise", revision={"op": "grams", "amount": 55}, rows=[2])]
    )
    other = send(c, "午餐煎蛋改为55克")
    assert_confirmed(c, other)
    failure = send(c, "按原量", original, expect=409)
    assert failure["result"]["code"] == "resource_changed"
    assert [r["amount"] for r in c.get(LEDGER).json()["entries"]] == [100, 55]


def test_same_batch_cannot_use_its_own_observations(menu):
    c, _, store, q, _, _ = menu
    read = call("get_records", {"day": DAY})
    op = call("propose_changes", {"changes": [{"day": DAY, "row": 1, "grams": 80}]})
    read["message"]["tool_calls"].append(
        {**op["message"]["tool_calls"][0], "id": "mixed"}
    )
    q.append([read, op, answer([], "keep", intent={"kind": "revise_record"})])
    t = send(c, "中午那笔米饭按80克算")
    assert amount(t) == 80
    with store.connection() as db:
        stats = json.loads(
            db.execute(
                "SELECT payload FROM agent_runs WHERE key=?", (t["turnId"],)
            ).fetchone()[0]
        )["context"]
    assert stats["lastToolError"] == "mixed_proposal"
    assert stats["toolRepaired"] == stats["newEvidence"] == 1


def test_answered_total_replaces_the_question_after_a_trial(menu):
    c, _, _, q, _, calls = menu
    q.append([answer([], "keep", intent={"kind": "clarify", "missing": ["total"]})])
    pending = send(c, "午餐煎蛋其实是火腿煎蛋，先问我火腿算不算在内")
    assert pending["status"] == "waiting_input"
    trial = send(c, "如果多吃10克，热量差多少？", pending, consultHint="1")
    assert not trial["result"].get("proposal")
    q.append([correction("replace")])
    current = send(c, "连火腿就在原来70克里，对吧？", pending, consultHint="1")
    ctx = json.loads(calls[-1][1][1]["content"])
    facts = ctx["任务约束"]
    assert facts["已选记录"]["name"] == "煎蛋" and facts["核实总重克"] == 70
    assert "待补充" not in facts and "刚刚入账的单品" not in ctx
    assert (
        amount(current) == 70
        and display(current)["rows"][0]["after"]["name"] == "火腿煎蛋"
    )
    assert [r["name"] for r in c.get(LEDGER).json()["entries"]] == ["米饭", "煎蛋"]


def test_rejected_replacement_stays_bound(menu):
    c, _, _, q, _, _ = menu
    q.append([ask()])
    first = send(c, "午餐煎蛋其实是火腿煎蛋")
    q.append([correction("replace", 1)])
    wrong = send(c, "还是原来的70克", first)
    assert wrong["status"] == "waiting_input" and not wrong["result"].get("proposal")
    q.append([correction("replace")])
    final = send(c, "保持原量", wrong)
    assert amount(final) == 70 and display(final)["rows"][0]["before"]["name"] == "煎蛋"


def grams_response(n, quote, **fields):
    return answer(
        [],
        action="revise",
        revision={"op": "grams", "amount": n},
        intent={"kind": "revise_record", "target": "r1", "quote": quote, **fields},
    )


@pytest.mark.parametrize(
    ("text", "value", "fields", "valid"),
    [
        ("有20克进垃圾桶了", 80, {}, True),
        ("分出去了20克", 80, {"delta": "subtract"}, True),
        ("分出去了20克", 75, {"delta": "subtract"}, False),
        ("应为20克", 80, {"delta": "subtract"}, False),
        ("调整到20克就可以", 80, {}, False),
        ("改为20克", 20, {}, True),
    ],
)
def test_quoted_delta_and_absolute_amount(menu, text, value, fields, valid):
    c, _, _, queue, _, _ = menu
    queue.append([grams_response(value, text, **fields)])
    result = send(c, "午餐米饭，" + text)
    if valid:
        assert amount(result) == value
    else:
        assert result["result"]["kind"] != "proposal"
    assert [r["amount"] for r in c.get(LEDGER).json()["entries"]] == [100, 70]


@pytest.mark.parametrize(
    ("reply", "new", "valid"),
    [
        ("在刚才那个数上再减15克", 65, True),
        ("在刚才的基础上减去15克", 65, True),
        ("在刚才那个数上再减15克", 85, False),
        ("原记录少吃15克", 85, True),
        ("噢，还是按75克算吧", 75, True),
        ("确认，不过改成75克", 75, True),
    ],
)
def test_preview_and_record_have_distinct_bases(menu, reply, new, valid):
    c, _, _, queue, _, _ = menu
    queue.append([correction()])
    first = send(c, "能不能把午餐米饭调到80克？")
    assert amount(first) == 80
    proof = show(c, first)
    if not reply.startswith("确认"):
        queue.append([grams_response(new, reply)])
    result = send(c, reply, first)
    if valid:
        assert amount(result) == new
        assert display(result)["rows"][0]["before"]["amount"] == 100
    else:
        assert result["result"]["kind"] != "proposal"
    assert confirm(c, first, proof).status_code == 409
    assert [r["amount"] for r in c.get(LEDGER).json()["entries"]] == [100, 70]


@pytest.mark.parametrize(
    ("first", "second", "references", "valid"),
    [
        (80, 55, None, True),
        (80, 55, "r1,r2", True),
        (80, 55, ["r2", "r1"], True),
        (80, 55, ["r1", "r3"], False),
        (80, 55, "r1", False),
        (80, 55, "r1,r1", False),
        (80, 55, "r1,r2,other", False),
        (80, 10, None, False),
        (55, 80, None, False),
    ],
)
def test_batch_quantities_are_verified_per_food(menu, first, second, references, valid):
    c, _, _, queue, _, calls = menu
    read = call("get_records", {"day": DAY})
    batch = call(
        "propose_changes",
        {
            "changes": [
                {"day": DAY, "row": 1, "grams": first},
                {"day": DAY, "row": 2, "grams": second},
            ]
        },
    )
    intent = {"kind": "revise_record", "target": references}
    queue.append([read, batch, answer([], "keep", intent=intent)])
    result = send(c, "午餐米饭改为80克，煎蛋改为55克")
    ctx = json.loads(calls[0][1][1]["content"])
    assert not ctx["允许改账"] and ctx["允许查询后批量预览"]
    assert ctx["任务约束"]["更正路径"] == "查询后批量预览"
    assert [r["amount"] for r in c.get(LEDGER).json()["entries"]] == [100, 70]
    if valid:
        assert [r["after"]["amount"] for r in display(result)["rows"]] == [80, 55]
        assert_confirmed(c, result)
        assert [r["amount"] for r in c.get(LEDGER).json()["entries"]] == [80, 55]
    else:
        assert result["result"]["kind"] != "proposal"


def test_switch_while_waiting_for_scope_preserves_draft(menu):
    c, _, _, queue, _, _ = menu
    start = propose(c, draft(item(amount=130)))
    pending = send(c, "米饭调到80克", start)
    assert pending["status"] == "waiting_input"
    queue.append([answer([{**FOOD, "name": "紫米饭", "sodiumMg": 2}])])
    dinner = send(c, "晚餐吃了100克紫米饭", pending, selectedMeal="dinner")
    assert dinner["taskId"] != pending["taskId"]
    assert display(dinner)["meal"] == "dinner"
    assert [f["name"] for f in display(dinner)["foods"]] == ["紫米饭"]
    held = c.get(path(pending)).json()
    assert held["version"] == pending["version"]
    assert display(held)["heldDraft"]["foods"][0]["amount"] == 130
    revised = send(c, "草稿", held)
    assert display(revised)["foods"][0]["amount"] == 80
    assert [r["amount"] for r in c.get(LEDGER).json()["entries"]] == [100, 70]


@pytest.mark.parametrize(
    "text", ["昨天晚餐吃米粉，今天午餐吃包子", "周一吃了米饭，周二吃了香蕉"]
)
def test_multi_day_foods_cannot_be_combined_into_one_draft(menu, text):
    c, _, _, _, _, calls = menu
    t = send(c, text, multipleDays="1", planMeal="1")
    assert t["result"]["kind"] == "answer" and "按日期分开" in display(t)["reply"]
    assert not calls and [r["amount"] for r in c.get(LEDGER).json()["entries"]] == [
        100,
        70,
    ]


@pytest.mark.parametrize(
    ("message", "kind"),
    [
        ("午餐米饭能不能改成80克？", "grams"),
        ("午餐的米饭能不能删了呀？", "delete"),
    ],
)
def test_modal_request_is_not_a_veto(menu, message, kind):
    c, _, _, q, _, calls = menu
    q.append([correction(kind)])
    t = send(c, message, consultHint="1")
    assert display(t)["operation"] == "edit"
    assert any(tool["function"]["name"] == "propose_changes" for tool in calls[0][2])
    assert len(c.get(LEDGER).json()["entries"]) == 2


@pytest.mark.parametrize(
    "message",
    [
        "午餐米饭我想了解一下少吃20克能少摄入多少？",
        "午餐米饭能不能别改成80克？",
        "不能改动午餐米饭，按80克试算",
        "午餐米饭少吃20克会不会好一点",
    ],
)
def test_calculation_and_refusal_precede_shortcuts(menu, message):
    c, _, _, q, _, calls = menu
    q.append([correction()])
    result = send(c, message)
    assert result["result"]["kind"] == "answer"
    assert not display(result).get("foods")
    assert not any(
        t["function"]["name"] == "propose_changes"
        for _, _, tools, _ in calls
        for t in tools
    )
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 100


def test_a_veto_does_not_swallow_the_actual_question(menu):
    c, _, _, _, _, calls = menu
    result = send(c, "我只想知道午餐米饭少吃20克能少摄入多少，先别动原记录")
    reply = display(result)["reply"]
    assert "110" in reply and "88" in reply and "-22" in reply
    assert not calls and not result["result"].get("proposal")
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 100


def test_unmatched_name_requires_a_real_selection_and_retains_grams(menu):
    c, _, _, q, _, calls = menu
    q.append([grams_response(80, "按80克")])
    first = send(c, "中午记的那个主食，多报了，按80克")
    assert first["status"] == "waiting_input"
    assert "米饭" in display(first)["reply"] and "煎蛋" in display(first)["reply"]
    invalid = send(c, "第三份", first)
    assert invalid["status"] == "waiting_input"
    result = send(c, "前一份", invalid)
    assert display(result)["rows"][0]["before"]["name"] == "米饭"
    assert amount(result) == 80 and len(calls) == 1


@pytest.mark.parametrize(
    ("text", "kind", "expected_calls"),
    [
        ("八十克", "grams", 0),
        ("这碗之前看错了，刚核对过是八十克", "grams", 1),
        ("其实要算到晚餐", "move", 1),
    ],
)
def test_freeform_answer_keeps_the_bound_row(menu, text, kind, expected_calls):
    c, _, _, q, _, calls = menu
    pending = send(c, "午餐米饭改一下")
    if expected_calls:
        q.append([correction(kind)])
    t = send(c, text, pending)
    assert len(calls) == expected_calls
    row = display(t)["rows"][0]
    assert row["before"]["name"] == "米饭"
    assert row["after"]["amount"] == (80 if kind == "grams" else 100)
    assert row["after"]["meal"] == ("lunch" if kind == "grams" else "dinner")
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 100


def test_preview_relative_trial_is_read_only(menu):
    c, _, _, q, _, calls = menu
    q.append([correction()])
    first = send(c, "午餐米饭调到80克")
    aside = send(c, "如果在刚才的基础上再减10克，热量差多少？", first)
    assert display(aside)["preserveTask"]
    assert "80 克到 70 克" in display(aside)["reply"]
    assert "88 到 77 kcal" in display(aside)["reply"]
    assert not aside["result"].get("proposal") and len(calls) == 1
    assert amount(c.get(path(first)).json()) == 80
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 100


def test_removing_an_ingredient_is_not_deletion(menu):
    c, _, _, q, _, _ = menu
    text = "午餐煎蛋里的火腿去掉，整体还是70克"
    q.append([correction("delete", 2)])
    denied = send(c, text)
    assert not denied["result"].get("proposal")
    q.append(
        [
            answer(
                [{**FOOD, "name": "煎蛋", "amount": 70}],
                action="revise",
                revision={"op": "replace"},
                rows=[2],
            )
        ]
    )
    proposed = send(c, text)
    assert display(proposed)["rows"][0]["after"]["name"] == "煎蛋"
    assert len(c.get(LEDGER).json()["entries"]) == 2


def test_an_amount_cannot_be_replaced_with_unrelated_nutrition(menu):
    c, _, _, q, _, _ = menu
    q.append(
        [
            answer(
                [{**FOOD, "name": "米饭", "amount": 80}],
                action="revise",
                revision={"op": "replace"},
                rows=[1],
            )
        ]
    )
    denied = send(c, "午餐米饭调到80克")
    assert not denied["result"].get("proposal")
    assert c.get(LEDGER).json()["entries"][0]["amount"] == 100


def test_policy_change_affects_only_new_tasks(menu):
    c, _, _, q, flags, _ = menu
    q.append([ask()])
    pending = send(c, "午餐煎蛋其实是火腿煎蛋")
    assert display(pending)["routingVersion"] == 1
    flags["v2_policy_version"] = POLICY.removesuffix(".routing")
    q.append([correction("replace")])
    current = send(c, "就在那70克里头", pending)
    assert amount(current) == 70 and display(current)["routingVersion"] == 1
    old = send(c, "午餐米饭改一下")
    assert "routingVersion" not in display(old)
    flags["v2_policy_version"] = POLICY
    revised = send(c, "80克", old)
    assert amount(revised) == 80 and "routingVersion" not in display(revised)
    assert [r["amount"] for r in c.get(LEDGER).json()["entries"]] == [100, 70]
