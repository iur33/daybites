"""Scope and arithmetic invariants. The input ledger is always read-only."""

from copy import deepcopy

import pytest

from daybites.context import MEALS
from daybites.domain.nutrition import breakdown

DAY = "2026-12-30"


def entry(name, amount, meal="lunch", day=DAY):
    return {
        "name": name,
        "day": day,
        "status": "recorded",
        "meal": meal,
        "source": "manual",
        "nutrition": {"protein": amount, "fat": 0, "fiberG": None},
    }


ROWS = [
    entry("玉米", 2),
    entry("甜玉米", 7),
    entry("腰果", 4),
    entry("玉米", 11, "dinner"),
    entry("玉米", 10, day="2026-12-29"),
    dict(entry("腰果", 11), status="deleted"),
]


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "query,expected",
    [
        ("午餐的蛋白质有多少", 13),
        ("午餐甜玉米提供了多少蛋白质", 7),
        ("午餐甜玉米和腰果一共提供多少蛋白质", 11),
        ("午餐除了玉米，其他食物提供了多少蛋白质？", 11),
        ("扣除玉米后午餐还摄入多少蛋白质？", 11),
        ("中午除去玉米后还摄入多少蛋白质", 11),
        ("不算玉米，午餐还有多少蛋白质？", 11),
        ("午餐除了甜玉米和腰果，其余食物提供了多少蛋白质？", 2),
        ("扣除甜玉米和腰果后中午蛋白质还剩多少", 2),
        ("晚饭那份玉米提供多少蛋白质？", 11),
        ("中午玉米、甜玉米一共多少蛋白质？", 9),
        ("午饭玉米和腰果以外的蛋白质合计多少", 7),
    ],
)
def test_set_selection(query, expected, reverse):
    rows = deepcopy(ROWS)
    if reverse:
        rows.reverse()
    result = breakdown(query, DAY, rows, MEALS)
    assert result["metrics"]["totals"]["protein"] == expected
    assert rows == (list(reversed(ROWS)) if reverse else ROWS)


@pytest.mark.parametrize(
    "query",
    [
        "午餐豆腐有多少蛋白质？",
        "午餐的芝士玉米蛋白质有多少？",
        "午饭甜玉米和芋头合计多少蛋白质？",
        "扣除花生后午饭有多少蛋白质？",
        "晚饭的腰果一共多少蛋白质？",
    ],
)
def test_unmatched_names_never_expand_scope(query):
    answer = breakdown(query, DAY, ROWS, MEALS)
    assert "metrics" not in answer and "合计" not in answer["reply"]
    assert any(word in answer["reply"] for word in ("没有", "未找到", "未匹配"))


def test_comparisons_require_both_scopes():
    answer = breakdown("午饭比晚饭多了多少蛋白质", DAY, ROWS, MEALS)
    assert "相差 2 g" in answer["reply"]


def test_derived_values_have_independent_scopes_and_complete_inputs():
    rows = [entry("虾", 2), entry("蟹", 7)]
    for query in ("蟹占午餐蛋白质的比例是多少？", "午餐蟹的蛋白质占比多少？"):
        reply = breakdown(query, DAY, rows, MEALS)["reply"]
        assert "77.8%" in reply and "100.0%" not in reply
    for query in ("午餐虾和蟹的蛋白质相差多少？", "虾的蛋白质和蟹相差多少？"):
        assert "相差 5 g" in breakdown(query, DAY, rows, MEALS)["reply"]
    assert "%" not in breakdown("蟹占午餐脂肪的比例是多少", DAY, rows, MEALS)["reply"]
    assert (
        "%"
        not in breakdown(
            "蟹占午餐蛋白质的比例是多少", DAY, rows + [entry("菜", None)], MEALS
        )["reply"]
    )
    reply = breakdown(
        "午餐虾和菜蛋白质相差多少", DAY, rows + [entry("菜", None)], MEALS
    )["reply"]
    assert "未知" in reply and "相差 2 g" not in reply


@pytest.mark.parametrize(
    "query",
    [
        "午餐甜玉米调到80克，再算算这餐蛋白质一共多少",
        "假如今天没吃甜玉米，午饭蛋白质多少？",
        "我打算明天减脂，推荐吃多少蛋白质？",
        "别算腰果了，把午餐的玉米移到加餐，再看今天蛋白质多少",
        "甜玉米100克的蛋白质是多少？",
        "晚餐再吃一份腰果会摄入多少蛋白质？",
    ],
)
def test_only_complete_ledger_questions_are_shortcuts(query):
    assert breakdown(query, DAY, ROWS, MEALS) is None


@pytest.mark.parametrize(
    "text,expected,denominator",
    [
        ("午餐甜玉米的蛋白质占全天多少？", "29.2%", "24 g"),
        ("午餐的蛋白质占今天总量多少？", "54.2%", "24 g"),
        ("甜玉米占中午蛋白质多少？", "53.8%", "13 g"),
        ("午饭玉米占午餐玉米和甜玉米的蛋白质比例是多少？", "22.2%", "9 g"),
        ("午饭的玉米蛋白质占全天玉米的比例是多少？", "15.4%", "13 g"),
    ],
)
def test_ratios_resolve_the_scope_on_each_side_of_the_operator(
    text, expected, denominator
):
    reply = breakdown(text, DAY, ROWS, MEALS)["reply"]
    assert expected in reply and denominator in reply


@pytest.mark.parametrize(
    "text,amount",
    [
        ("中午和晚餐的蛋白质相差多少？", 2),
        ("中午和晚上相比，蛋白质相差多少", 2),
        ("午饭和晚饭的玉米蛋白质相差多少？", 9),
        ("午餐玉米与甜玉米的蛋白质含量相差多少？", 5),
    ],
)
def test_compare_two_complete_sets_instead_of_combining_meals(text, amount):
    reply = breakdown(text, DAY, ROWS, MEALS)["reply"]
    assert f"相差 {amount} g" in reply


@pytest.mark.parametrize(
    "text",
    [
        "午饭腰果占晚餐玉米的蛋白质比例是多少？",
        "晚饭和早餐的蛋白质差多少？",
        "午餐玉米占午餐花生蛋白质多少？",
    ],
)
def test_disjoint_or_missing_comparison_does_not_give_a_number(text):
    response = breakdown(text, DAY, ROWS, MEALS)
    assert not response or ("metrics" not in response and "%" not in response["reply"])


def test_preview_relative_date_is_always_relative_to_chat_not_changed_record():
    from daybites.domain.nutrition import preview_summary

    edits = [{"after": ROWS[0], "before": None}]
    assert "10 g" in preview_summary("昨天蛋白质多少", ROWS, edits, DAY, MEALS)
    assert "24 g" in preview_summary("今天蛋白质一共多少", ROWS, edits, DAY, MEALS)
    assert preview_summary("昨天和今天蛋白质相差多少", ROWS, edits, DAY, MEALS) is None
