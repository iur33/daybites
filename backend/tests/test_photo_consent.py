"""A selected reference, final authorization, and an active group are independent."""

import pytest
from test_agent import answer
from test_policies import display, send, trace_review
from test_routing import POLICY


@pytest.mark.parametrize(
    "text,ask,grant,expected",
    [
        ("请核实数量", "请核实数量", True, True),
        ("请核实数量", "请核实数量", False, False),
        ("请核实数量", "请核实数量", "other", False),
        ("仅凭之前的文字描述回答，不允许重新读取图片", "", True, False),
        ("原图请保持关闭，仅依据先前的描述作答", "", True, False),
        ("我撤回刚才的图片授权，仅用文字回答", "", True, False),
        ("这张照片不授权给模型，回答用之前的描述", "", True, False),
        ("别再看了", "可以再看原图", True, False),
        ("可以再看原图", "把上一次授权撤销", True, False),
        ("复核一下", "只参考上面描述的内容", True, False),
        ("再看看图片，数一数有几块？", "", True, True),
        ("我不让模型再读取这组照片", "", True, False),
        ("撤掉此前授予的复查权限", "", True, False),
        ("先这样吧，还是不用了", "", True, False),
        ("就按之前的解析就行", "", True, False),
        ("我不同意", "", True, False),
        ("我还没同意把原照片交给模型", "", True, False),
        ("我没有给你授权", "", True, False),
        ("照片里有没有去皮？", "", True, True),
        ("请别翻之前那张照片", "", True, False),
        ("我收回同意，别继续了", "", True, False),
        ("不必了，原先的数字就行", "", True, False),
        ("能不能看清图里有几片", "", True, True),
        ("请识别照片中未剥壳的食物", "", True, True),
        ("别把" + "之前那次的" * 10 + "原图传给模型", "", True, False),
        ("看不清照片里是不是有酱，能再确认一次吗", "", True, True),
        ("请分别检查两张照片有什么不同", "", True, True),
        ("我不确定相片里有没有鸡蛋", "", True, True),
    ],
)
def test_single_turn_grant_and_inconsistent_instructions(
    writable, text, ask, grant, expected
):
    c, _, _, queue, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    queue.append([answer([], "keep", photoText="一个盘子")])
    photo = display(send(c, "待核对", images=1, consult="1"))["photoTurn"]
    calls.clear()
    queue.append(
        ([trace_review()] if expected else []) + [answer([], "keep", reply="核对结束")]
    )
    requested = {
        "retryPhotoTurn": photo,
        "routingClient": "1",
        "consult": "1",
        "ask": ask,
    }
    if grant:
        requested["photoReviewConfirmed"] = photo if grant is True else grant
    result = display(send(c, text, **requested))
    assert bool(result.get("photoText")) == expected
    assert [stage for stage, messages, *_ in calls if "image_url" in str(messages)] == (
        ["photoReview"] if expected else []
    )
    calls.clear()
    queue.append([answer([], "keep", reviewPhotoGroup=1)])
    send(c, "再核对一次", routingClient="1", consult="1")
    assert "image_url" not in str(calls)


@pytest.mark.parametrize(
    "promise",
    [
        "我来复查原图。",
        "我会回头确认图中的数量。",
        "重新查看了图片，发现有三个。",
        "我已核对上一张照片。",
    ],
)
def test_text_only_result_never_promises_a_background_review(writable, promise):
    c, _, _, queue, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    queue.append([answer([], "keep", photoText="一盘菜")])
    send(c, "只先看一眼", images=1, consult="1")
    calls.clear()
    queue.append([answer([], "keep", reply=promise)])
    receipt = display(send(c, "数一数图片里的数量", routingClient="1", consult="1"))
    assert "image_url" not in str(calls)
    assert "未复查" in receipt["reply"] and promise not in receipt["reply"]
    assert "引用原图追问" in receipt["reply"]


def test_denials_are_independent_of_order_and_of_which_input_supplied_them():
    from itertools import product

    from daybites.infrastructure.photo_lookup import review_selection

    form = {
        "routingClient": "1",
        "retryPhotoTurn": "group-a",
        "photoReviewConfirmed": "group-a",
        "text": "请核对照片",
        "ask": "核对一下",
    }
    for prefix, action, field in product(
        ("没", "没有", "未", "未曾", "不曾", "从没", "从未"),
        ("同意", "正式授权", "批准", "允许", "答应", "给你许可"),
        ("text", "ask"),
    ):
        for text in (
            f"我{prefix}{action}发送照片",
            f"那组图我{prefix}{action}",
            f"我{prefix}{action}",
        ):
            assert review_selection({**form, field: text}) is None
    assert review_selection(form) == "group-a"
