"""Model output is a proposed patch against a server-bound version."""

from copy import deepcopy

import pytest
from test_web import item

from daybites.domain.draft import preserve_edits, reconcile


def rows():
    return {
        "foods": [
            item("小米粥", amount=165, note="称碗后净重"),
            item("蒸蛋", amount=83),
        ]
    }


@pytest.mark.parametrize("structured", [True, False])
@pytest.mark.parametrize("reverse", [True, False])
def test_omission_is_neither_removal_nor_replacement(structured, reverse):
    before = rows()
    extra = item("青豆", amount=48)
    clauses = ["小米粥原样保留", "另外添一份青豆48克"]
    text = "，".join(reversed(clauses) if reverse else clauses)
    links = [(0, "青豆48克")] if structured else None
    result = preserve_edits(before, [extra], text, links)
    assert result == [*rows()["foods"], extra]
    assert before == rows()


@pytest.mark.parametrize("structured", [True, False])
def test_omitted_unambiguous_change_is_reconciled_with_addition(structured):
    before = rows()
    extra = item("青豆", amount=48)
    links = [(0, "青豆48克")] if structured else None
    result = preserve_edits(
        before, [extra], "把小米粥减到一百二十克，另外加入青豆48克", links
    )
    assert [(r["name"], r["amount"]) for r in result] == [
        ("小米粥", 120),
        ("蒸蛋", 83),
        ("青豆", 48),
    ]
    assert result[0]["note"] == before["foods"][0]["note"]
    assert before == rows()


@pytest.mark.parametrize(
    "text,name,n,row,quote",
    [
        ("小米粥是76克，其余不变", "小米粥", 540, 1, "小米粥是76克"),
        ("小米粥是七十六克", "小米粥", 540, 1, "小米粥是七十六克"),
        ("小米粥是76克", "蒸蛋", 76, 2, "小米粥是76克"),
        ("小米粥是76克", "小米粥", 76, 2, "小米粥是76克"),
        ("小米粥是76克", "小米粥", 76, 1, "小米粥是99克"),
        ("我没说要把小米粥改成76克", "小米粥", 76, 1, "小米粥改成76克"),
        ("小米粥不是76克", "小米粥", 76, 1, "76克"),
        ("小米粥不动，蒸蛋是76克", "小米粥", 76, 1, "小米粥不动，蒸蛋是76克"),
        ("小米粥的口感很好", "小米粥", 540, 1, "口感很好"),
        ("小米粥的口感很好", "青豆", 540, 0, "口感很好"),
        ("小米粥是76克", "蹄筋", 76, 1, "小米粥是76克"),
        ("第一样80克，第二样75克", "蒸蛋", 80, 2, "第一样80克"),
        ("多添一份青豆48克", "青豆", 480, 0, "青豆48克"),
        ("小米粥按76毫升", "小米粥", 76, 1, "按76毫升"),
    ],
)
def test_draft_proposals_need_the_right_object_unit_amount_and_polarity(
    text, name, n, row, quote
):
    before = rows()
    with pytest.raises(ValueError):
        preserve_edits(before, [item(name, amount=n)], text, [(row, quote)])
    assert before == rows()


@pytest.mark.parametrize(
    "unit,amount", [("g", "七十六克"), ("mL", "七十六毫升"), ("mL", "76ml")]
)
def test_same_food_resizes_from_original_values_without_losing_provenance(unit, amount):
    initial = item(
        "饮品",
        unit=unit,
        amount=100,
        category="drink",
        note="自填配方",
        source="manual",
    )
    current = deepcopy(initial)
    quote = "饮品实际是" + amount
    out = preserve_edits(
        {"foods": [initial]},
        [dict(initial, amount=76, note="", source="estimate")],
        "刚称过，" + quote,
        [(1, quote)],
    )[0]
    assert (
        out["amount"] == 76 and out["source"] == "manual" and out["note"] == "自填配方"
    )
    assert out["nutrition"]["kcal"] == pytest.approx(
        current["nutrition"]["kcal"] * 0.76
    )
    assert initial == current


