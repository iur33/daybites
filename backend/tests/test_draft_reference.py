"""Use the food family only for unique, fully specified draft operations."""

import pytest
from test_policies import display, send
from test_routing import POLICY
from test_runtime_web import draft, propose
from test_web import LEDGER, item

from daybites.agent.dialogue import resize_draft
from daybites.domain.draft_reference import group_reference


@pytest.mark.parametrize(
    "first,second,selector",
    [
        ("燕麦", "原味酸奶", "谷物那项"),
        ("纯牛奶", "核桃仁", "这一份乳制品"),
        ("熟米饭", "清蒸鸡蛋", "那碗谷类"),
        ("黄瓜", "豆腐", "蔬菜这份"),
        ("蓝莓", "低脂牛奶", "那份水果"),
        ("豆干", "小米", "豆制品那行"),
        ("红薯", "鸡胸肉", "薯类那项"),
        ("鸡胸肉", "平菇", "肉类这份"),
        ("杏鲍菇", "燕麦片", "这盘菌菇"),
        ("三文鱼", "玉米", "这份鱼"),
    ],
)
@pytest.mark.parametrize("reverse", [True, False])
def test_unambiguous_reference_stays_with_food(
    writable, first, second, selector, reverse
):
    c, _, _, _, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    original = [item(first, note="人工称量"), item(second, amount=150)]
    if reverse:
        original.reverse()
    task = propose(c, draft(*original))
    text = f"把{selector}改到83克"
    result = display(send(c, text, task, ask=text))
    index = int(reverse)
    assert result["foods"][index]["amount"] == 83
    assert result["foods"][index]["note"] == "人工称量"
    assert result["foods"][1 - index] == display(task)["foods"][1 - index]
    assert result["originalDraft"]["foods"] == display(task)["foods"]
    assert not calls and not c.get(LEDGER).json()["entries"]


@pytest.mark.parametrize(
    "names,request_text",
    [
        (["藜麦", "燕麦"], "谷物那项改到60克"),
        (["酸奶", "草莓酸奶"], "奶制品那份改到60克"),
        (["牛奶", "牛奶"], "这份乳制品改到60克"),
        (["燕麦", "苹果"], "不改谷物那项的60克"),
        (["燕麦", "牛奶"], "把谷物那项改到60毫升"),
        (["苹果", "牛奶"], "把水果那份改到60克和80克"),
        (["鸡蛋", "酸奶"], "鸡蛋和奶类那份都改到60克"),
        (["鸡蛋", "酸奶"], "那份坚果改到60克"),
    ],
)
def test_no_guess_for_unknown_compound_or_ambiguous_rows(names, request_text):
    original = {"foods": [item(name) for name in names]}
    assert resize_draft(original, request_text) is None


def test_category_is_from_the_existing_row_and_not_a_unit_guess():
    foods = [item("汤", unit="mL"), item("冰茶", category="drink", unit="mL")]
    assert group_reference("饮品那杯调到100毫升", foods) == (2, "饮品那杯")
    assert group_reference("饮料那份和零食这份", foods) is None
