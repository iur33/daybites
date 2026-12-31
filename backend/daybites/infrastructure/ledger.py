"""Narrow compatibility adapter for the legacy validator and duplicate protocol."""

from copy import deepcopy

from ..domain.journal import LedgerError, food, meal, mutate, uuid, valid_day


def validated_food(raw):
    clean = food(raw)
    if raw.get("mealHint"):
        clean["mealHint"] = meal(raw["mealHint"])
    # Draft metadata only. The ledger stores the text, not editor state.
    if raw.get("noteEdited") is True:
        clean["noteEdited"] = True
    if raw.get("traceId"):
        clean["traceId"] = uuid(raw["traceId"])
    return clean


def simulate(state, command):
    checked = deepcopy(state)
    duplicates = []
    try:
        keys = mutate(checked, command)
    except LedgerError as error:
        info = error.detail
        if (
            error.status_code != 409
            or not isinstance(info, dict)
            or not info.get("duplicates")
        ):
            raise
        duplicates = info["duplicates"]
        # The signed-in user still has to see the warning and confirm this revision.
        command["duplicateCheck"] = info["token"]
        checked = deepcopy(state)
        keys = mutate(checked, command)
    return checked, keys, duplicates


def day_limit(day, window):
    from agent_core.contracts import Fault

    if valid_day(day) > valid_day(window):
        raise Fault("invalid_request", 400)
    return day


def guarded_commit(invoke):
    from agent_core.contracts import Fault

    try:
        return invoke()
    except LedgerError as error:
        if error.status_code == 409:
            raise Fault("resource_changed") from error
        raise
