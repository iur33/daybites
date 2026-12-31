"""One reset point per task. No erasure of edits or accidental ledger mutations."""

from copy import deepcopy

from test_agent import FOOD, answer
from test_policies import display, send
from test_routing import POLICY
from test_runtime_web import PROPOSE, confirm, draft, path, propose, show
from test_web import LEDGER, item

from daybites.domain.catalog import Portion
from daybites.domain.draft import preserve_edits, with_amount
from daybites.infrastructure.catalog import catalog


def test_origin_survives_manual_chat_and_reset(writable):
    c, b, _, _, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    start = propose(c, draft(item("油麦菜"), meal="breakfast"))
    first = show(c, start)
    chicken = Portion(code="us:172380", gross=180, discard=30).food(
        catalog().items, name="鸡腿"
    )
    current = propose(c, draft(chicken, item("豆腐"), meal="dinner", parent=start))
    restored = display(c.get(path(current)).raise_for_status().json())
    reset = restored["originalDraft"]
    assert set(reset) == {"foods", "day", "meal", "choices"}
    assert "sample" not in str(reset)
    assert reset["foods"] == display(start)["foods"]
    assert reset["meal"] == "breakfast" and restored["meal"] == "dinner"
    assert (
        c.post(PROPOSE, json=draft(item("过期草稿"), parent=start)).status_code == 409
    )
    assert confirm(c, start, first).status_code == 409
    assert b.get(path(current)).status_code in (403, 404)
    resized = send(c, "草稿鸡腿调到80克", current)
    assert display(resized)["originalDraft"] == reset
    foods = display(resized)["foods"]
    assert foods[0]["nutrition"]["kcal"] == 139.2
    assert foods[0]["catalog"] == chicken["catalog"]
    assert foods[1]["name"] == "豆腐"
    assert not c.get(LEDGER).json()["entries"] and not calls
    recovery = propose(c, draft(*reset["foods"], meal=reset["meal"], parent=resized))
    current = display(recovery)
    assert current["foods"] == display(start)["foods"]
    assert "originalDraft" not in current
    assert display(propose(c, draft(item("新餐")))).get("originalDraft") is None


def test_bound_snapshot_wins_over_stale_model_estimates(writable):
    c, _, _, queue, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    first = propose(c, draft(item(), item("盐水鸭", amount=115), meal="dinner"))
    rice = item(
        amount=130,
        note="用户已核对",
        nutrition={"kcal": 140, "carbs": 25, "protein": 3, "fat": 1},
    )
    current = propose(
        c, draft(rice, item("盐水鸭", amount=115), parent=first, meal="dinner")
    )
    queue.append(
        [
            answer(
                [FOOD, {**FOOD, "name": "烧鸭腿", "amount": 115}],
                intent={"kind": "draft"},
            )
        ]
    )
    changed = display(send(c, "这不是盐水鸭，是烧鸭腿", current))
    assert changed["foods"][0] == rice
    assert changed["foods"][1]["name"] == "烧鸭腿"
    assert changed["originalDraft"]["foods"][0]["amount"] == 100


def test_hold_reset_when_asking_for_clarification(writable):
    c, _, _, queue, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    start = propose(c, draft(item()))
    current = propose(c, draft(item(amount=125), parent=start))
    queue.append(
        [
            answer(
                [],
                action="keep",
                reply="请核对",
                question={"title": "哪种做法？", "options": ["蒸", "煮"]},
            )
        ]
    )
    next_task = send(c, "想换个做法", current)
    saved = display(c.get(path(next_task)).raise_for_status().json())
    assert saved["heldDraft"]["foods"][0]["amount"] == 125
    assert saved["originalDraft"]["foods"][0]["amount"] == 100


def test_explicit_addition_keeps_other_foods_and_basis():
    old = item("鸡腿")
    old["basis"] = {"amount": 100, "unit": "g", "nutrition": old["nutrition"]}
    current = {"foods": [deepcopy(old)]}
    only_new = item("番茄")
    assert preserve_edits(current, [only_new], "还有番茄") == [old, only_new]
    edited = preserve_edits(current, [item("鸡腿", amount=150)], "实际吃了鸡腿150克")[0]
    assert edited["nutrition"]["kcal"] == 165
    assert with_amount(edited, 100)["nutrition"]["kcal"] == 110
    assert current == {"foods": [old]}


def test_partial_replacement_keeps_the_unmentioned_hand_edit():
    chicken = item("烤鸡腿", amount=123, note="已核对")
    prior = {"foods": [chicken, item("米饭")]}
    tomato = item("番茄")
    assert preserve_edits(prior, [tomato], "米饭换成番茄") == [chicken, tomato]
    # Missing rows alone cannot authorize destructive full replacement.
    assert preserve_edits(prior, [tomato], "全部换成番茄") == [*prior["foods"], tomato]
    assert preserve_edits(prior, [tomato], "只留番茄") == [*prior["foods"], tomato]
