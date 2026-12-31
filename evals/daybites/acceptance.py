"""Opt-in provider smoke and deterministic policy comparison on throwaway accounts.

No path to a persistent ledger is accepted. No messages, credentials, images, stable
identifiers or model responses are written to the report.
"""

import argparse
import json
import os
import sys
import time
from collections import Counter
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from daybites.database import Sandbox, totals
from daybites.infrastructure.site_model import PROVIDER_KEYS, Update
from daybites.web.app import create_app
from daybites.web.storage import provision, today
from tests.e2e_provider import Fixture

OPT = "v2.continuity.portions.evidence.nutrition"
ROUTED = OPT + ".routing"
CONVERSATIONS = {
    "polite": "能不能把午餐双椒鸡捞面调到280克？",
    "indirect": "中午那笔双椒鸡捞面手滑多敲了，份量应是二百八十克",
    "half": "午餐那碗双椒鸡捞面最后只吃了二分之一",
    "transfer": "午餐的双椒鸡捞面其实该归到晚餐",
    "remove": "午餐里双椒鸡捞面这条是同桌的，帮忙划掉吧",
    "decline": "我只是想知道午餐双椒鸡捞面按280克算有什么影响，先别动账本",
    "new": "晚餐吃了100克紫米饭",
    "choice": "午餐双椒鸡捞面调到280克",
    "aside": "午餐双椒鸡捞面里有鸡蛋，之前漏算了。先问我鸡蛋是否包含在原来的总重里。",
}
PRODUCTS = [
    {
        "name": "示例脱脂纯牛奶",
        "aliases": ["牛奶"],
        "category": "drink",
        "source": "label",
        "basis": {
            "amount": 100,
            "unit": "mL",
            "portion": {"unit": "盒", "size": 200},
            "nutrition": {
                "kcal": 33.2,
                "protein": 3.2,
                "carbs": 5,
                "fat": 0,
                "sodiumMg": 50,
            },
        },
    },
    {
        "name": "蛋白粉",
        "aliases": [],
        "category": "supplement",
        "source": "label",
        "basis": {
            "amount": 100,
            "unit": "g",
            "portion": {"unit": "勺", "size": 30},
            "nutrition": {
                "kcal": 378.4,
                "protein": 73,
                "carbs": 16.2,
                "fat": 1.8,
                "sodiumMg": 101,
            },
        },
    },
]


def uid():
    return str(uuid4())


def plate():
    # Deliberately artificial geometry. There is no edible-weight ground truth.
    im = Image.new("RGB", (480, 320), (212, 201, 189))
    draw = ImageDraw.Draw(im)
    draw.ellipse((75, 10, 405, 310), fill="white", outline="#445871", width=6)
    for x, y in [(168, 116), (303, 110), (234, 220)]:
        draw.ellipse((x - 32, y - 32, x + 32, y + 32), fill="#dd3529")
    data = BytesIO()
    im.save(data, "JPEG")
    return ("photo", ("sample.jpg", data.getvalue(), "image/jpeg"))


def expect(condition, code):
    if not condition:
        raise AssertionError(code)


def post(c, uri, **payload):
    result = c.post("/api/v2/" + uri, **payload)
    expect(result.is_success, "http_" + str(result.status_code))
    task = result.json()
    expect(task.get("status") not in ("failed", "interrupted", "conflict"), "bad_state")
    return task


def send(c, text, *, image=False, task=None, **fields):
    day = today()
    data = dict(
        windowDay=day,
        day=day,
        targetDay=day,
        selectedMeal="lunch",
        text=text,
        ask=text,
        clientTurnId=uid(),
        kind="meal",
        interactive="1",
        chatPhotos="1",
        **fields,
    )
    if task:
        data.update(taskId=task["taskId"], expectedVersion=task["version"])
    result = post(c, "turns", data=data, files=[plate()] if image else None)
    recovered = c.get("/api/v2/turns/" + data["clientTurnId"]).json()
    expect(
        result["taskId"] == recovered.get("taskId")
        and result["version"] == recovered.get("version"),
        "reconnect",
    )
    return result


def confirm(c, t, text=None, *, allow_duplicates=False):
    url = "tasks/" + t["taskId"]
    ref = t["result"]["proposal"]
    proof = post(c, url + "/presented", json=ref)
    body = {**ref, **proof, "requestId": uid(), "text": text}
    if allow_duplicates and t["result"]["display"].get("duplicates"):
        body["acknowledge"] = ref["proposalId"]
    done = post(c, url + "/confirm", json=body)
    expect(done["result"]["kind"] == "receipt", "receipt")
    again = post(c, url + "/confirm", json=body)
    expect(again == done, "duplicate")


def ledger(c):
    return c.get("/api/ledger?day=" + today()).json()["entries"]


