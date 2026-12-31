"""Edible-part corrections are grounded in the active draft and the current text."""

from copy import deepcopy

import pytest
from test_agent import FOOD, answer
from test_policies import display, send
from test_routing import POLICY
from test_runtime_web import confirm, draft, path, propose, show
from test_web import LEDGER, item

from daybites.domain.draft import preserve_edits


@pytest.mark.parametrize("linked", [False, True])
@pytest.mark.parametrize("reversed_reply", [False, True])
@pytest.mark.parametrize(
    "source, instruction, result",
    [
        ("水煮蛋", "鸡蛋没吃蛋黄", "水煮蛋（仅蛋白）"),
        ("白煮鸡蛋", "鸡蛋没吃蛋黄", "蛋清"),
        ("煎蛋", "煎蛋只吃了蛋黄", "煎蛋（仅蛋黄）"),
        ("卤蛋", "卤蛋蛋白没吃", "鸡蛋黄"),
        ("烤鸡腿", "鸡腿的皮没吃", "去皮烤鸡腿"),
        ("苹果", "苹果去皮", "苹果（去皮）"),
        ("鸡肉卷", "鸡肉卷没吃饼皮", "鸡肉卷（去饼皮）"),
        ("烤鱼", "第二项没吃鱼皮", "烤鱼（去皮）"),
        ("蔬菜沙拉", "蔬菜沙拉去掉沙拉酱", "蔬菜沙拉（去沙拉酱）"),
    ],
)
def test_multiple_corrections(linked, reversed_reply, source, instruction, result):
    original = {
        "foods": [
            item("红茶", amount=210, unit="mL", note="自己称的"),
            item(
                source, amount=130, note="自己写的", noteEdited=True, mealHint="dinner"
            ),
            item("卤牛肉", amount=146),
        ]
    }
    before = deepcopy(original)
    swap = "这是煎豆腐不是卤牛肉"
    changes = [
        (item(result, amount=90, source="estimate"), (2, instruction)),
        (item("煎豆腐", amount=146), (3, swap)),
    ]
    if reversed_reply:
        changes.reverse()
    foods, links = zip(*changes, strict=True)
    patched = preserve_edits(
        original, foods, swap + "，" + instruction, links if linked else None
    )
    assert original == before
    assert patched[0] == before["foods"][0]
    assert patched[1]["name"] == result and patched[1]["amount"] == 90
    assert patched[1]["note"] == "自己写的" and patched[1]["mealHint"] == "dinner"
    assert patched[1]["differentRecipe"]
    assert patched[2]["name"] == "煎豆腐" and patched[2]["amount"] == 146


@pytest.mark.parametrize(
    "text, name, amount, unit, row, quote",
    [
        ("鸡蛋没吃蛋黄", "蛋黄", 35, "g", 1, None),
        ("鸡蛋没吃蛋黄", "鸡蛋白粉", 70, "g", 1, None),
        ("鸡蛋没吃蛋黄", "卤牛肉", 70, "g", 1, None),
        ("鸡蛋没吃蛋黄", "蛋清", 100, "g", 1, None),
        ("鸡蛋没吃蛋黄", "蛋清", 101, "g", 1, None),
        ("鸡蛋没吃蛋黄", "蛋清", 75, "mL", 1, None),
        ("鸡蛋没吃蛋黄", "蛋清", 70, "g", 2, None),
        ("鸡蛋没吃蛋黄", "蛋清", 70, "g", 1, "蛋黄"),
        ("鸡蛋没吃蛋黄", "蛋清", 70, "g", 1, "鸡蛋没吃蛋黄还吃了"),
        ("我没吃鸡蛋", "蛋清", 75, "g", 1, None),
        ("我没说鸡蛋没吃蛋黄", "蛋清", 75, "g", 1, None),
        ("如果鸡蛋没吃蛋黄", "蛋清", 75, "g", 1, None),
        ("鸡蛋没吃蛋黄吗？", "蛋清", 75, "g", 1, "鸡蛋没吃蛋黄"),
        ("鸡蛋没吃蛋黄，水煮蛋先别动", "蛋清", 75, "g", 1, "鸡蛋没吃蛋黄"),
        ("鸡蛋没吃蛋黄，鸡蛋只吃了蛋黄", "蛋清", 75, "g", 1, "鸡蛋没吃蛋黄"),
        ("鸡蛋没吃蛋黄，饮料是40毫升", "蛋清", 70, "g", 1, "饮料是40毫升"),
    ],
)
def test_invalid_part_keeps_every_row(text, name, amount, unit, row, quote):
    source = {"foods": [item("水煮蛋"), item("饮料", unit="mL")]}
    before = deepcopy(source)
    with pytest.raises(ValueError):
        preserve_edits(
            source,
            [item(name, amount=amount, unit=unit)],
            text,
            [(row, quote or text)],
        )
    assert source == before


def test_ambiguous_alias_needs_an_explicit_selector():
    source = {"foods": [item("煎蛋"), item("水煮蛋")]}
    proposal = [item("蛋清", amount=63)]
    with pytest.raises(ValueError):
        preserve_edits(source, proposal, "鸡蛋没吃蛋黄", [(2, "鸡蛋没吃蛋黄")])
    result = preserve_edits(source, proposal, "第二项没吃蛋黄", [(2, "第二项没吃蛋黄")])
    assert result[0] == source["foods"][0] and result[1]["name"] == "蛋清"


def test_ordinal_swap_keeps_verified_amount():
    source = {"foods": [item("豆干"), item("肉饼", amount=116)]}
    replacement = item("藕夹", amount=100)
    text = "第二项换成藕夹"
    result = preserve_edits(source, [replacement], text, [(2, text)])
    assert result[0] == source["foods"][0] and result[1]["amount"] == 116
    assert result[1]["nutrition"]["kcal"] == pytest.approx(127.6)
    with pytest.raises(ValueError):
        preserve_edits(source, [replacement], text, [(1, text)])


