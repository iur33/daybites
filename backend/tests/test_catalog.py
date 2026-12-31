"""Offline corpus, provenance, portion math and authenticated tool boundaries."""

from datetime import date

import pytest
from daybites.agent.food_reference import apply_catalog, reference_query, serving
from daybites.domain.catalog import Portion
from daybites.domain.journal import empty
from daybites.infrastructure.catalog import catalog
from daybites.infrastructure.catalog_names import RECIPES, VARIANTS
from daybites.schema import Nutrition, Snapshot
from daybites.tools import Search, Session
from test_agent import DAY
from test_runtime_web import TURNS, confirm, draft, propose, query, show
from test_web import LEDGER, SESSION

API = "/api/food-catalog"


def test_data_ids_units_and_search():
    lib = catalog()
    assert sum(k.startswith("us:") for k in lib.items) == 7793
    assert sum(k.startswith("tw:") for k in lib.items) == 2213
    assert lib.search("苹果")[0].code == "tw:D32004"
    assert lib.search("apple")
    assert lib.search("雞蛋")
    assert not lib.search("%' or 1=1--")
    assert lib.match("香蕉").values["kcal"] == 89
    assert lib.match("蜂蜜").values["kcal"] == 304
    assert lib.match("食盐").values["sodiumMg"] > 38000
    assert lib.match("熟米饭").values["kcal"] == 150
    assert lib.match("熟米饭").values["sodiumMg"] is None
    assert all(sum(parts.values()) == 100 for _, parts in RECIPES.values())
    assert all(
        len(ref.values) == 6 and ref.values["kcal"] is not None
        for ref in lib.items.values()
    )


@pytest.mark.parametrize(
    "name,code,kcal",
    [
        ("带皮烤鸡腿", "us:173617", 184),
        ("烤鸡腿（不带皮）", "us:172380", 174),
        ("空气炸锅鸡小腿带皮", "us:173612", 191),
        ("去皮烤琵琶腿", "us:172376", 155),
        ("烤鸡大腿带皮", "us:173625", 232),
        ("去皮烤鸡大腿", "us:172388", 179),
        ("带皮生鸡腿", "us:172378", 214),
        ("炖鸡腿不吃皮", "us:172381", 185),
    ],
)
def test_cut_method_skin(name, code, kcal):
    found = catalog().match(name)
    assert (found.code, found.values["kcal"]) == (code, kcal)


@pytest.mark.parametrize(
    "name",
    ["烤鸡腿没去皮", "未去皮烤鸡腿", "不去皮烤鸡腿", "没有去皮的烤鸡腿"],
)
def test_negated_skin_removal_is_a_search_hint_only(name):
    lib = catalog()
    assert lib.match(name) is None
    assert lib.search(name, limit=1)[0].code == "us:173617"


@pytest.mark.parametrize("name", ["不带皮烤鸡腿", "烤鸡腿皮没吃"])
def test_skin_not_eaten_still_matches_skinless(name):
    lib = catalog()
    assert lib.match(name).code == "us:172380"
    assert [row.code for row in lib.search(name)] == ["us:172380"]


def test_unspecified_skin_keeps_both_choices():
    choices = {row.code for row in catalog().search("烤鸡腿")}
    assert choices == {"us:173617", "us:172380"}


def test_cross_check_chicken_sources():
    for (part, cook, skin), code in VARIANTS.items():
        row = catalog().items[code]
        cut = {
            "鸡翅": "wing",
            "鸡胸": "breast",
            "鸡腿": "leg",
            "鸡小腿": "drumstick",
            "鸡大腿": "thigh",
        }[part]
        assert cut in row.detail
        assert {"烤": "roasted", "炸": "fried", "炖": "stewed", "生": "raw"}[
            cook
        ] in row.detail
        assert ("meat and skin" in row.detail) == (skin == "带皮")
        assert row.state == ("raw" if cook == "生" else "cooked")
        assert row.additions == (cook != "炸")


@pytest.mark.parametrize(
    "text",
    [
        "烤鸡腿",
        "鸡腿",
        "蜜汁烤鸡腿带皮",
        "带骨带皮烤鸡腿",
        "去皮炸鸡腿",
        "鸡腿饭",
        "烤鸡腿堡",
        "带皮烤鸡腿不吃皮",
        "烤鸡腿没去皮但皮没吃",
        "烤鸡腿可能没去皮",
        "生烤鸡腿去皮",
        "鸡腿菇",
        "番茄炒蛋",
        "鸡蛋炒饭",
    ],
)
def test_never_silently_select(text):
    assert catalog().match(text) is None


def test_bone_and_seasoning_accounted_once():
    lib = catalog()
    f = Portion(code="us:173617", gross=180, discard=50, oil=5, honey=8).food(lib.items)
    assert f["amount"] == 143
    assert f["nutrition"]["kcal"] == 307.72
    assert f["catalog"]["discard"] == 50 and "蜂蜜" in f["note"]
    assert (
        Portion(code="db:rice", gross=200, oil=5).food(lib.items)["nutrition"][
            "sodiumMg"
        ]
        is None
    )
    assert lib.search("蛋炒饭")[0].code == "recipe:egg-rice"
    for code in ("recipe:egg-rice", "us:173616"):
        with pytest.raises(ValueError):
            Portion(code=code, gross=100, oil=1).food(lib.items)


