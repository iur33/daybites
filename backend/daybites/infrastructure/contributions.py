"""Consent-bound sample staging, correction and label synchronization."""

import base64
import json
import os
import re
import time
from dataclasses import dataclass, field

from ..context import encode
from ..domain.journal import uid


@dataclass
class PendingMedia:
    """Keep bytes in request memory until the authenticated turn commits."""

    owner: str
    epoch: str | None
    chat: list = field(default_factory=list, repr=False)
    samples: list = field(default_factory=list, repr=False)
    links: list = field(default_factory=list, repr=False)

    def persist(self, db, user):
        if self.owner != user["owner"]:
            raise ValueError("invalid media owner")
        if self.chat:
            db.executemany("INSERT INTO media VALUES(?,?,?,?,?,?)", self.chat)
        if self.links and self.epoch and self.epoch == user["epoch"]:
            db.executemany("INSERT INTO sample_images VALUES(?,?,?,?,?)", self.samples)
            db.executemany("INSERT INTO staging VALUES(?,?,?,?,?)", self.links)


def stage(db, user, form, result, photos, day, *, execution=None):
    batch = plan_media(user, form, result, photos, day)
    # Only compare exact bytes retained for this user's current conversation.
    # This is an advisory signal. It never selects a meal or blocks a draft.
    if form.get("newMeal") == "1" and any(
        db.execute(
            "SELECT 1 FROM media WHERE owner=? AND day=? AND expires>unixepoch() "
            "AND length(jpeg)=? AND jpeg=? LIMIT 1",
            (batch.owner, day, len(data), data),
        ).fetchone()
        for _, _, _, _, data, _ in batch.chat
    ):
        result["photoSeen"] = True
    if execution is not None:
        execution.pending_media = batch
    else:
        batch.persist(db, user)


def plan_media(user, form, result, photos, day):
    owner = user["owner"]
    pending = PendingMedia(owner, user["epoch"])
    now = int(time.time())
    images = [base64.b64decode(p["data"]) for p in photos]
    if photos and form.get("chatPhotos") == "1":
        tid = uid()
        for i, data in enumerate(images):
            pending.chat.append((owner, day, tid, i, data, now + 600))
        result["photoTurn"] = tid
    groups = result.pop("photoGroups", None)
    safe = result.pop("safePhotos", False)
    if (
        not photos
        or not safe
        or not user["epoch"]
        or form.get("epoch") != user["epoch"]
    ):
        return pending
    if not groups and len(photos) == 1:
        groups = [
            {
                "items": list(range(1, len(result["foods"]) + 1)),
                "photos": [{"n": 1, "role": "single"}],
            }
        ]
    for group in groups or []:
        if not group["items"]:
            continue
        batch = uid()
        for position, source in enumerate(group["photos"]):
            pending.samples.append(
                (owner, batch, position, images[source["n"] - 1], now + 3600)
            )
        for i in group["items"]:
            trace = uid()
            result["foods"][i - 1]["traceId"] = trace
            payload = {
                "group": batch,
                "images": [
                    {
                        **{k: v for k, v in photos[p["n"] - 1].items() if k != "data"},
                        "role": p["role"],
                    }
                    for p in group["photos"]
                ],
            }
            pending.links.append(
                (owner, user["epoch"], trace, encode(payload), now + 3600)
            )
    return pending


sensitive = re.compile(
    r"(?:\d[ -]?){7}|@|https?:|www\.|微信|手机号|邀请码|身份证|学号|姓名|住址|订单|电话|地址|宿舍|账号|密码|二维码|[a-z0-9_-]{20}",
    re.IGNORECASE,
)


def clean_words(lines):
    return [
        x if isinstance(x, str) and not sensitive.search(x) else None
        for x in (lines or [])
    ]


def safe_note(entry, corrected):
    note = entry["note"]
    return (
        "" if sensitive.search(note) or (corrected and re.search(r"\d", note)) else note
    )


def sync(db, p, s, m, ids):
    if not p["epoch"]:
        return
    owner = p["owner"]
    by_id = {
        e["id"]: e
        for e in s["entries"]
        if e["status"] == "recorded" and not sensitive.search(e["name"])
    }
    for row in db.execute(
        "SELECT id,payload FROM contributions WHERE owner=?", (owner,)
    ).fetchall():
        obj = json.loads(row["payload"])
        old_ids = obj["ids"]
        obj["ids"] = [i for i in obj["ids"] if i in by_id]
        if not obj["ids"]:
            db.execute("DELETE FROM contributions WHERE id=?", (row["id"],))
        elif old_ids != obj["ids"] or set(ids).intersection(obj["ids"]):
            obj["corrected"] = True
            if p["wording"]:
                obj["corrections"].extend(clean_words(m.get("correctionText")))
            db.execute(
                "UPDATE contributions SET payload=? WHERE id=?",
                (encode(obj), row["id"]),
            )
    c = m.get("contribution")
    if (
        not c
        or sensitive.search(c.get("text", ""))
        or any(i not in by_id for i in ids)
        or c["epoch"] != p["epoch"]
        or m["kind"] != "save"
        or m["status"] != "recorded"
    ):
        return
    groups = {}
    for i, change in zip(ids, m["changes"], strict=True):
        if change["entryId"]:
            continue
        batch = "text"
        images = []
        if c["hasImages"]:
            trace = change["food"].get("traceId")
            row = db.execute(
                "SELECT payload FROM staging WHERE owner=? AND epoch=? AND id=? AND expires>?",
                (owner, p["epoch"], trace, time.time()),
            ).fetchone()
            if not row:
                continue
            src = json.loads(row[0])
            images = src["images"]
            batch = src["group"]
            db.execute("DELETE FROM staging WHERE owner=? AND id=?", (owner, trace))
        groups.setdefault(batch, {"images": images, "ids": []})["ids"].append(i)
    for batch, obj in groups.items():
        sample_id = uid() if batch == "text" else batch
        if (
            batch != "text"
            and not db.execute(
                "UPDATE sample_images SET expires=NULL WHERE owner=? AND batch=? AND expires>?",
                (owner, batch, time.time()),
            ).rowcount
        ):
            continue
        obj.update(
            original=c.get("text") if p["wording"] else None,
            corrections=clean_words(c.get("corrections")) if p["wording"] else [],
            manual=list(filter(None, clean_words(c.get("manualEdits"))))
            if p["wording"]
            else [],
            corrected=c.get("corrected", False),
            model=os.getenv("LAB_MODEL", "agent") if c.get("usedModel") else None,
        )
        db.execute(
            "INSERT INTO contributions VALUES(?,?,?,?)",
            (owner, p["epoch"], sample_id, encode(obj)),
        )
