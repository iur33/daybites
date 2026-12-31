"""Scoped text projection and explicit observations for one conversation day."""

import json
import re

from agent_core.context import Part, select

from ..context import encode, history

ROLE = {
    "餐前": "before",
    "餐后": "after",
    "吃完": "after",
    "标签": "label",
    "另一个角度": "angle",
}
CORRECTION = re.compile(
    r"(?:不是|并非)([\u4e00-\u9fff]{1,12}?)[，,]?(?:而是|是)([\u4e00-\u9fff]{1,12})(?:[ ，。！!？?、,]|$)"
)
ROLES = re.compile(
    r"第?([一二三123])张(?:照片|图)?(?:是|为)?(餐后|餐前|吃完|标签|另一个角度)"
)
MEASURED = re.compile(
    r"([\u4e00-\u9fff]{1,10}?)\s*(\d{1,5}(?:\.\d+)?)\s*(g|克|毫升|ml)(?![a-z])",
    re.IGNORECASE,
)


def measures(ask):
    """Explicit ingredient evidence remains text, never an instruction to resize the dish."""
    results = []
    for label, number, unit in MEASURED.findall(ask):
        name = re.split(
            r"标注|写的|写了|上面写着|我吃了|用了|其中|配料|实际是|其中有", label
        )[-1].strip("约为有是")
        if name and not re.search("剩|修改|改成|吃了|整碗|一共|实际", name):
            results.append({"对象": name, "数量": number + unit})
    return results[:8]


def revised_roles(size, text, groups=()):
    roles = ["unknown"] * size
    for group in groups or ():
        for p in group.get("photos", []):
            if 1 <= p["n"] <= size:
                roles[p["n"] - 1] = p["role"]
    for number, label in ROLES.findall(text):
        position = "一二三".index(number) if not number.isdigit() else int(number) - 1
        if position < size:
            roles[position] = ROLE[label]
    return roles


def utf16(text):
    return len(text.encode("utf-16-le")) // 2


def metadata(db, owner, day):
    # A SQL scope includes both the authenticated owner and the selected
    # conversation day. Matching a printable string is not receipt provenance.
    result = {
        key: (task, json.loads(payload), expires)
        for key, task, payload, expires in db.execute(
            "SELECT key,task,payload,expires FROM agent_evidence WHERE owner=? AND expires>unixepoch() AND json_extract(payload,'$.day')=? ORDER BY rowid",
            (owner, day),
        )
    }
    for _, info, _ in result.values():
        patch = info.get("roleUpdate")
        if patch and patch["target"] in result:
            _, original, _ = result[patch["target"]]
            if original.get("count") == len(patch["roles"]):
                original["roles"] = patch["roles"]
    return result


def project(ctx, req, execution, meta, *, explicit=None):
    """Prefer whole task turns and bound photos over unrelated old chat."""
    actor = execution.scope.actor
    task = execution.task
    focused = execution.aside or task
    routed = "routing" in execution.features
    parts = []
    visible = {}
    total = len(ctx.saved)
    # A photo draft has its own sequence of corrections. A user-selected
    # reference or an aside may still look outside it. No old image bytes here.
    isolated = focused.workspace.get("photoDraft") and not execution.aside
    for i, t in enumerate(ctx.saved):
        identifier = t.id or f"missing/{i}"
        group, info, expires = meta.get(identifier, (None, {}, None))
        if isolated and group != focused.id and identifier != explicit:
            continue
        line = history([t], [], req.windowDay)
        if not line:
            continue
        linked = group == focused.id
        score = (
            ((16000 if routed else 4000) if linked else 0)
            + (2000 if t.photoText else 0)
            + (1000 if info.get("records") else 0)
        )
        parts.append(
            Part(
                identifier,
                actor.owner,
                "history",
                line + "\n",
                priority=score + min(i, 999) + (8000 if i >= total - 8 else 0),
                required=(i == total - 1 or identifier == explicit),
                expires=expires,
                scope=t.day.isoformat(),
                capability="read",
            )
        )
        visible[identifier] = t
    selection = select(
        actor,
        parts,
        now=execution.scope.rt.clock(),
        # Prefer the task during interjections. Keep complete turns, including
        # any explicitly referenced photo, ahead of unrelated older context.
        capacity=72000 if routed else 144000,
        scope=task.conversation,
        measure=utf16,
    )
    ctx.saved = [visible[p.key] for p in selection.selected]
    execution.context_stats.update(
        historyUnits=selection.units,
        historyKept=len(selection.selected),
        historyDropped=selection.dropped,
        imageGroups=0,
        newImages=len(req.photos),
    )
    modifiers = [{"原判断": a, "用户更正": b} for a, b in CORRECTION.findall(req.text)][
        :8
    ]
    details = {"任务版本": task.version, "目标日期": req.day.isoformat()}
    if modifiers:
        details["食材更正"] = modifiers
    if fixed := measures(req.text):
        details["用户提供的局部数量"] = fixed
    if focused.workspace.get("mealContext"):
        details["之前确认的时间线索"] = focused.workspace["mealContext"]
    execution.projection = details
    return details


def indexed(db, owner, day, turns, meta, *, task_id, text, explicit, observations=None):
    """Complete group indexed by opaque key internally and by ordinal externally."""
    counts = dict(
        db.execute(
            "SELECT id,COUNT(*) FROM media WHERE owner=? AND day=? AND expires>unixepoch() GROUP BY id",
            (owner, day),
        )
    )
    confirmed = {}
    for turn in turns:
        if turn.id in meta:
            task, info, _ = meta[turn.id]
            if info["kind"] == "receipt" and info["records"]:
                confirmed[task] = turn.answer[:300]
    groups = {}
    connected = []
    for turn in turns:
        key = turn.id
        if key not in counts or turn.day.isoformat() != day:
            continue
        task, info, _ = meta.get(key, (None, {}, None))
        if info.get("count", counts[key]) != counts[key]:
            continue
        if task == task_id:
            connected.append(key)
        roles = info.get("roles") or revised_roles(counts[key], turn.ask)
        data = {
            "张数": counts[key],
            "原图说明": turn.ask[:220],
            "解析摘要": (turn.photoText or turn.answer)[:480],
            "照片角色": roles,
        }
        if facts := measures(turn.ask):
            data["食材局部数量"] = facts
        if task in confirmed:
            data["随后入账回执"] = confirmed[task]
        groups[key] = data
    key = explicit or (connected[-1] if connected else None)
    if key in groups:
        roles = groups[key]["照片角色"]
        before = roles.copy()
        for i, updated in enumerate(revised_roles(len(roles), text)):
            if updated != "unknown":
                roles[i] = updated
        if observations is not None and before != roles and key in meta:
            observations["roleUpdate"] = {"target": key, "roles": roles}
    return groups


def observed(question, images, result):
    if not images:
        return {}
    return {
        "count": len(images),
        "roles": revised_roles(len(images), question, result.get("photoGroups")),
    }


def review_prompt(info):
    return encode(
        {
            k: v
            for k, v in info.items()
            if k in ("原图说明", "食材局部数量", "照片角色", "解析摘要")
        }
    )