@pytest.mark.parametrize(
    "text",
    [
        "我今天吃了150克鸡腿多少热量",
        "昨天吃了多少热量",
        "上次烤鸡腿的热量",
        "去皮烤鸡腿-20克热量",
        "100-150克带皮烤鸡腿热量",
        "烤鸡腿饭的热量",
        "删掉100克去皮烤鸡腿",
        "100000克熟米饭热量",
    ],
)
def test_query_cannot_replace_history_or_guess(text):
    assert reference_query(text, empty()) is None


def test_serving_questions_and_personal_precedence():
    s = empty()
    assert "261 千卡" in reference_query("150克去皮烤鸡腿多少热量？", s)
    ambiguous = reference_query("烤鸡腿热量", s)
    assert "184" in ambiguous and "174" in ambiguous
    assert "扣除骨头" in reference_query("带骨烤鸡腿150克多少热量？", s)
    s["dishes"] = [{"name": "去皮烤鸡腿", "fixed": Nutrition(kcal=222).model_dump()}]
    assert serving("去皮烤鸡腿", 150, s)["nutrition"]["kcal"] == 333
    session = Session(Snapshot(dishes=s["dishes"]), date.fromisoformat(DAY), False)
    result = session.query("search_food_library", Search(query="去皮烤鸡腿"))
    assert result[0]["source"] == "fixed" and result[1]["id"] == "us:172380"


def test_conservative_photo_use():
    raw = {
        "name": "去皮烤鸡腿",
        "unit": "g",
        "amount": 150,
        "source": "estimate",
        "note": "只算可食部分。",
        "nutrition": {"kcal": 210},
    }
    f = raw.copy()
    assert apply_catalog(f, Snapshot(), "", False)
    assert f["nutrition"]["kcal"] == 261 and "us:172380" == f["catalog"]["code"]
    assert "可食部分" in f["note"]
    for check in (
        {"source": "manual"},
        {"source": "label"},
        {"weight": "bone_in"},
        {"differentRecipe": True},
        {"note": "可能有刷油"},
    ):
        assert not apply_catalog({**raw, **check}, Snapshot(), "", False)
    assert not apply_catalog(raw, Snapshot(), "按170千卡算", False)
    assert not apply_catalog(raw, Snapshot(), "", True)
    assert not apply_catalog(
        raw, Snapshot(dishes=[{"name": raw["name"], "recipe": "另加油"}]), "", False
    )


def test_private_bounded_offline_api(writable):
    c, b, store, _, _, calls = writable
    data = {"query": "烤鸡腿"}
    r = c.post(API, json=data).raise_for_status()
    assert len(r.json()["items"]) == 2 and not r.json()["match"]
    assert "no-store" in r.headers["Cache-Control"]
    assert (
        c.post(API, json=data, headers={"Origin": "https://other.test"}).status_code
        == 403
    )
    for bad in (
        {"query": "a" * 101},
        {"query": "苹果", "owner": "test"},
        {"portion": {"code": "fake", "gross": 100}},
        {"portion": {"code": "db:rice", "gross": 2, "discard": 2}},
        {"portion": {"code": "us:173616", "gross": 50, "oil": 5}},
        {"portion": {"code": "db:rice", "gross": 100, "discard": -1}},
        {"portion": {"code": "db:rice", "gross": 100, "salt": 5000}},
    ):
        assert c.post(API, json=bad).status_code in (400, 422)
    b.delete(SESSION)
    assert b.post(API, json=data).status_code == 401
    assert c.get(SESSION).json()["account"]["quota"]["used"] == 0
    assert not calls
    with store.connection() as db:
        for t in ("usage", "agent_tasks", "mutations", "chat"):
            assert db.execute("select count(*) from " + t).fetchone()[0] == 0


def test_only_confirm_can_save_recipe(writable):
    c, b, _, _, _, calls = writable
    body = {"portion": {"code": "us:173617", "gross": 180, "discard": 50, "oil": 5}}
    f = c.post(API, json=body).raise_for_status().json()["food"]
    assert f["nutrition"]["kcal"] == 283.4
    task = propose(c, draft(f, choices=[{"name": f["name"], "fix": True}]))
    assert not c.get(LEDGER).json()["entries"]
    ack = show(c, task)
    for _ in range(2):
        assert confirm(c, task, ack).status_code == 200
    data = c.get(LEDGER).json()
    assert (
        len(data["entries"]) == 1 and data["entries"][0]["catalog"] == body["portion"]
    )
    assert "食用油" in data["dishes"][0]["recipe"]
    assert not b.get(LEDGER).json()["entries"] and not calls


