"""Deterministic responses for the throwaway Playwright server only."""

import asyncio
import json

from daybites.model import Response


class Fixture:
    async def generate(self, stage, messages, tools, limit):
        data = messages[1]["content"]
        payload = json.loads(data[0]["text"] if isinstance(data, list) else data)
        text = payload.get("本次", payload.get("输入", ""))
        if (
            stage == "meal"
            and "另需汇总" in payload.get("任务约束", {})
            and "甜玉米" in text
        ):
            # The browser test only gets a preview if both real tools are
            # available in order. Never bake a computed total into the reply.
            steps = sum(m["role"] == "tool" for m in messages)
            day = payload["目标日期"]
            if steps < 2:
                name, args = [
                    ("get_records", {"day": day}),
                    (
                        "propose_changes",
                        {"changes": [{"day": day, "row": 1, "grams": 300}]},
                    ),
                ][steps]
                assert name in {t["function"]["name"] for t in tools}
                return Response.model_validate(
                    {
                        "stage": stage,
                        "message": {
                            "tool_calls": [
                                {
                                    "id": str(steps),
                                    "function": {
                                        "name": name,
                                        "arguments": json.dumps(args),
                                    },
                                }
                            ]
                        },
                    }
                )
            body = {"action": "keep", "reply": "请核对。", "foods": []}
        elif stage == "mealPlan":
            body = {
                "parts": ["2勺蛋白粉", "一盒牛奶"]
                if text == "2勺蛋白粉一盒牛奶"
                else []
            }
        elif stage == "meal" and "整单" in text:
            body = {"action":"keep","foods":[],"reply":"按常见份量估算。",
                    "billItems":[{"name":"米饭","kcal":800},{"name":"蔬菜","kcal":400}]}
        elif stage == "photoReview":
            body = "米饭有一小碗，配菜是擂椒。"
        elif stage == "audit":
            body = {"ok": True}
        elif stage == "meal" and isinstance(data, list) and (
            payload.get("另起一餐")
            or text in {"备注是两张图里的餐食", "保留这段未发送的文字", "新的一天再补充"}
        ):
            if payload.get("另起一餐"):
                assert not text and not payload.get("草稿")
                assert not payload.get("当天对话") and not payload["当日汇总"]["已入账明细"]
                assert "刚刚入账的单品" not in payload
            await asyncio.sleep(0.25)
            body = {
                "action": "update",
                "reply": "请核对鸡腿和米饭的可食重量。",
                "photoText": "餐盘中的去皮烤鸡腿和熟米饭",
                "foods": [
                    {"name":"去皮烤鸡腿", "amount":150, "unit":"g", "kcal":230,
                     "carbs":0, "fat":9, "protein":40, "fiberG":0, "sodiumMg":90},
                    {"name":"米饭", "amount":100, "unit":"g", "kcal":120,
                     "carbs":28, "protein":2, "fat":0.3, "fiberG":1, "sodiumMg":2},
                ],
            }
        elif stage == "meal" and text == "午餐有牛排、水煮蛋和豆乳":
            body = {
                "action": "update",
                "reply": "核对午餐。",
                "foods": [
                    {"name":"牛排", "amount":120, "unit":"g", "kcal":246},
                    {"name":"水煮蛋", "amount":100, "unit":"g", "kcal":155},
                    {"name":"豆乳", "amount":200, "unit":"mL", "kcal":74, "category":"drink"},
                ],
            }
        elif stage == "meal" and text == "这份是鲈鱼不是牛排，鸡蛋没吃蛋黄":
            assert not isinstance(data, list) and payload["草稿"][2]["amount"] == 190
            body = {
                "action": "update", "intent": {"kind":"draft"}, "reply":"已调整两项。",
                "foods": [
                    {"name":"水煮蛋（去蛋黄）", "amount":65, "unit":"g", "kcal":34,
                     "draftRow":2, "changeQuote":"鸡蛋没吃蛋黄", "differentRecipe":True},
                    {"name":"鲈鱼", "amount":120, "unit":"g", "kcal":126,
                     "draftRow":1, "changeQuote":"这份是鲈鱼不是牛排"},
                ],
            }
        elif stage == "meal" and "补一小碗毛豆" in text:
            assert len(payload["草稿"]) == 2 and not isinstance(data, list)
            body = {
                "action": "update", "intent":{"kind":"draft"}, "reply":"已添加毛豆。",
                "foods": [
                    {"name":"毛豆", "amount":90, "unit":"g", "kcal":110,
                     "draftRow":0, "changeQuote":"补一小碗毛豆",
                     "carbs":9, "protein":10, "fat":4, "fiberG":5, "sodiumMg":7},
                ],
            }
            if "米饭改到65克" in text:
                assert payload["草稿"][1]["draftRow"] == 2
                body["foods"].insert(0, {
                    "name":"米饭", "amount":65, "unit":"g", "kcal":97.5,
                    "draftRow":2, "changeQuote":"米饭改到65克",
                    "carbs":18, "protein":1, "fat":0.2, "fiberG":0.6, "sodiumMg":1,
                })
        elif stage == "meal" and "鸡腿旁边是番茄" in text:
            current = payload["草稿"]
            assert current[0]["amount"] == 125 and current[0]["kcal"] == 217.5
            body = {
                "action": "update", "intent":{"kind":"draft"}, "reply":"已核对配菜。",
                "foods": [
                    {"name":"番茄", "amount":80, "unit":"g", "kcal":14,
                     "draftRow":2, "changeQuote":"是番茄",
                     "carbs":3, "protein":1, "fat":0.2, "fiberG":0.5, "sodiumMg":3},
                ],
            }
        elif stage == "meal" and isinstance(data, list):
            body = {
                "action": "keep",
                "foods": [],
                "photoText": "双椒鸡捞面餐后剩下辣椒和少量面条",
                "reply": "餐后剩了一些。",
                "leftoverGrams": 100,
            }
        elif stage=="meal" and "调到280" in text:
            body = {"action":"revise", "reply":"请核对", "foods":[], "rows":[1],
                    "revision":{"op":"grams","amount":280},
                    "intent":{"kind":"revise_record","target":"r1","quote":"调到280克"}}
        elif stage=="meal" and "捞面里有鸡蛋" in text:
            body={"action":"keep","reply":"鸡蛋已包括在原来的400克里吗？","foods":[],
                  "intent":{"kind":"clarify","target":"r1","missing":"total"}}
        elif stage=="meal" and "连蛋在内" in text:
            selection=payload["任务约束"]["已选记录"]
            assert selection["name"]=="双椒鸡捞面" and "鸡蛋" in payload["任务约束"]["原更正要求"]
            body={"action":"revise","rows":[selection["row"]],"reply":"请核对",
                  "revision":{"op":"replace"},"intent":{"kind":"revise_record","target":"r1"},
                  "foods":[{"name":"双椒鸡蛋捞面","amount":400,"unit":"g","kcal":720,
                            "carbs":70,"protein":36,"fat":30,"fiberG":3,"sodiumMg":1030}]}
        elif stage == "meal" and ("捞面" in text or "慢速" in text):
            if "慢速" in text:
                await asyncio.sleep(2)
            body = {
                "action": "update",
                "reply": "按一碗双椒鸡捞面估算。",
                "foods": [
                    {
                        "name": "双椒鸡捞面",
                        "amount": 400,
                        "unit": "g",
                        "kcal": 690,
                        "carbs": 75,
                        "fat": 29,
                        "protein": 32,
                        "fiberG": 3,
                        "sodiumMg": 1000,
                    }
                ],
            }
        elif stage == "meal" and "牛奶" in text:
            body = {
                "action": "update",
                "reply": "按一盒估算。",
                "foods": [
                    {
                        "name": "牛奶",
                        "amount": 250,
                        "unit": "mL",
                        "kcal": 83,
                        "carbs": 12.5,
                        "fat": 0,
                        "protein": 8,
                        "fiberG": 0,
                        "sodiumMg": 125,
                    }
                ],
            }
        elif stage == "meal" and "蛋白粉" in text:
            body = {
                "action": "update",
                "reply": "按两勺估算。",
                "foods": [
                    {
                        "name": "蛋白粉",
                        "amount": 60,
                        "unit": "g",
                        "kcal": 227,
                        "carbs": 10,
                        "fat": 1,
                        "protein": 44,
                        "fiberG": 0,
                        "sodiumMg": 60,
                    }
                ],
            }
        elif stage == "meal" and "改成" in text:
            body = {
                "action": "revise",
                "rows": [1],
                "reply": "已核对。",
                "foods": [],
                "revision": {"op": "grams", "amount": 300},
            }
        else:
            body = {"action": "keep", "reply": "这次只查询，不改动账本。", "foods": []}
        return Response.model_validate(
            {
                "stage": stage,
                "message": {
                    "content": body
                    if isinstance(body, str)
                    else json.dumps(body, ensure_ascii=False)
                },
            }
        )
