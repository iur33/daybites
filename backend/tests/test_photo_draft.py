"""Photo selections, explicit references, and draft safety across turns."""

import json
from uuid import uuid4

import pytest
from test_agent import DAY, FOOD, answer, call
from test_policies import display, send
from test_routing import POLICY
from test_runtime_web import (
    PROPOSE,
    assert_confirmed,
    confirm,
    draft,
    path,
    propose,
    show,
)
from test_web import LEDGER, item

from daybites.domain.draft import preserve_edits

OK = {"stage": "audit", "message": {"content": '{"ok":true}'}}
MEAL = dict(FOOD, name="焗南瓜", sodiumMg=9)


def picture(c, q, *results, parent=None, count=1):
    q.append(list(results) or [answer([MEAL]), OK])
    return send(c, "", parent, images=count, newMeal="1", selectedMeal="dinner")


def test_panels_are_not_files_and_do_not_suppress_an_estimate(writable):
    c, _, _, q, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    panels = [
        {
            "photos": [{"n": 1, "role": "before"}, {"n": 2, "role": "after"}],
            "items": [1, 2],
        }
    ]
    first = answer([MEAL, dict(MEAL, name="芦笋")], photoGroups=panels, safePhotos=True)
    task = picture(c, q, first, OK)
    result = display(task)
    assert len(calls) == 2 and "本次上传文件数" in str(calls[-1])
    assert [f["name"] for f in result["foods"]] == [MEAL["name"], "芦笋"]
    assert "估计量" in result["reply"] and "芦笋" in result["photoText"]
    assert not c.get(LEDGER).json()["entries"]


def test_repeated_photo_is_advisory_only_and_keeps_both_drafts(writable):
    c, _, _, q, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    first = picture(c, q)
    second = picture(c, q)
    assert not display(first).get("photoSeen")
    assert display(second)["photoSeen"] is True
    assert first["taskId"] != second["taskId"]
    assert display(second)["foods"] == display(first)["foods"]
    assert c.get(path(first)).json()["status"] == "awaiting_confirmation"
    assert not c.get(LEDGER).json()["entries"]


def test_invalid_portion_omits_only_the_unsupported_row(writable):
    c, _, _, q, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    groups = [
        {
            "photos": [{"n": 1, "role": "before"}, {"n": 2, "role": "after"}],
            "items": [1, 2],
        }
    ]
    valid = dict(MEAL, portion={"before": 155, "waste": 5, "left": 35})
    invalid = dict(MEAL, name="烧豆腐", portion={"before": 50, "waste": 0, "left": 60})
    task = picture(c, q, answer([invalid, valid], photoGroups=groups), OK, count=2)
    result = display(task)
    assert len(result["foods"]) == 1 and result["foods"][0]["amount"] == 115
    assert "烧豆腐" in result["reply"] and "暂未计入" in result["reply"]
    assert "烧豆腐" not in result["photoText"]
    assert not c.get(LEDGER).json()["entries"]


@pytest.mark.parametrize("count,indices", [(1, [1]), (2, [1, 2, 3]), (2, [1, 2])])
def test_no_draft_without_any_valid_portion(writable, count, indices):
    c, _, _, q, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    groups = [{"photos": [{"n": i, "role": "after"} for i in indices], "items": [1]}]
    task = picture(c, q, answer([MEAL], photoGroups=groups), OK, count=count)
    assert task["status"] == "waiting_input" and not display(task).get("foods")
    assert not c.get(LEDGER).json()["entries"]


@pytest.mark.parametrize("count", [1, 2, 3])
def test_selection_ignores_last_receipt_and_rechecks_empty_guess(writable, count):
    c, _, _, q, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    saved = propose(c, draft(item("旧记录甲"), meal="snack"))
    assert_confirmed(c, saved)
    before = c.get(LEDGER).json()["entries"]
    invalid = answer(
        [], "keep", photoText="已记入的旧菜", reply="重复", leftoverGrams=10
    )
    fixed = answer([MEAL], photoText="能看到南瓜")
    fixed["stage"] = "audit"
    fresh = picture(c, q, invalid, fixed, count=count)
    assert [s for s, *_ in calls] == ["meal", "audit"]
    for _, messages, tools, _ in calls:
        assert "旧记录甲" not in str(messages) and "已记入的旧菜" not in str(messages)
        assert len(messages[1]["content"]) == count + 1 and tools == []
    d = display(fresh)
    assert d["operation"] == "save" and d["photoDraft"]
    assert d["foods"][0]["name"] == MEAL["name"]
    assert d["photoText"] == "能看到南瓜" and d["meal"] == "dinner"
    assert c.get(LEDGER).json()["entries"] == before