def test_runtime_no_meter_for_catalog_question_and_explicit_food(writable):
    c, _, _, _, _, calls = writable
    result = (
        c.post(TURNS, data=query(text="去皮烤鸡腿150克多少热量？"))
        .raise_for_status()
        .json()
    )
    assert "261" in result["result"]["display"]["reply"]
    result = (
        c.post(TURNS, data=query(kind="meal", text="去皮烤鸡腿150克"))
        .raise_for_status()
        .json()
    )
    assert result["status"] == "awaiting_confirmation"
    assert result["result"]["display"]["foods"][0]["nutrition"]["kcal"] == 261
    assert c.get(SESSION).json()["account"]["quota"]["used"] == 0
    assert not c.get(LEDGER).json()["entries"] and not calls


@pytest.mark.parametrize(
    "name,code",
    [
        ("牛奶", "us:172217"),
        ("鸡蛋", "us:173424"),
        ("饺子", "tw:R2201501"),
        ("红烧鸡腿", "recipe:braised-chicken"),
        ("希腊酸奶", "us:171304"),
        ("麻婆豆腐", "recipe:tofu-beef"),
        ("蜜汁烤鸡腿", "recipe:honey-chicken"),
        ("面条", "us:168926"),
        ("牛排", "us:171209"),
        ("清炒时蔬", "recipe:greens"),
    ],
)
def test_rank_common_ingredients_without_selecting_them(name, code):
    lib = catalog()
    assert lib.match(name) is None
    assert lib.search(name)[0].code == code
    assert code in lib.items
    assert all(
        candidate in lib.items
        for entries in lib.topics.values()
        for candidate in entries
    )


def test_english_word_order_and_chinese_variants():
    c = catalog()
    assert {x.code for x in c.search("chicken leg roasted")} >= {
        "us:173617",
        "us:172380",
    }
    assert c.search("cooked salmon")
    assert c.search("优格") == c.search("酸奶")
    assert "家常示例" in reference_query("麻婆豆腐200g热量", empty())
    assert "低脂" in reference_query("牛奶热量", empty())


def test_no_paid_completion_for_a_list_or_ambiguous_bone_in(writable):
    c, _, _, _, _, calls = writable
    data = query(kind="meal", text="午餐150克带骨烤鸡腿、米饭200克")
    result = c.post(TURNS, data=data).raise_for_status().json()
    d = result["result"]["display"]
    assert d["foods"][0]["nutrition"]["kcal"] is None
    assert d["foods"][0]["weight"] == "bone_in"
    assert d["foods"][1]["nutrition"]["kcal"] == 300
    assert "核对做法" in d["reply"] and not calls


def test_partial_list_and_special_cases_are_left_to_agent():
    from daybites.agent.food_reference import catalog_meal
    from daybites.schema import Request

    for text in (
        "午餐米饭100克、再加一道菜",
        "如果吃了鸡蛋60g",
        "不要记烤鸡腿100克",
        "午餐米饭100克，晚餐馒头80克",
        "我吃了米饭150克和带皮烤鸡腿200克，按500千卡算",
        "午饭没吃米饭120g",
        "昨天早上带皮烤鸡腿150g",
    ):
        assert catalog_meal(Request(text=text, day=DAY, windowDay=DAY), empty()) is None


def test_specific_sample_query_does_not_adopt_a_fuzzy_hit():
    assert "57 千卡" in reference_query("150克的枇杷是多少热量？", empty())
    assert reference_query("枇杷酱150克多少热量？", empty()) is None
    assert serving("枇杷", 150, empty()) is None
    assert "扣除骨头" in reference_query("带骨烤鸡腿150克是多少热量", empty())


@pytest.mark.parametrize(
    ("name", "note", "weight", "expected"),
    [
        ("烤鸡腿", "已经去皮，仅计净肉。", "cooked", "us:172380"),
        ("鸡小腿", "烤制，连皮吃。", "unknown", "us:173612"),
        ("烤鸡腿", "未去皮", "cooked", None),
        ("带皮烤鸡腿", "已去皮", "cooked", None),
        ("烤鸡腿", "带皮或去皮未知", "cooked", None),
        ("烤鸡腿", "去皮，带骨称重。", "unknown", None),
        ("去皮烤鸡腿", "净重", "raw", None),
        ("去皮烤鸡腿", "鸡大腿", "cooked", None),
        ("水煮鸡腿去皮", "熟重", "cooked", None),
        ("带皮烤鸡腿", "炖制", "cooked", None),
        ("蜜汁烤鸡腿", "去皮", "cooked", None),
        ("烤鸡腿饭", "去皮", "cooked", None),
    ],
)
def test_photo_attributes_must_be_item_scoped_and_consistent(
    name, note, weight, expected
):
    raw = {
        "name": name,
        "note": note,
        "unit": "g",
        "amount": 130,
        "weight": weight,
        "source": "estimate",
    }
    before = raw.copy()
    assert apply_catalog(raw, Snapshot(), "", False) is bool(expected)
    if expected:
        assert raw["catalog"]["code"] == expected
    else:
        assert raw == before
