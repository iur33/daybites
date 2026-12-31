"""Read-only, process-local SQLite search. No user data and no external requests."""

import json
import re
import sqlite3
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from threading import Lock

from ..domain.catalog import Reference, combine, normalize
from ..domain.rice import NAMES as RICE_NAMES
from ..domain.rice import PER_100G, is_plain_rice
from ..domain.variants import poultry_matches
from ..schema import Nutrition
from .catalog_names import NAMES, RECIPES, TOPICS, VARIANTS

RICE = Reference(
    "db:rice",
    "熟米饭",
    Nutrition(**PER_100G).model_dump(),
    "cooked",
    detail="普通熟白米饭，使用食迹的默认热量",
    additions=True,
)


def load():
    entries, synonyms = {}, {}
    raw = json.loads(Path(__file__).with_name("foods.json").read_bytes())
    for code, title, aliases, state, waste, *values in raw:
        if code.startswith("us:"):
            if re.search(r"\braw\b", title, re.IGNORECASE):
                state = "生"
            elif re.search(
                r"\b(cooked|roasted|baked|fried|grilled|boiled)\b", title, re.IGNORECASE
            ):
                state = "熟"
        text = {"生": "raw", "熟": "cooked"}.get(state, "unknown")
        entries[code] = Reference(
            code,
            title,
            dict(zip(Nutrition.model_fields, values, strict=True)),
            text,
            waste,
        )
        synonyms[code] = aliases
    for code, names in NAMES.items():
        item = entries[code]
        synonyms[code] += " " + names
        entries[code] = replace(item, title=names.split()[0], detail=item.title)
    for (part, method, skin), code in VARIANTS.items():
        item = entries[code]
        extra = "裹粉" if method == "炸" and skin == "带皮" else ""
        title = f"{method}{part}（{skin}{extra}）"
        entries[code] = replace(
            item, title=title, detail=item.title, additions=method != "炸"
        )
    for code in (
        "us:169967",
        "us:168463",
        "us:169976",
        "us:170391",
        "us:169980",
        "us:170050",
        "us:175180",
        "tw:K0150101",
    ):
        entries[code] = replace(entries[code], additions=True)
    entries[RICE.code] = RICE
    synonyms[RICE.code] = " ".join(RICE_NAMES)
    for slug, (names, ingredients) in RECIPES.items():
        code = "recipe:" + slug
        parts = [(entries[k], v) for k, v in ingredients.items()]
        detail = "每100克示例配比：" + "、".join(
            f"{item.title}{v}g" for item, v in parts
        )
        entries[code] = Reference(
            code, names.split()[0], combine(parts), "cooked", detail=detail
        )
        synonyms[code] = names
    return entries, synonyms


class Catalog:
    def __init__(self):
        self.items, aliases = load()
        self.exact = {
            normalize(alias): code
            for code, names in NAMES.items()
            for alias in names.split()
        }
        self.topics = {
            normalize(word): codes
            for words, codes in TOPICS.items()
            for word in words.split()
        }
        self.examples = {
            normalize(alias): "recipe:" + slug
            for slug, (names, _) in RECIPES.items()
            for alias in names.split()
        }
        records = []
        for code, food in self.items.items():
            terms = [food.title, food.detail, aliases[code]]
            english = (
                " " + " ".join(re.findall(r"[a-z]+", " ".join(terms).casefold())) + " "
            )
            records.append(
                (
                    code,
                    normalize(food.title),
                    " ".join(normalize(t) for t in terms),
                    english,
                )
            )
        self.lookup = sqlite3.connect(":memory:", check_same_thread=False)
        self.lock = Lock()
        self.lookup.execute(
            "CREATE TABLE foods(code TEXT PRIMARY KEY, name TEXT, keywords TEXT, english TEXT)"
        )
        self.lookup.executemany("INSERT INTO foods VALUES (?,?,?,?)", records)
        self.lookup.commit()
        self.lookup.execute("PRAGMA query_only=ON")

    def match(self, name):
        """Only a specific, unique match can silently supply a baseline."""
        if is_plain_rice(name):
            return RICE
        codes, exact = poultry_matches(name, VARIANTS)
        if codes:
            return self.items[codes[0]] if exact else None
        return self.items.get(self.exact.get(normalize(name)))

    def alternatives(self, name):
        """Only curated families, preparations and recipes can prompt a choice."""
        text = normalize(name)
        if text in self.topics:
            return [self.items[k] for k in self.topics[text]]
        if text in self.examples:
            return [self.items[self.examples[text]]]
        return []

    def search(self, name, limit=8):
        text = normalize(name)
        if not text:
            return []
        if is_plain_rice(name):
            return [RICE]
        codes = [
            code for code in (self.exact.get(text), self.examples.get(text)) if code
        ]
        variants, _ = poultry_matches(name, VARIANTS)
        if variants:
            return [
                self.items[k] for k in list(dict.fromkeys(codes + variants))[:limit]
            ]
        if text in self.topics:
            return self.alternatives(name)[:limit]
        # Match whole words for multi-word English queries in any order.
        # Names, including punctuation, are always bound values.
        words = re.findall("[a-z]+", name.casefold())
        if 2 <= len(words) <= 8 and re.fullmatch(r"[a-zA-Z ,\-]+", name):
            clause = " AND ".join("instr(english,?)" for _ in words)
            values = [" " + word + " " for word in words]
        else:
            clause = "instr(keywords,?)"
            values = [text]
        with self.lock:
            found = self.lookup.execute(
                "SELECT code FROM foods WHERE "
                + clause
                + """ ORDER BY name=? DESC, instr(name,?)=1 DESC, instr(name,?)>0 DESC,
                            length(name), code LIMIT ?""",
                (*values, text, text, text, limit),
            ).fetchall()
        codes.extend(row[0] for row in found)
        return [self.items[k] for k in dict.fromkeys(codes)][:limit]


@lru_cache(maxsize=1)
def catalog() -> Catalog:
    return Catalog()
