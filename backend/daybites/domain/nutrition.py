"""A projection over recorded rows. Values are totals as entered, not a second estimate."""

import math
import re
from datetime import date

from .ledger_query import LedgerQuery, parse, question
from .mentions import referenced_days

FIELDS = {
    "kcal": ("热量", "kcal", "热量|卡路里|大卡|千卡"),
    "carbs": ("碳水", "g", "碳水"),
    "protein": ("蛋白质", "g", "蛋白质|蛋白(?!粉)"),
    "fat": ("脂肪", "g", "脂肪"),
    "sodiumMg": ("钠", "mg", "钠"),
    "fiberG": ("膳食纤维", "g", "(?:膳食)?纤维"),
}
SOURCE = {
    "estimate": "估算",
    "label": "营养标签",
    "official": "官网",
    "manual": "手动记录",
}


def aggregate(nutritions):
    items = list(nutritions)
    totals = {}
    missing = {}
    for key in FIELDS:
        known = [n[key] for n in items if n.get(key) is not None]
        totals[key] = (
            None if items and not known else math.floor(sum(known) * 100 + 0.5) / 100
        )
        missing[key] = len(items) - len(known)
    return {"count": len(items), "totals": totals, "missing": missing}


def daily(entries):
    return aggregate(e["nutrition"] for e in entries if e["status"] == "recorded")


def format_value(value):
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def attribution(row, key, unit):
    if row.get("partialSoup") and key == "sodiumMg":
        return "汤汁摄入不明"
    if row["nutrition"].get(key) is None:
        return "缺少数据"
    source = SOURCE[row["source"]]
    if row.get("fromLibrary"):
        source = "食品库 · " + source
    basis = row.get("basis")
    if basis and (v := basis["nutrition"].get(key)) is not None:
        return f"{source}，每 {basis['amount']:g} {basis['unit']} 含 {format_value(v)} {unit}"
    if basis:
        return "该项为补充估算，原基准缺失"
    return source + ("，未保留原换算基准" if row["source"] == "label" else "")


def mentions_nutrient(text):
    return any(re.search(pattern, text) for _, _, pattern in FIELDS.values())


def breakdown(text, day, entries, labels, *, requested=False):
    """Respond only to supported ledger questions. Do not swallow meal/correction text."""
    recorded = [r for r in entries if r["day"] == day and r["status"] == "recorded"]
    plan = parse(text, recorded, labels, FIELDS, requested=requested)
    if not isinstance(plan, LedgerQuery):
        return plan
    result = plan.project(recorded)
    if not result:
        return question(f"{day} 没有符合全部条件的已确认记录，请核对食物和餐次。")
    rows, scope = result
    keys, meals = plan.fields, plan.scope.meals
    denominator = daily(scope)
    report = daily(rows)
    output = [day + " · " + "、".join(labels[k] for k in meals) if meals else day]
    for key in keys:
        title, unit, _ = FIELDS[key]
        total = report["totals"][key]
        missing = report["missing"][key]
        if plan.operation == "difference":
            if missing or denominator["missing"][key]:
                output.append(f"{title}数据有缺失，差值未知。")
            else:
                a, b = total, denominator["totals"][key]
                output.append(f"{title}相差 {format_value(abs(a - b))} {unit}")
            continue
        known = "已知" if missing else ""
        output.append(
            f"{title}{known}合计 {format_value(total)} {unit}"
            if total is not None
            else f"{title}未知"
        )
        if missing:
            output.append(f"{missing} 项缺失，未按 0 计算。")
        base = denominator["totals"][key]
        complete = not denominator["missing"][key] and bool(base)
        if plan.operation == "share":
            output.append(
                f"占{title}总量 {format_value(base)} {unit} 的 {total / base:.1%}"
                if complete
                else "总量为零或有缺失，无法计算占比。"
            )
        ranked = sorted(
            rows,
            key=lambda e: (
                e["nutrition"].get(key) is None,
                -(e["nutrition"].get(key) or 0),
            ),
        )
        for r in ranked[:15]:
            amount = r["nutrition"].get(key)
            contribution = (
                f"{format_value(amount)} {unit}" if amount is not None else "未知"
            )
            if complete and (
                len(rows) > 1 or (plan.operation == "sum" and not plan.scope.names)
            ):
                contribution += f"（{amount / base:.1%}）"
            weight = f" {r['amount']:g} {r['unit']}" if r.get("amount") else ""
            output.append(
                f"{labels[r['meal']]} · {r['name']}{weight}　{contribution} · {attribution(r, key, unit)}"
            )
        if len(ranked) > 15:
            output.append("其余项目可在账本的营养来源中查看。")
    if "sodiumMg" in keys:
        output.append(
            "钠按账本中的毫克数相加。调料用量、剩汤和估算份量会影响实际摄入。"
        )
    return {
        "action": "keep",
        "foods": [],
        "reply": "\n".join(output),
        "metrics": report,
    }


def preview_summary(text, entries, changes, day, labels):
    """Resolve relative scopes only from simulated edits, never from a model total."""
    references = [pair["after"] or pair["before"] for pair in changes]
    if "这餐" in text or "这顿" in text:
        meals = {r["meal"] for r in references}
        if len(meals) != 1:
            return None
        text = text.replace("这餐", labels[next(iter(meals))]).replace(
            "这顿", labels[next(iter(meals))]
        )
    days = {d.isoformat() for d in referenced_days(text, date.fromisoformat(day))}
    if not days:
        days = {r["day"] for r in references}
    if len(days) != 1:
        return None
    day = next(iter(days))
    if not mentions_nutrient(text):
        text += "热量"
    result = breakdown(text, day, entries, labels, requested=True)
    if not result or "metrics" not in result:
        return None
    return "按预览计算，尚未入账\n" + result["reply"]
