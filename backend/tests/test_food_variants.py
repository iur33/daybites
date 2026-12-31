"""Search/ranking must never imply permission to use a nutritional reference."""

import pytest

from daybites.domain.variants import described_poultry
from daybites.infrastructure.catalog import catalog
from daybites.infrastructure.catalog_names import VARIANTS


@pytest.mark.parametrize("part", sorted({k[0] for k in VARIANTS}))
@pytest.mark.parametrize(
    "description,expected",
    [
        ("烤{}没去皮", ["带皮"]),
        ("烤{}没有剥皮", ["带皮"]),
        ("未去皮的烤{}", ["带皮"]),
        ("烤{}不确定是不是带皮", ["带皮", "去皮"]),
        ("烤{}可能没去皮", ["带皮", "去皮"]),
        ("烤{}，配菜削去皮", ["带皮", "去皮"]),
        ("烤{}，土豆去皮", ["带皮", "去皮"]),
        ("烤{}没去皮，但只吃了肉", ["去皮", "带皮"]),
        ("菜单写去皮烤{}，实际连皮吃了", ["带皮", "去皮"]),
        ("烤{}，鸡皮没吃", ["去皮"]),
    ],
)
def test_ambiguous_or_qualified_reference_is_not_auto_applied(
    part, description, expected
):
    query = description.format(part)
    assert [r.code for r in catalog().search(query)] == [
        VARIANTS[part, "烤", skin] for skin in expected
    ]
    assert catalog().match(query) is None


@pytest.mark.parametrize("part", ["鸡腿", "鸡翅", "琵琶腿", "鸡胸肉"])
def test_negated_preparation_is_never_a_positive_filter(part):
    rows = catalog().search(part + "并不是油炸的")
    assert rows and all("fried" not in r.detail for r in rows)
    assert catalog().match(part + "没有炸") is None


def test_neighbor_note_does_not_supply_poultry_attributes():
    assert not catalog().match(described_poultry("烤鸡腿", "红薯已去皮"))
    assert not catalog().match(described_poultry("鸡翅", "烤南瓜去皮"))