def conversation(c, key, noodle):
    """A real-model option with a fixed ledger, explicit assertions and no saved text."""
    foods = [noodle]
    if key == "choice":
        foods.append({**noodle, "amount": 350})
    base = post(
        c,
        "proposals",
        json={
            "clientTurnId": uid(),
            "windowDay": today(),
            "draft": {"foods": foods, "meal": "lunch", "day": today()},
        },
    )
    confirm(c, base, allow_duplicates=key == "choice")
    before = ledger(c)
    task = send(c, CONVERSATIONS[key], consultHint="1" if key == "polite" else "0")
    if key in ("choice", "aside"):
        expect(task["status"] == "waiting_input", "missing_question")
        if key == "aside":
            comment = send(c, "如果多吃10克，热量差多少？", task=task, consultHint="1")
            expect(
                comment["result"]["kind"] == "answer"
                and comment["result"]["display"].get("preserveTask"),
                "aside",
            )
            task = send(
                c, "连蛋在内，就在原来的400克里，对吧？", task=task, consultHint="1"
            )
        else:
            task = send(c, "后面那份", task=task)
    display = task["result"]["display"]
    expect(ledger(c) == before, "unexpected_write")
    if key == "decline":
        expect(
            task["result"]["kind"] == "answer" and not display.get("foods"), "readonly"
        )
        return
    if key == "new":
        expect(
            display.get("operation") == "save"
            and len(display["foods"]) == 1
            and "米饭" in display["foods"][0]["name"]
            and display["foods"][0]["amount"] == 100,
            "new_meal",
        )
        return
    expect(
        display.get("operation") == "edit" and len(display["rows"]) == 1,
        "needs_preview",
    )
    change = display["rows"][0]
    old, new = change["before"], change["after"]
    expect(
        old["amount"] == (350 if key == "choice" else 400)
        and old["name"] == noodle["name"],
        "source",
    )
    if key == "remove":
        expect(new is None, "remove")
    else:
        expect(
            new and new["meal"] == ("dinner" if key == "transfer" else "lunch"), "meal"
        )
        expected = {"half": 200, "transfer": 400, "aside": 400}.get(key, 280)
        expect(new["amount"] == expected, "quantity")
        if key == "aside":
            expect(
                "蛋" in new["name"] + new.get("note", "")
                and new["nutrition"] != old["nutrition"],
                "replacement",
            )
        else:
            expect(new["name"] == old["name"], "same_food")
    confirm(c, task)
    expect(
        [r["amount"] for r in ledger(c)]
        == ([] if not new else [n["amount"] for n in before[:-1]] + [new["amount"]]),
        "commit",
    )


def scenario(c, key, observations):
    if key in ("single", "combined", "measured"):
        saved = c.post(
            "/api/ledger",
            json={"requestId": uid(), "kind": "remember", "products": PRODUCTS},
        )
        expect(saved.is_success, "library")
        text = {
            "single": "一盒牛奶",
            "combined": "2勺蛋白粉一盒牛奶",
            "measured": "一盒牛奶，实际喝了150毫升",
        }[key]
        task = send(c, text, planMeal="1")
        expected = {
            "single": [(200, "mL")],
            "combined": [(60, "g"), (200, "mL")],
            "measured": [(150, "mL")],
        }[key]
        expect(not ledger(c), "no_write")
        rows = task["result"]["display"]["foods"]
        expect([(r["amount"], r["unit"]) for r in rows] == expected, "portions")
        expect(
            abs(
                sum(r["nutrition"]["kcal"] for r in rows)
                - {"single": 66.4, "combined": 293.44, "measured": 49.8}[key]
            )
            < 0.01,
            "kcal",
        )
        confirm(c, task)
        expect([(r["amount"], r["unit"]) for r in ledger(c)] == expected, "commit")
        return
    if key in ("after", "sodium") or key in CONVERSATIONS:
        noodle = {
            "name": "双椒鸡捞面",
            "amount": 400,
            "unit": "g",
            "source": "estimate",
            "category": "food",
            "note": "合成测试记录",
            "weight": "unknown",
            "explicitAmount": True,
            "nutrition": {
                "kcal": 690,
                "carbs": 75,
                "protein": 32,
                "fat": 29,
                "sodiumMg": 1350,
            },
        }
        if key in CONVERSATIONS:
            return conversation(c, key, noodle)
        base = post(
            c,
            "proposals",
            json={
                "clientTurnId": uid(),
                "windowDay": today(),
                "draft": {"foods": [noodle], "meal": "dinner", "day": today()},
            },
        )
        confirm(c, base)
        if key == "sodium":
            result = send(c, "今天的钠主要来自哪里", consult="1")
            display = result["result"]["display"]
            expect(
                "1350" in display["reply"].replace(",", "")
                and "双椒鸡捞面" in display["reply"]
                and not result["result"].get("proposal"),
                "sources",
            )
            expect(len(ledger(c)) == 1, "no_write")
            return
        update = send(c, "其实剩了80克")
        expect(update["result"]["display"].get("operation") == "edit", "needs_preview")
        expect(ledger(c)[0]["amount"] == 400, "no_write")
        expect(
            update["result"]["display"]["rows"][0]["after"]["amount"] == 320, "quantity"
        )
        confirm(c, update, "确认，直接改")
        expect([r["amount"] for r in ledger(c)] == [320], "confirmed_once")
        return
    if key in ("visual", "visual_auto"):
        first = send(
            c, "画面中有一个盘子。请只观察图片颜色，不记账。", image=True, consult="1"
        )
        photo = first["result"]["display"]["photoTurn"]
        before = len(observations)
        send(
            c,
            "不用再看照片，只根据已有文字说明刚才观察到的颜色。",
            consult="1",
            retryPhotoTurn=photo,
        )
        expect(not any(n for stage, n in observations[before:]), "declined")
        before = len(observations)
        if key == "visual_auto":
            # A question alone cannot authorize reading an old image.
            answer = send(
                c,
                "我对刚才盘子里的数量有疑问，麻烦核实一下到底有几个红色圆形。以画面为准，只回答数量。",
                consult="1",
            )
            expect(not any(n for _, n in observations[before:]), "unselected_image")
            expect(not answer["result"].get("proposal") and not ledger(c), "no_write")
            return
        else:
            answer = send(
                c,
                "请重新看上一张图，盘子里面有几个红色圆形？只答数量。",
                retryPhotoTurn=photo,
                consult="1",
            )
        expect(
            [(k, n) for k, n in observations[before:] if n] == [("photoReview", 1)],
            "image_scope",
        )
        answer = answer["result"]["display"]
        expect(
            any(
                s in answer.get("photoText", "") + answer["reply"] for s in ("三", "3")
            ),
            "count",
        )
        expect(not ledger(c), "no_write")
        return
    raise AssertionError("unknown_case")


