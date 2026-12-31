"""Separate candidates, their ranking and evidence for an exact reference."""

import re
import unicodedata
from dataclasses import dataclass

from .catalog import normalize

# Poultry parts and cooking states are independent constraints. Missing evidence
# leaves multiple candidates. A flavored or composite dish is never an exact hit.
PARTS = {
    "鸡小腿": "鸡小腿|琵琶腿|鸡棒腿|棒棒腿|鸡腿棒",
    "鸡大腿": "鸡大腿|鸡上腿|大鸡腿肉",
    "鸡腿": "鸡全腿|全鸡腿|鸡腿",
    "鸡翅": "鸡翅膀|鸡翅",
    "鸡胸": "鸡胸脯|鸡胸",
}
COOKED = {
    "烤": r"空气炸锅|空气炸|烘烤|烤制|烤|烘焙",
    "炸": "油炸|炸制|炸",
    "炖": "炖煮|炖|水煮|白煮|煮",
    "生": "生重|生的|生",
}
SKIN = {
    "去皮": "去(?:了)?皮|剥(?:了)?皮|不带皮|不含皮|不吃皮|无皮|皮没吃|没吃皮|没皮|只吃了?肉",
    "带皮": "带皮|含皮|有皮|连皮|吃皮",
}
NEGATIVE = re.compile("(?:并非|(?:并不|不|没|未)(?:曾|有|是)?|非)$")
UNCERTAIN = re.compile(
    "可能|大概|假设|疑似|看不[出清]|似乎|推测|不确定|不详|未知|是否|是不是|还是|或|不清楚"
)
COMPOSITE = re.compile("菇|饭|堡|三明治|卷|披萨|面|沙拉|便当|套餐|粉|粥|串烧拼盘")
DESCRIPTION = re.compile(
    "鸡肉|鸡皮|净肉|肉|熟重|熟制|熟|去骨|净重|可食部分|可食|的|无油|原味|清烤|只吃"
)
QUALIFIER = re.compile(
    "已经|仅计|只算|实际|但是|后来|最后|吃了?|只|已|但|鸡|仅|是|的|了|[。!]"
)


def vocabulary(terms):
    # Matching at the earliest position keeps compound cues such as
    # 不带皮 and 空气炸锅 intact instead of reinterpreting their suffix.
    return re.compile("|".join(f"(?P<{k}>{v})" for k, v in terms.items()))


CUT, METHOD, COVER = map(vocabulary, (PARTS, COOKED, SKIN))


@dataclass(frozen=True)
class Variant:
    part: str
    method: str
    skin: str
    remainder: str
    excluded: frozenset[str]
    preferred: str = ""
    qualified: bool = False

    @property
    def exact(self):
        return bool(
            self.method
            and self.skin
            and not self.remainder
            and not self.qualified
            and self.method != "炸"
        )


def poultry(text):
    """Only attach attributes to the cut's own clause or a pure modifier.

    Uncertain, reported and conflicting cues may order alternatives. They
    cannot make a reference exact, even when a search happens to have one hit.
    """
    clauses = [
        normalize(c)
        for c in re.split(r"[,。;、+]|以及|还有", unicodedata.normalize("NFKC", text))
    ]
    matches = [(i, m) for i, c in enumerate(clauses) for m in CUT.finditer(c)]
    if len(matches) != 1:
        return None
    index, cut = matches[0]
    if COMPOSITE.search(clauses[index]):
        return None
    parts = []
    for i, clause in enumerate(clauses):
        rest = COVER.sub("", METHOD.sub("", clause))
        if i == index or not QUALIFIER.sub("", DESCRIPTION.sub("", rest)):
            parts.append(clause)
    phrase = "".join(parts)
    methods, excluded, skins = set(), set(), set()
    qualified = len(clauses) > 1 or bool(UNCERTAIN.search(phrase)) or "水煮" in phrase
    for cue in METHOD.finditer(phrase):
        if NEGATIVE.search(phrase[: cue.start()]):
            excluded.add(cue.lastgroup)
            qualified = True
        else:
            methods.add(cue.lastgroup)
    preferred = ""
    for cue in COVER.finditer(phrase):
        skin = cue.lastgroup
        if NEGATIVE.search(phrase[: cue.start()]):
            skin = "带皮" if skin == "去皮" else "去皮"
            qualified = True
        if re.search("吃|连皮", cue[0]):
            preferred = skin
        skins.add(skin)
    remainder = DESCRIPTION.sub("", COVER.sub("", METHOD.sub("", CUT.sub("", phrase))))
    if "生" in methods and "熟" in phrase:
        return None
    if len(methods) > 1 or len(skins) > 1:
        qualified = True
    if UNCERTAIN.search(phrase):
        if UNCERTAIN.search(METHOD.split(phrase, maxsplit=1)[0]) or not COVER.search(
            phrase
        ):
            methods.clear()
        skins.clear()
        preferred = ""
    only_method = next(iter(methods)) if len(methods) == 1 else ""
    only_skin = next(iter(skins)) if len(skins) == 1 else ""
    return Variant(
        cut.lastgroup,
        only_method,
        only_skin,
        remainder,
        frozenset(excluded),
        preferred,
        qualified,
    )


def described_poultry(name, note):
    """A photo note can fill gaps only if every word describes this serving."""
    base = poultry(name)
    if not base or base.remainder or base.qualified:
        return name
    if not note:
        return name
    if UNCERTAIN.search(note) or re.search(
        "煮|并非|没|未|不是|带骨|不去|不剥|非油炸", note
    ):
        return ""
    note = normalize(note)
    rest = DESCRIPTION.sub("", COVER.sub("", METHOD.sub("", note)))
    if QUALIFIER.sub("", rest):
        return ""
    attrs = []
    for current, pattern in ((base.method, METHOD), (base.skin, COVER)):
        cues = {hit.lastgroup for hit in pattern.finditer(note)}
        if current:
            cues.add(current)
        if len(cues) > 1:
            return ""
        attrs.append(next(iter(cues), ""))
    return base.part + "".join(attrs)


def poultry_matches(text, variants):
    hint = poultry(text)
    if not hint:
        return [], False
    candidates = []
    for (part, cook, cover), code in variants.items():
        if part != hint.part or cook in hint.excluded:
            continue
        if hint.method and hint.method != cook or hint.skin and hint.skin != cover:
            continue
        if cook == "生" and not hint.method and "熟" in text:
            continue
        candidates.append((bool(hint.preferred and hint.preferred != cover), code))
    candidates.sort(key=lambda pair: pair[0])
    return [code for _, code in candidates], hint.exact and len(candidates) == 1