def test_qualified_change_to_one_nutrient_does_not_reestimate_the_whole_row():
    before = rows()
    patch = item(
        "蒸蛋", amount=83, nutrition={"kcal": 155, "carbs": 0, "fat": 50, "protein": 0}
    )
    out = preserve_edits(before, [patch], "蒸蛋的热量是155千卡，其他不变")
    assert out[1]["nutrition"] == {**before["foods"][1]["nutrition"], "kcal": 155}
    assert out[0] == before["foods"][0]
    with pytest.raises(ValueError):
        preserve_edits(before, [patch], "蒸蛋的热量是112千卡")


@pytest.mark.parametrize(
    "text",
    [
        "小米粥是15到20克",
        "小米粥改成15~20克",
        "小米粥改为80至100毫升",
        "小米粥改到-20克",
        "小米粥改到−20克",
        "小米粥改成十五到二十克",
        "小米粥改为20g-30g",
        "小米粥是半杯100mL还是20g",
        "小米粥改成1斤20克",
        "小米粥减掉20克黄油",
        "小米粥加20克青豆",
        "小米粥加了青豆20克",
        "小米粥大约七八十克",
        "小米粥是40克或60克",
        "小米粥的碳水只有20克",
        "小米粥标签写着每100克",
        "小米粥含20克蛋白质",
    ],
)
def test_partial_numeric_or_nutrition_evidence_does_not_grant_a_resize(text):
    before = rows()
    with pytest.raises(ValueError):
        preserve_edits(before, [item("小米粥", amount=20)], text)


@pytest.mark.parametrize("model_includes_resize", [True, False])
@pytest.mark.parametrize("extra", ["再添半碗紫菜汤", "我还喝了半杯谷物饮，约140毫升"])
def test_unfulfilled_extra_does_not_erase_a_separate_verified_portion(
    writable, model_includes_resize, extra
):
    from test_agent import FOOD, answer
    from test_policies import display, send
    from test_routing import POLICY
    from test_runtime_web import draft, path, propose
    from test_web import LEDGER

    c, _, _, queue, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    first = propose(c, draft(*rows()["foods"]))
    patch = (
        answer([{**FOOD, "name": "小米粥", "amount": 102}])
        if model_includes_resize
        else answer(
            [], action="revise", rows=[1], revision={"op": "grams", "amount": 99}
        )
    )
    queue.append([patch, {"stage": "audit", "message": {"content": '{"ok":true}'}}])
    text = "小米粥实际是102克，" + extra
    current = send(c, text, first, ask=text, routingClient="1")
    for task in (current, c.get(path(current)).raise_for_status().json()):
        response = display(task)
        assert [f["amount"] for f in response["foods"]] == [102, 83]
        assert response["originalDraft"]["foods"][0]["amount"] == 165
        assert "未添加" in response["reply"]
    assert not c.get(LEDGER).json()["entries"]


def test_guarded_nutrition_change_reaches_draft_reconciliation(writable):
    from test_agent import FOOD, answer
    from test_policies import display, send
    from test_routing import POLICY
    from test_runtime_web import draft, propose

    c, _, _, queue, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    first = propose(c, draft(*rows()["foods"]))
    queue.append(
        [
            answer([{**FOOD, "name": "蒸蛋", "amount": 83, "kcal": 123}]),
            {"stage": "audit", "message": {"content": '{"ok":true}'}},
        ]
    )
    text = "蒸蛋的热量是123千卡，其余不变"
    result = display(send(c, text, first, ask=text, routingClient="1"))
    assert result["foods"][1]["nutrition"] == {
        **rows()["foods"][1]["nutrition"],
        "kcal": 123,
    }
    assert result["foods"][0] == display(first)["foods"][0]


@pytest.mark.parametrize("unit,stated", [("mL", "约一百二十毫升"), ("g", "净重120克")])
def test_following_measure_stays_with_the_food(unit, stated):
    before = rows()
    extra = item("南瓜糊", amount=120, unit=unit)
    text = "再来一份南瓜糊，" + stated
    assert preserve_edits(before, [extra], text)[-1] == extra
    with pytest.raises(ValueError):
        preserve_edits(before, [dict(extra, amount=250)], text)


def test_conflict_between_protection_and_new_value_is_not_silently_resolved():
    with pytest.raises(ValueError):
        preserve_edits(
            rows(), [item("小米粥", amount=92)], "小米粥照旧，小米粥改为92克"
        )


