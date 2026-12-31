"""One mutation implementation, shared between V1 and the V2 confirmation handler."""

import json
from dataclasses import dataclass

from agent_core.contracts import Fault

from ..context import encode
from ..domain.journal import mutate, require, uuid, view
from ..infrastructure.contributions import sync
from ..infrastructure.legacy_auth import digest


@dataclass
class Mutation:
    state: dict
    changed: list[str]
    applied: bool


def apply(db, user, command, *, strict=False):
    owner = user["owner"]
    rid = uuid(command["requestId"])
    checksum = digest(json.dumps(command, sort_keys=True, allow_nan=False))
    found = db.execute(
        "SELECT hash FROM mutations WHERE owner=? AND id=?", (owner, rid)
    ).fetchone()
    state = json.loads(user["data"])
    if found:
        if strict:
            # V2 retries resolve from their receipt, not a V1 id with the same bytes.
            raise Fault("idempotency_conflict")
        require(found[0] == checksum, "请求编号重复", 409)
        return Mutation(state, [], False)
    changed = mutate(state, command)
    sync(db, user, state, command, changed)
    db.execute("UPDATE profiles SET data=? WHERE owner=?", (encode(state), owner))
    db.execute("INSERT INTO mutations VALUES(?,?,?)", (owner, rid, checksum))
    return Mutation(state, changed, True)


def projection(state, day, user, enabled, provider):
    return {
        **view(state, day),
        "undoToken": None,
        "analysisEnabled": bool(enabled),
        **({"analysisProvider": provider} if enabled and provider else {}),
        "shareWording": bool(user["wording"]),
        **({"contributionEpoch": user["epoch"]} if user["epoch"] else {}),
    }
