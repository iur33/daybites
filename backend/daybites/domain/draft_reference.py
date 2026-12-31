"""Resolve a demonstrative against an existing draft, never a proposed food."""

import re

from .mentions import normalized
from .rice import NAMES as RICE

# These are names for referring to a row, not interchangeable nutrition data.
# Match whole names only. E.g. a yogurt with fruit is not unambiguously fruit.
FAMILIES = {
    "谷物 谷类": " ".join(RICE) + " 大米 糙米 糙米饭 小米 大麦 燕麦 燕麦片 玉米 藜麦",
    "乳品 乳制品 奶制品 奶类": "牛奶 鲜奶 酸奶 优格 奶酪 芝士",
    "水果": "苹果 梨 柑橘 橙子 香蕉 葡萄 桃子 柚子 草莓 蓝莓 西瓜 芒果 猕猴桃 火龙果",
    "蔬菜": "青菜 菠菜 生菜 白菜 黄瓜 西兰花 胡萝卜 番茄 西红柿 芹菜 菜花 油麦菜",
    "蛋类 禽蛋": "鸡蛋 鸭蛋 鹌鹑蛋 水煮蛋 煎蛋 蒸蛋 炒蛋",
    "豆制品": "豆腐 豆干 豆腐干 腐竹 豆浆 豆奶",
    "坚果": "腰果 核桃 核桃仁 开心果 松子 巴旦木 杏仁",
    "薯类": "红薯 番薯 地瓜 马铃薯 土豆 紫薯",
    "肉类 肉": "猪肉 牛肉 鸡肉 羊肉 鸭肉 鸡腿 鸡胸 鸡胸肉 牛排 猪排",
    "鱼类 鱼": "鱼肉 三文鱼 鲈鱼 鳕鱼 鲑鱼 鲫鱼 金枪鱼",
    "菌菇 菌类": "香菇 蘑菇 平菇 杏鲍菇 金针菇 木耳",
}
MEMBER = {name: group for group, words in FAMILIES.items() for name in words.split()}
GROUP = {key: family for family in FAMILIES for key in family.split()}
CATEGORY = {"饮品": "drink", "饮料": "drink", "零食": "snack", "补剂": "supplement"}
LABEL = "|".join(sorted(GROUP.keys() | CATEGORY.keys(), key=lambda s: (-len(s), s)))
POINTER = r"[那这]一?[项份样行个种杯碗盘]"
REFERENCE = re.compile(rf"(?:({LABEL})类?的?{POINTER}|{POINTER}({LABEL})类?)")
MODIFIER = re.compile(r"^(?:原味|低脂|脱脂|全脂|无糖|纯|水煮|清蒸|熟|生的)+")


def family(name):
    value = normalized(name)
    return MEMBER.get(value) or MEMBER.get(MODIFIER.sub("", value))


def group_reference(text, rows):
    """Return the unique one-based row and the literal wording of its selector."""
    ref = REFERENCE.search(text)
    if not ref or REFERENCE.search(text, ref.end()):
        return None
    key = ref[1] or ref[2]
    if key in CATEGORY:
        wanted = CATEGORY[key]
        members = [row.get("category") for row in rows]
    else:
        wanted = GROUP[key]
        members = [family(row["name"]) for row in rows]
    # An unknown row could also belong to this group. Do not guess based on
    # the proposed amount, the order of a model response or a substring.
    if None in members or members.count(wanted) != 1:
        return None
    return members.index(wanted) + 1, ref[0]