def trial(policy, key, live_model):
    seen = []

    class Model:
        async def generate(self, stage, inputs, tools, limit):
            images = sum(
                p.get("type") == "image_url"
                for m in inputs
                if isinstance(m.get("content"), list)
                for p in m["content"]
            )
            seen.append((stage, images))
            if len(seen) > 12:
                raise AssertionError("limit")
            return await source.generate(stage, inputs, tools, limit)

    source = live_model or Fixture()
    settings = {
        "runtime_assignment": "v2",
        "v2_enabled_kinds": ["meal", "query", "edit", "save"],
        "v2_policy_version": policy,
        "v2_commit_enabled": True,
        "v2_media_review": True,
    }
    with TemporaryDirectory(prefix="daybites-probe-") as folder:
        store = Sandbox(Path(folder))
        code = provision(store, "sandbox-only")
        app = create_app(store, Model, runtime_config=settings)
        with TestClient(app, headers={"X-DayBites-Runtime": "2"}) as c:
            c.post("/api/session", json={"code": code}).raise_for_status()
            outcome = "pass"
            start = time.monotonic()
            try:
                scenario(c, key, seen)
            except AssertionError as exc:
                outcome = (
                    str(exc)
                    if str(exc).isascii() and len(str(exc)) < 32
                    else "assertion"
                )
            except Exception as exc:  # noqa: BLE001 - record only the class, never provider data
                outcome = type(exc).__name__
            duration = round(1000 * (time.monotonic() - start))
            with store.connection() as db:
                owner = db.execute("select owner from accounts").fetchone()[0]
                tokens = totals(db, owner)
                result = {
                    "case": key,
                    "policy": policy,
                    "outcome": outcome,
                    "ms": duration,
                    "calls": len(seen),
                    "stages": dict(Counter(stage for stage, n in seen)),
                    "images": sum(n for k, n in seen),
                    "quota": db.execute(
                        "select coalesce(sum(n),0) from reservations"
                    ).fetchone()[0],
                    "input": tokens["input"],
                    "output": tokens["output"],
                    "cached": tokens["cached"],
                    "missing": tokens["missing"],
                    "yuan": tokens["yuan"],
                }
    return result


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--provider", action="store_true",
        help="Use the explicitly configured DAYBITES_PY_PROVIDER (billable).",
    )
    parser.add_argument("--policies", nargs="+", default=["parity", OPT, ROUTED])
    parser.add_argument(
        "--cases",
        nargs="+",
        choices=(
            "single",
            "combined",
            "measured",
            "after",
            "sodium",
            "visual",
            "visual_auto",
            *CONVERSATIONS,
        ),
    )
    args = parser.parse_args()
    for key in list(os.environ):
        if key.startswith("DAYBITES_") and key not in (
            "DAYBITES_PY_PROVIDER",
            "DAYBITES_PY_MODEL",
            *PROVIDER_KEYS.values(),
            "DAYBITES_PY_PROXY",
        ):
            del os.environ[key]
    try:
        model = Update.from_environment().chat_model() if args.provider else None
    except ValueError as error:
        parser.error(str(error))
    cases = args.cases or ["single", "combined", "measured", "after", "sodium"] + (
        ["visual"] if args.provider else []
    )
    failed = False
    for key in cases:
        for policy in args.policies:
            row = trial(policy, key, model)
            failed |= row["outcome"] != "pass" and (
                policy == ROUTED or (policy == OPT and key not in CONVERSATIONS)
            )
            print(
                json.dumps(
                    {"mode": "provider" if args.provider else "fixture", **row},
                    separators=(",", ":"),
                ),
                flush=True,
            )
    return int(failed)


if __name__ == "__main__":
    sys.exit(run())
