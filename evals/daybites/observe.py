"""Summarise unexpired V2 metadata on the database host without starting the app."""

import argparse
import json
import math
import sqlite3
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

FEATURES = {"continuity", "portions", "evidence", "nutrition", "routing"}
REASONS = frozenset(
    [
        "needs_read",
        "mixed_proposal",
        "invalid_arguments",
        "invalid_change",
        "wrong_target",
        "wrong_operation",
        "wrong_quantity",
        "wrong_day",
        "wrong_replacement",
        "ambiguous_target",
        "unresolved_target",
        "invalid_evidence",
        "uncertain_intent",
        "not_permitted",
        "tool_unavailable",
        "no_progress",
        "draft_conflict",
        "invalid_candidate",
    ]
)
LABELS = {
    "entry": {"turn", "manual", "shortcut"},
    "relation": {"fresh", "continue", "aside", "switch", "record"},
    "path": {
        "shortcut",
        "cancel",
        "price",
        "trial",
        "quantity",
        "continuity",
        "library",
        "split",
        "model",
        "tool",
        "direct",
        "draft",
        "clarify",
        "photo",
    },
    "restriction": {"none", "readonly", "question", "hypothetical", "declined"},
    "modelAction": {"keep", "update", "clear", "revise"},
    "intent": {"new_meal", "draft", "revise_record", "clarify", "remember", "answer"},
    "outcome": {"question", "answer", "edit", "save"},
    "missing": {"target", "amount", "total", "scope", "meal", "name"},
    "denial": REASONS,
    "lastToolError": REASONS,
    "candidates": {0, 1, 2},  # 2 is two or more
}
NUMERIC = (
    "clientRouting",
    "consultHint",
    "attached",
    "hasDraft",
    "hasImages",
    "boundTarget",
    "directAllowed",
    "proposeAllowed",
    "visibleReads",
    "visibleReview",
    "visibleProposal",
    "splitAttempt",
    "guarded",
    "annotatedActions",
    "recoveredBatch",
    "summaryRequested",
    "summaryCompleted",
    "reviewRequested",
    "reviewWithheld",
    "reviewCompleted",
    "reviewImages",
    "patchApplied",
    "patchRejected",
    "missingAddition",
    "draftRetry",
    "draftRetryValid",
    "toolAttempts",
    "toolRepaired",
    "newEvidence",
    "presented",
    "get_records",
    "get_goals",
    "get_week",
    "search_history",
    "search_food_library",
    "calculate_nutrition",
    "propose_changes",
    "review_photo",
)
# Projection is a selection of whole turns, not a model token count.
HISTORY = {"historyUnits": 144000, "historyKept": 100000, "historyDropped": 100000}
ROUTING = ", ".join(
    f"json_extract(r.payload,'$.context.{field}') AS {field}"
    for field in ("routeVersion", *LABELS, *NUMERIC, *HISTORY)
)
STATES = {
    "received",
    "planning",
    "executing",
    "verifying",
    "waiting_input",
    "awaiting_confirmation",
    "interrupted",
    "conflict",
    "cancelled",
    "failed",
    "expired",
    "completed",
    "restarted",
    "deadline",
    "model_error",
    "internal",
    "invalid_request",
    "read_only",
    "resource_changed",
    "unavailable",
    "quota",
    "authentication_required",
    "media_disabled",
    "photo_expired",
    "context_limit",
    "budget_exhausted",
    "tool_timeout",
    "forbidden",
    "no_change",
}

# Fixed extraction list. Do not select chat, task workspace, prompts, raw responses,
# account identifiers, request IDs, photo references or ledger changes.
RUNS = f"""
SELECT json_extract(r.payload,'$.policy') policy,
       {ROUTING},
       json_extract(r.payload,'$.taskStatus') taskStatus,
       json_extract(r.payload,'$.status') status,
       json_extract(r.payload,'$.start') started,
       json_extract(r.payload,'$.end') ended,
       json_extract(r.payload,'$.lastEvent') = 'commit' committed,
       json_extract(r.payload,'$.context.imageGroups') reviews,
       json_extract(r.payload,'$.context.toolRejections') toolRejections,
       json_extract(r.payload,'$.context.toolRetries') toolRetries,
       json_extract(r.payload,'$.context.editClarifications') editClarifications,
       json_extract(r.payload,'$.context.unresolvedPreviews') unresolvedPreviews,
       json_extract(r.payload,'$.omitted') omitted,
       count(u.rowid) attempts, coalesce(sum(u.missing),0) unknown_usage,
       coalesce(sum(u.input),0) incoming, coalesce(sum(u.output),0) outgoing,
       coalesce(sum(u.cached),0) cached,
       EXISTS (SELECT 1 FROM agent_reservations b WHERE b.owner=r.owner AND b.key=r.key) reserved,
       EXISTS (SELECT 1 FROM agent_receipts d WHERE d.owner=r.owner AND d.task=r.task) receipt
FROM agent_runs r LEFT JOIN usage u ON (r.owner=u.owner AND r.key=u.turn)
WHERE r.expires>? GROUP BY r.owner,r.key
"""