def test_new_image_breaks_unanswered_question_but_keeps_own_followups(writable):
    c, _, _, q, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    first = picture(c, q, answer([], "keep", reply="猜测旧照片"), OK)
    assert first["status"] == "waiting_input"
    assert "猜测旧照片" not in display(first)["reply"]
    second = picture(c, q, answer([MEAL], photoText="本次照片摘要"), OK, parent=first)
    assert second["taskId"] != first["taskId"]
    assert display(first)["reply"] not in str(calls[-2])
    calls.clear()
    q.append(
        [
            answer(
                [
                    dict(
                        FOOD,
                        name="蒸山药",
                        sodiumMg=5,
                        draftRow=1,
                        changeQuote="换成蒸山药",
                    )
                ]
            )
        ]
    )
    third = send(c, "换成蒸山药", second)
    assert display(third)["foods"][0]["name"] == "蒸山药"
    assert third["taskId"] == second["taskId"]
    assert "本次照片摘要" in str(calls) and "image_url" not in str(calls)
    assert display(first)["reply"] not in str(calls)
    assert display(third)["originalDraft"]["foods"] == display(second)["foods"]
    assert not c.get(LEDGER).json()["entries"]


@pytest.mark.parametrize(
    "result",
    [
        answer([], "keep", reply="我来复查原图。"),
        answer([], "keep", reviewPhotoGroup=1),
        call("review_photo", {"group": 1}),
    ],
)
def test_model_cannot_reopen_images_without_selection(writable, result):
    c, _, _, q, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    initial = picture(c, q)
    calls.clear()
    q.append([result])
    send(c, "根据描述简单说说你的判断", initial)
    assert [s for s, *_ in calls] == ["meal"]
    for _, messages, tools, _ in calls:
        assert "image_url" not in str(messages)
        assert "review_photo" not in str(tools)


def test_untrusted_clear_keeps_editable_snapshot(writable):
    c, _, _, q, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    start = picture(c, q)
    edited = propose(c, draft(item("豆干", amount=123, note="已称重"), parent=start))
    q.append([answer([], "clear", reply="已经清空")])
    retained = send(c, "能否调整做法", edited)
    assert display(retained)["foods"] == display(edited)["foods"]
    assert display(retained)["originalDraft"] == display(edited)["originalDraft"]
    assert retained["status"] == "awaiting_confirmation"
    assert "已经清空" not in display(retained)["reply"]
    assert not c.get(LEDGER).json()["entries"]


@pytest.mark.parametrize(
    "name,addition,quantity,join",
    [("南瓜粥", "酸奶", 68, "，还喝了"), ("荞麦面", "酱萝卜", 135, "并补上")],
)
def test_two_changes_in_one_turn_reach_the_same_draft(
    writable, name, addition, quantity, join
):
    c, _, _, q, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    start = propose(c, draft(item(name, note="保留称重来源"), item("无关配菜")))
    request = f"草稿{name}改成{quantity}克"
    q.append(
        [
            answer(
                [
                    dict(
                        MEAL,
                        name=name,
                        amount=quantity,
                        draftRow=1,
                        changeQuote=request,
                    ),
                    dict(MEAL, name=addition, draftRow=0, changeQuote=join + addition),
                ]
            )
        ]
    )
    result = send(c, request + join + addition, start)
    assert len(calls) == 1 and request + join + addition in str(calls)
    rows = display(result)["foods"]
    assert [r["name"] for r in rows] == [name, "无关配菜", addition]
    assert rows[0]["amount"] == quantity and rows[0]["note"] == "保留称重来源"
    assert rows[1] == display(start)["foods"][1]
    assert display(result)["originalDraft"]["foods"] == display(start)["foods"]
    assert not c.get(LEDGER).json()["entries"]


@pytest.mark.parametrize(
    "assignment,meal",
    [
        ("整餐转到早饭", "breakfast"),
        ("把这顿归到加餐", "snack"),
        ("餐次改到晚餐", "dinner"),
        ("晚餐还有活动", "lunch"),
        ("跟晚餐的那份差不多", "lunch"),
    ],
)
def test_meal_assignment_is_independent_of_changed_rows(writable, assignment, meal):
    c, _, _, q, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    start = propose(c, draft(item("丸子"), item("海带"), meal="lunch"))
    change = "草稿里的丸子改到78克"
    q.append(
        [answer([dict(MEAL, name="丸子", amount=78, draftRow=1, changeQuote=change)])]
    )
    result = send(c, change + "，" + assignment, start)
    data = display(result)
    assert data["meal"] == meal and data["originalDraft"]["meal"] == "lunch"
    assert all((row.get("mealHint") or meal) == meal for row in data["foods"])
    assert [f["amount"] for f in data["foods"]] == [78, 100]
    assert not c.get(LEDGER).json()["entries"]