@pytest.mark.parametrize(
    "old, expected",
    [
        ({"source": "manual", "note": "减盐"}, "减盐"),
        ({"source": "estimate", "note": "旧估算依据"}, "新做法估算"),
        ({"source": "estimate", "note": "手写", "noteEdited": True}, "手写"),
        ({"source": "estimate", "note": "", "noteEdited": True}, ""),
    ],
)
def test_same_dish_can_change_recipe_without_losing_user_text(old, expected):
    previous = {"foods": [item("南瓜", **old)]}
    changed = item("南瓜", source="estimate", note="新做法估算", differentRecipe=True)
    text = "南瓜是另一种做法"
    result = preserve_edits(previous, [changed], text, [(1, text)])
    assert result[0]["note"] == expected
    assert result[0]["source"] == "estimate"
    assert bool(result[0].get("noteEdited")) == (expected != "新做法估算")
    assert previous["foods"][0]["note"] == old["note"]


@pytest.mark.parametrize("source", [None, "不相关的旧回复", "再加核桃20克"])
@pytest.mark.parametrize("reverse", [False, True])
def test_stale_full_reply_does_not_block_an_independently_grounded_addition(
    source, reverse
):
    start = rows()
    stale = item("小米粥", amount=830, unit="mL", note="旧图复核")
    extra = item("核桃", amount=20)
    offered = [(stale, (1, source)), (extra, (0, "核桃20克"))]
    if reverse:
        offered.reverse()
    foods, links = zip(*offered, strict=True)
    result = preserve_edits(start, foods, "再加核桃20克", links)
    assert result == [*rows()["foods"], extra]
    assert start == rows()
    with pytest.raises(ValueError):
        preserve_edits(start, foods, "小米粥改到98克，再加核桃20克", links)
    with pytest.raises(ValueError):
        preserve_edits(start, foods, "第一项改到98克，再加核桃20克", links)
    with pytest.raises(ValueError):
        preserve_edits(start, foods, "再加核桃12克", links)


@pytest.mark.parametrize("structured", [False, True])
@pytest.mark.parametrize(
    "text",
    [
        "小米粥不变，再加板栗40克",
        "小米粥先别动再加板栗40克",
        "再加板栗40克，小米粥原样保留",
        "第一项不要动，我还吃了板栗40克",
        "无需调整小米粥，帮我加板栗40克",
    ],
)
def test_protected_echo_is_inert_even_when_named(structured, text):
    before = rows()
    before["foods"][0].update(noteEdited=True, source="manual")
    original = deepcopy(before)
    stale = item("小米粥", amount=99, unit="mL", note="过期")
    fresh = item("板栗", amount=40)
    links = [(1, None), (0, "板栗40克")] if structured else None
    result, missing = reconcile(before, [stale, fresh], text, links)
    assert not missing and result == [*original["foods"], fresh]
    assert before == original
    with pytest.raises(ValueError):
        reconcile(before, [stale, fresh], text + "，小米粥改为105克", links)


@pytest.mark.parametrize("structured", [False, True])
@pytest.mark.parametrize(
    "prefix",
    [
        "不要再加",
        "别再加",
        "先不加",
        "不再加",
        "别再帮我添",
        "我没喝",
        "我没有吃",
        "如果再加",
        "假设还喝了",
        "要是再来",
        "我刚记了100克不要再加",
    ],
)
def test_connective_does_not_detach_a_denial_from_its_object(structured, prefix):
    before = rows()
    text = prefix + "酸奶85毫升"
    links = [(0, "酸奶85毫升")] if structured else None
    with pytest.raises(ValueError):
        reconcile(before, [item("酸奶", amount=85, unit="mL")], text, links)
    assert reconcile(before, [], text) == (rows()["foods"], False)
    assert before == rows()


@pytest.mark.parametrize("structured", [False, True])
def test_numeric_delta_stays_with_its_subject_and_is_not_a_new_food(structured):
    before = rows()
    extra = item("豆乳", amount=118, unit="mL")
    links = [(2, "蒸蛋再加二十克"), (0, "豆乳118毫升")] if structured else None
    result, missing = reconcile(
        before,
        [item("蒸蛋", amount=103), extra],
        "蒸蛋再加二十克再添豆乳118毫升",
        links,
    )
    assert not missing and [r["amount"] for r in result] == [165, 103, 118]
    assert before == rows()
