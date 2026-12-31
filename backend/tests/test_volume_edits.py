"""Mass and volume are independent from choice through confirmation."""

from datetime import date

import pytest
from test_agent import answer, call
from test_policies import amount, display, send
from test_routing import POLICY
from test_runtime_web import assert_confirmed, path, show
from test_web import DAY, LEDGER, item, save
from turn_examples import grams

from daybites.agent.clarification import question_from
from daybites.agent.continuity import proposed_amount
from daybites.agent.utterance import compute, quantity
from daybites.application.recognition import adapt
from daybites.domain.journal import context_state
from daybites.tools import Batch, Scale, Session


def volume(n, row=1):
    return answer([], "revise", rows=[row], revision={"op": "milliliters", "amount": n})


@pytest.fixture
def drink(writable):
    c, _, _, queue, flags, calls = writable
    flags["v2_policy_version"] = POLICY
    ref = item("谷物饮", unit="mL", amount=200, category="drink", note="原始备注")
    c.post(LEDGER, json=save(ref)).raise_for_status()
    return c, queue, calls


@pytest.mark.parametrize(
    "text,expected",
    [
        ("谷物饮减到120毫升", 120),
        ("谷物饮少喝了二十毫升", 180),
        ("谷物饮多喝了30ML", 230),
        ("谷物饮只喝了一半", 100),
        ("谷物饮实际喝了160.5ml", 160.5),
        ("谷物饮喝了160克", None),
        ("谷物饮减20克", None),
        ("谷物饮120毫升或150毫升", None),
        ("谷物饮一半再加十毫升", None),
    ],
)
def test_measured_operation_never_changes_dimension(text, expected):
    assert compute(quantity(text), {"unit": "mL", "amount": 200}) == expected


def test_previous_questions_default_to_mass_only():
    old = {"amountChoice": {"refs": [{}], "grams": 25}, "proposedGrams": 80}
    q = question_from(old)["quantity"]
    assert compute(q, {"unit": "mL", "amount": 200}) is None
    assert compute(q, {"unit": "g", "amount": 200}) == 25
    assert proposed_amount(old) == 80


@pytest.mark.parametrize(
    "fields,valid",
    [
        ({"milliliters": 100}, True),
        ({"grams": 100}, False),
        ({"milliliters": 100, "grams": 100}, False),
        ({}, False),
    ],
)
def test_nutrition_tool_requires_exactly_one_matching_unit(drink, fields, valid):
    c, _, _ = drink
    s = Session(context_state(c.get(LEDGER).json()), date.fromisoformat(DAY))
    arg = Scale(day=DAY, row=1, **fields)
    if valid:
        assert s.query("calculate_nutrition", arg)["kcal"] == 55
    else:
        with pytest.raises(ValueError):
            s.query("calculate_nutrition", arg)


def test_volume_trial_is_read_only_and_does_not_call_the_model(drink):
    c, _, calls = drink
    before = c.get(LEDGER).json()["entries"]
    task = send(c, "如果午餐的谷物饮只喝了100毫升，热量差多少？")
    assert not task["result"].get("proposal")
    assert "100 毫升" in display(task)["reply"] and "55 kcal" in display(task)["reply"]
    assert not calls
    assert c.get(LEDGER).json()["entries"] == before


def test_volume_choice_and_correction_survive_reload(drink):
    c, _, calls = drink
    c.post(LEDGER, json=save(item("谷物饮", unit="mL", amount=160))).raise_for_status()
    before = c.get(LEDGER).json()["entries"]
    waiting = send(c, "午餐的谷物饮改成120毫升")
    assert waiting["status"] == "waiting_input"
    picked = send(c, "160ml那份", waiting)
    assert amount(picked) == 120
    assert c.get(path(picked)).json()["result"]["display"] == display(picked)
    changed = send(c, "实际喝了九十毫升", picked)
    assert amount(changed) == 90
    assert not calls
    assert c.get(LEDGER).json()["entries"] == before
    body = show(c, changed)
    assert_confirmed(c, changed, body)
    assert_confirmed(c, changed, body)
    rows = c.get(LEDGER).json()["entries"]
    assert [(r["unit"], r["amount"]) for r in rows] == [("mL", 200), ("mL", 90)]
    assert rows[1]["nutrition"]["kcal"] == 61.88


@pytest.mark.parametrize("tool", [True, False])
@pytest.mark.parametrize("wrong", [False, True])
def test_mixed_units_use_the_same_checks_after_single_or_tool_output(
    drink, tool, wrong
):
    c, queue, _ = drink
    c.post(LEDGER, json=save(item("咸面包"))).raise_for_status()
    original = c.get(LEDGER).json()["entries"]
    if tool:
        patch = {"grams" if wrong else "milliliters": 80}
        changes = [{"day": DAY, "row": 1, **patch}, {"day": DAY, "row": 2, "grams": 60}]
        queue.append(
            [
                call("get_records", {"day": DAY}),
                call("propose_changes", {"changes": changes}),
                answer([], "keep"),
            ]
        )
    else:
        queue.append([grams(80) if wrong else volume(80)])
    task = send(c, "把谷物饮改成80毫升，咸面包改为60克")
    assert c.get(LEDGER).json()["entries"] == original
    if wrong:
        assert not task["result"].get("proposal")
        return
    assert [
        (r["after"]["amount"], r["after"]["unit"]) for r in display(task)["rows"]
    ] == [(80, "mL"), (60, "g")]
    assert_confirmed(c, task)
    rows = c.get(LEDGER).json()["entries"]
    assert rows[0]["note"] == "原始备注"
    assert [(row["unit"], row["amount"], row["nutrition"]["kcal"]) for row in rows] == [
        ("mL", 80, 44),
        ("g", 60, 66),
    ]


@pytest.mark.parametrize("volume,solid", [(True, False), (True, True), (False, True)])
def test_batches_with_new_units_are_distinct_on_the_wire(drink, volume, solid):
    c, _, _ = drink
    c.post(LEDGER, json=save(item("面包", amount=110))).raise_for_status()
    before = c.get(LEDGER).json()
    rows = []
    if volume:
        rows.append({"day": DAY, "row": 1, "milliliters": 124})
    if solid:
        rows.append({"day": DAY, "row": 2, "grams": 73})
    session = Session(context_state(before), date.fromisoformat(DAY), True)
    preview = session.plan(Batch.model_validate({"changes": rows}), direct=True)
    command = adapt({"preview": preview, "foods": []}, before, DAY)["change"]
    op = command["revision"]["op"]
    assert op == ("batchWithVolume" if volume else "batch")
    # Older releases silently ignore unknown fields in a plain batch.
    # Reject an inconsistent tag before changing either of the two rows.
    wrong = "batch" if volume else "batchWithVolume"
    bad = {**command, "revision": {**command["revision"], "op": wrong}}
    assert c.post(LEDGER, json=bad).status_code == 400
    assert c.get(LEDGER).json()["entries"] == before["entries"]
    c.post(LEDGER, json=command).raise_for_status()
    result = c.get(LEDGER).json()["entries"]
    assert [row["amount"] for row in result] == [
        124 if volume else 200,
        73 if solid else 110,
    ]
