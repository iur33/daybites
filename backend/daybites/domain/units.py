"""Shared normalization and per-field scaling."""

from ..schema import Nutrition

# Wire names are explicit so a stale grams command can never resize a volume.
AMOUNT_FIELD = {"g": "grams", "mL": "milliliters"}
UNIT_NAME = {"g": "克", "mL": "毫升"}
BATCH_OPS = ("batch", "batchWithVolume")


def batch_operation(edits):
    """Old servers ignore unknown fields inside a batch. Use an operation
    they reject before any mutation when at least one volume would be lost.
    """
    if any(edit.get("milliliters") is not None for edit in edits):
        return "batchWithVolume"
    return "batch"


def requested_amount(change, unit):
    """Read one same-unit edit. An absent amount means move or delete."""
    field = AMOUNT_FIELD.get(unit)
    if any(change.get(k) is not None for k in AMOUNT_FIELD.values() if k != field):
        raise ValueError("份量单位与原记录不一致")
    return change.get(field) if field else None


def single_resize(rows, revision):
    """Only a single same-unit resize may be resumed or confirmed by text."""
    if len(rows) != 1 or not rows[0]["after"]:
        return False
    old, new = rows[0]["before"], rows[0]["after"]
    return (
        old["unit"] in AMOUNT_FIELD
        and revision["op"] in (*BATCH_OPS, AMOUNT_FIELD[old["unit"]])
        and all(old[k] == new[k] for k in ("day", "meal", "name", "unit"))
        and old["amount"] != new["amount"]
    )


def key(name):
    return "".join(name.casefold().split())


def scaled(values, ratio):
    return Nutrition.model_validate(
        {k: round(v * ratio, 2) if v is not None else None for k, v in values.items()}
    ).model_dump()