def merge(a, b):
    return {
        "clientTurnId": str(uuid4()),
        "windowDay": DAY,
        "taskId": a["taskId"],
        "expectedVersion": a["version"],
        "merge": {"taskId": b["taskId"], "expectedVersion": b["version"]},
    }


def test_join_selected_drafts_preserves_both_until_merge_and_writes_only_once(writable):
    c, _, _, q, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    old = propose(c, draft(item("焦糖布丁", amount=112), meal="breakfast"))
    proof = show(c, old)
    new = picture(c, q)
    request = merge(new, old)
    joined = propose(c, request)
    assert propose(c, request) == joined
    assert display(joined)["meal"] == "breakfast"
    assert [f["name"] for f in display(joined)["foods"]] == ["焦糖布丁", MEAL["name"]]
    assert c.get(path(old)).json()["status"] == "cancelled"
    assert confirm(c, old, proof).status_code == 409
    assert not c.get(LEDGER).json()["entries"]
    assert_confirmed(c, joined)
    assert len(c.get(LEDGER).json()["entries"]) == 2


@pytest.mark.parametrize(
    "failure", ["different_account", "stale", "same", "unselected"]
)
def test_merge_rejects_wrong_drafts(writable, failure):
    c, other, _, q, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    old = propose(c, draft(item("原菜")))
    current = picture(c, q)
    body = merge(current, old)
    if failure == "different_account":
        body["merge"]["taskId"] = str(uuid4())
    elif failure == "stale":
        body["merge"]["expectedVersion"] += 1
    elif failure == "same":
        body = merge(current, current)
    else:
        body = merge(old, current)
    assert c.post(PROPOSE, json=body).status_code in (400, 403, 404, 409, 422)
    assert other.get(path(current)).status_code in (403, 404)
    for task in (old, current):
        assert c.get(path(task)).json()["version"] == task["version"]
    assert not c.get(LEDGER).json()["entries"]


def test_rows_preserve_same_name_servings_without_language_heuristics():
    first = item("菌菇汤", amount=123, note="先盛的")
    second = item("菌菇汤", amount=57, note="后来添的")
    prior = {"foods": [first, second]}
    updated = item("菌菇汤", amount=62)
    out = preserve_edits(prior, [updated], "后面的按62克", [(2, "后面的按62克")])
    assert out[0] == first and out[1]["amount"] == 62
    assert out[1]["note"] == "后来添的"
    assert json.loads(json.dumps(prior))["foods"][1]["amount"] == 57
    for links in ([(3, "62")], [(1, "不存在")], [(None, "62")]):
        with pytest.raises(ValueError):
            preserve_edits(prior, [updated], "后面的按62克", links)
    side = item("小菜")
    expected = [first, second, side]
    assert preserve_edits(prior, [side], "外带小菜") == expected
    assert preserve_edits(prior, [side], "外带小菜", [(0, "外带小菜")]) == expected


@pytest.mark.parametrize("fresh", [False, True])
def test_one_file_with_caption_cannot_create_a_phantom_second_image(writable, fresh):
    c, _, _, q, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    panels = [
        {
            "photos": [{"n": 1, "role": "before"}, {"n": 2, "role": "after"}],
            "items": [1, 2],
        }
    ]
    first = dict(MEAL, portion={"before": 155, "waste": 5, "left": 35})
    second = dict(MEAL, name="豆干", amount=62)
    q.append([answer([first, second], photoGroups=panels, safePhotos=True), OK])
    text = "午餐，焗南瓜实际吃了90克"
    task = send(c, text, images=1, ask=text, **({"newMeal": "1"} if fresh else {}))
    view = display(task)
    assert len(calls) == 2 and "本次上传文件数" in str(calls[-1])
    assert [f["amount"] for f in view["foods"]] == [90, 62]
    assert "请核对" in view["reply"]
    assert not c.get(LEDGER).json()["entries"]


@pytest.mark.parametrize(
    "indices,rows,invalid",
    [
        ([1, 1], [1], False),
        ([1, 2], [2], False),
        ([1, 3], [1], False),
        ([1, 2], [1], True),
    ],
)
def test_caption_cannot_hide_invalid_evidence(writable, indices, rows, invalid):
    c, _, _, q, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    groups = [
        {
            "photos": [
                {"n": n, "role": "before" if i == 0 else "after"}
                for i, n in enumerate(indices)
            ],
            "items": rows,
        }
    ]
    row = (
        dict(MEAL, portion={"before": 50, "waste": 0, "left": 70}) if invalid else MEAL
    )
    q.append([answer([row], photoGroups=groups), OK])
    task = send(c, "请看这份午餐", images=1)
    assert not display(task).get("foods")
    assert not c.get(LEDGER).json()["entries"]