def test_multi_change_through_runtime_across_refresh(writable):
    c, _, _, queue, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    foods = [
        item("酸奶", amount=96, note="称过了"),
        item("玉米", amount=176),
        item("香煎三文鱼", amount=90),
        item("凉拌黄瓜", amount=110),
    ]
    first = propose(c, draft(*foods, meal="dinner"))
    old = show(c, first)
    text = "玉米换成土豆，三文鱼没吃鱼皮"
    queue.append(
        [
            answer(
                [
                    dict(FOOD, name="酸奶", amount=150, draftRow=1),
                    dict(
                        FOOD,
                        name="土豆",
                        amount=176,
                        draftRow=2,
                        changeQuote="玉米换成土豆",
                    ),
                    dict(
                        FOOD,
                        name="香煎三文鱼（去皮）",
                        amount=73,
                        draftRow=3,
                        changeQuote="三文鱼没吃鱼皮",
                        differentRecipe=True,
                    ),
                ],
                intent={"kind": "draft"},
            ),
            {"stage": "audit", "message": {"content": '{"ok":true}'}},
        ]
    )
    current = send(c, text, first, ask=text, routingClient="1")
    for task in (current, c.get(path(current)).raise_for_status().json()):
        result = display(task)
        assert result["meal"] == "dinner"
        assert result["foods"][0] == foods[0] and result["foods"][3] == foods[3]
        assert result["foods"][1]["name"] == "土豆"
        assert result["foods"][2]["amount"] == 73
        assert result["originalDraft"]["foods"] == foods
    assert confirm(c, first, old).status_code == 409
    assert c.get(LEDGER).json()["entries"] == []


@pytest.mark.parametrize(
    "text",
    [
        "别把牛肉换成豆腐",
        "不许把牛肉换成豆腐",
        "哪有说牛肉换成豆腐",
        "你是说牛肉换成豆腐吗",
        "牛肉换成豆腐还是青菜",
        "牛肉换成豆腐吗？",
        "我没说牛肉换成豆腐",
        "不是说要把牛肉换成豆腐",
        "牛肉换成豆腐，牛肉不动",
        "是豆腐不是牛肉干",
        "牛肉换成豆腐皮",
        "卤牛肉换成豆腐",
        "第一项和第二项换成豆腐",
    ],
)
def test_substitution_needs_a_complete_request(text):
    source = {"foods": [item("牛肉"), item("米饭")]}
    for linked in [True, False]:
        with pytest.raises(ValueError):
            preserve_edits(
                source, [item("豆腐")], text, [(1, text)] if linked else None
            )


@pytest.mark.parametrize(
    "text, name",
    [
        ("把鸡腿改到83克", "烤鸡腿"),
        ("鸡蛋只吃了83克", "水煮蛋"),
        ("第二项改为83克", "烤鱼"),
        ("鸡腿改成83克", "烤鸡腿（带皮）"),
        ("草稿里的青菜调整到83克", "清炒青菜"),
    ],
)
def test_named_row_resize_uses_the_same_subject_with_or_without_model(text, name):
    from daybites.agent.dialogue import resize_draft

    rows = [item("青豆", amount=68), item(name, amount=123, note="手写")]
    source = {"foods": rows}
    direct = resize_draft(source, text)
    assert direct and direct["foods"][1]["amount"] == 83
    proposed = preserve_edits(source, [item(name, amount=83)], text, [(2, text)])
    assert proposed == direct["foods"]
    assert rows[1]["amount"] == 123 and proposed[1]["note"] == "手写"


@pytest.mark.parametrize(
    "text",
    [
        "鸡腿改成80克",
        "鸡腿卷改到80克",
        "这两份鸡腿改到80克",
        "第三项改到80克",
        "鸡腿不改了",
        "第二项和第一项改到80克",
    ],
)
def test_ambiguous_resize_is_not_a_shortcut(text):
    from daybites.agent.dialogue import resize_draft

    draft = {"foods": [item("红烧鸡腿"), item("烤鸡腿")]}
    assert not resize_draft(draft, text)


@pytest.mark.parametrize(
    "text", ["鸡蛋只吃了蛋清65克", "水煮蛋只吃65克蛋清", "鸡蛋只吃了蛋清六十五克"]
)
def test_explicit_weight_for_one_retained_part(text):
    original = {"foods": [item("水煮蛋", amount=110), item("水果")]}
    kept = item("蛋清", amount=65)
    assert preserve_edits(original, [kept], text, [(1, text)])[0]["amount"] == 65
    with pytest.raises(ValueError):
        preserve_edits(original, [dict(kept, amount=70)], text, [(1, text)])


def test_guarded_alias_is_respected_during_a_correction():
    original = {"foods": [item("水煮蛋"), item("烤红薯")]}
    with pytest.raises(ValueError):
        preserve_edits(original, [item("蛋清", amount=65)], "鸡蛋没吃蛋黄，鸡蛋先不改")


def test_model_cannot_discard_draft_and_points_to_the_control(writable):
    c, _, _, queue, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    foods = [item("燕麦", note="实际称重"), item("酸奶", amount=120)]
    first = propose(c, draft(*foods))
    text = "这个草稿整个清空"
    queue.append([answer([], action="clear", intent={"kind": "draft"})])
    result = display(send(c, text, first, ask=text, routingClient="1"))
    assert result["foods"] == foods
    assert "放弃草稿" in result["reply"]
    assert c.get(LEDGER).json()["entries"] == []
