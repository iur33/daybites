"""A model proposal is not proof that the user ate the named dish."""

import pytest
from test_agent import FOOD, answer
from test_policies import display, send
from test_routing import POLICY
from test_runtime_web import draft, path, propose
from test_web import LEDGER, item

from daybites.domain.intake import excluded_foods


@pytest.mark.parametrize(
    "text, expected",
    [
        ("我没喝红茶，茶照旧", {"红茶"}),
        ("红茶和豆乳都没喝", {"红茶", "豆乳"}),
        ("别再加豆乳和南瓜", {"豆乳", "南瓜"}),
        ("我没喝一杯红茶", {"红茶"}),
        ("豆乳二百毫升我没喝", {"豆乳"}),
        ("不要再帮我加一份南瓜", {"南瓜"}),
        ("我吃了南瓜，白米饭没吃", {"米饭"}),
        ("我喝了不加糖的豆乳", set()),
        ("红茶没喝完，剩了30毫升", set()),
        ("我没吃南瓜的皮", set()),
        ("南瓜皮没吃", set()),
        ("我没吃早饭中午喝了红茶", set()),
        ("豆乳不加糖", set()),
    ],
)
def test_exclusions_bind_to_foods_and_distinguish_ingredients(text, expected):
    names = ["茶", "红茶", "豆乳", "南瓜", "米饭"]
    for order in (names, list(reversed(names))):
        assert excluded_foods(text, order) == expected


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize(
    "text,include",
    [
        ("我没有喝豆乳160毫升", False),
        ("豆乳160毫升没喝", False),
        ("不要再加豆乳160毫升", False),
        ("不再加豆乳160毫升", False),
        ("我喝了不加糖的豆乳160毫升", True),
        ("南瓜不需要改，请加豆乳160毫升", True),
        ("我没吃南瓜，另外添豆乳160毫升", True),
    ],
)
def test_first_and_later_turns_share_the_same_exclusions(
    writable, existing, text, include
):
    c, _, _, queue, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    parent = None
    offer = []
    extra = dict(FOOD, name="豆乳", amount=160, unit="mL", category="drink", sodiumMg=8)
    if existing:
        parent = propose(c, draft(item("南瓜", amount=137, note="自己称的")))
        offer.append(dict(FOOD, name="南瓜", amount=121, draftRow=1, sodiumMg=2))
        extra.update(draftRow=0, changeQuote="豆乳160毫升")
    offer.append(extra)
    queue.append(
        [answer(offer), {"stage": "audit", "message": {"content": '{"ok":true}'}}]
    )
    task = send(c, text, parent, ask=text, routingClient="1")
    for result in (task, c.get(path(task)).raise_for_status().json()):
        response = display(result)
        rows = response.get("foods", [])
        expected = [("南瓜", 137, "g")] if existing else []
        if include:
            expected.append(("豆乳", 160, "mL"))
        assert [(r["name"], r["amount"], r["unit"]) for r in rows] == expected
        if existing:
            assert rows[0]["note"] == "自己称的"
            if "没吃南瓜" in text:
                assert "未删除" in response["reply"]
        elif not include:
            assert not result["result"].get("proposal")
    assert not c.get(LEDGER).json()["entries"]