def safe_policy(label):
    if label == "parity":
        return label
    bits = label.split(".") if isinstance(label, str) else []
    if (
        2 <= len(bits) <= 6
        and bits[0] == "v2"
        and set(bits[1:]) <= FEATURES
        and len(bits) == len(set(bits))
    ):
        return label
    return "other"


def known(status):
    return status if status in STATES else "other"


def observe_route(bucket, row):
    if row["routeVersion"] != 1:
        return
    stages = bucket.setdefault("routing", {})
    for key, allowed in LABELS.items():
        v = row[key]
        if v is not None:
            stages.setdefault(key, Counter())[str(v) if v in allowed else "other"] += 1
    counts = stages.setdefault("counts", Counter())
    counts["runs"] += 1
    for key in NUMERIC:
        value = row[key]
        if type(value) is int and 0 <= value <= (
            61 if key == "annotatedActions" else 32
        ):
            counts[key] += value
    if all(type(row[k]) is int and 0 <= row[k] <= cap for k, cap in HISTORY.items()):
        counts["historyRuns"] += 1
        counts["historyTrimmed"] += int(row["historyDropped"] > 0)
        for key in HISTORY:
            counts[key] += row[key]
    if row["entry"] == "turn":
        counts["withoutModel"] += int(row["attempts"] == 0)
    if row["status"] == "awaiting_confirmation":
        if row["committed"]:
            state = "committed"
        elif row["taskStatus"] in ("conflict", "cancelled"):
            state = row["taskStatus"]
        else:
            state = "unconfirmed" if row["presented"] == 1 else "not_presented"
        stages.setdefault("proposals", Counter())[state] += 1


def summary(path, *, now=None):
    now = time.time() if now is None else now
    uri = Path(path).resolve(strict=True).as_uri() + "?mode=ro"
    policies = {}
    latency = {}
    tasks = Counter()
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        pending = db.execute("SELECT count(*) FROM agent_outbox").fetchone()[0]
        receipts = db.execute(
            "SELECT count(*) FROM agent_receipts WHERE expires>?", (now,)
        ).fetchone()[0]
        for state, count in db.execute(
            "SELECT json_extract(payload,'$.state'),count(*) FROM agent_tasks WHERE expires>? GROUP BY 1",
            (now,),
        ):
            tasks[known(state)] += count
        for row in db.execute(RUNS, (now,)):
            policy = safe_policy(row["policy"])
            bucket = policies.setdefault(
                policy, {"counts": Counter(), "outcomes": Counter()}
            )
            counts = bucket["counts"]
            observe_route(bucket, row)
            counts["runs"] += 1
            for field in (
                "attempts",
                "reserved",
                "unknown_usage",
                "incoming",
                "outgoing",
                "cached",
                "reviews",
                "toolRejections",
                "toolRetries",
                "editClarifications",
                "unresolvedPreviews",
                "omitted",
                "committed",
            ):
                counts[field] += row[field] or 0
            counts["reservationMismatch"] += bool(row["attempts"]) != bool(
                row["reserved"]
            )
            counts["commitWithoutReceipt"] += bool(
                row["committed"] and not row["receipt"]
            )
            finished = row["ended"] is not None
            bucket["outcomes"][known(row["status"]) if finished else "in_flight"] += 1
            if finished:
                ms = max(0, round((row["ended"] - row["started"]) * 1000))
                latency.setdefault(policy, []).append(ms)
    for policy, bucket in policies.items():
        values = sorted(latency.get(policy, []))
        bucket["durationMs"] = {
            "n": len(values),
            "p50": values[math.ceil(len(values) * 0.5) - 1] if values else None,
            "p95": values[math.ceil(len(values) * 0.95) - 1]
            if len(values) >= 20
            else None,
        }
    return {
        "scope": "unexpired_v2",
        "byPolicy": policies,
        "taskStates": tasks,
        "receipts": receipts,
        "outbox": pending,
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("database", type=Path)
    print(json.dumps(summary(cli.parse_args().database), sort_keys=True, indent=2))
