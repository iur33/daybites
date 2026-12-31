"""Bounded user-initiated draft adjustments. No direct mutation route."""

from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from agent_core.contracts import Contract, Id, Payload

from ..schema import Meal, Name

Short = Annotated[str, Field(max_length=1200)]


class Choice(Contract):
    name: Name
    fix: StrictBool


class Sample(Contract):
    epoch: Id
    text: Short
    hasImages: StrictBool
    corrected: StrictBool = False
    usedModel: StrictBool = False
    corrections: list[Short] = Field(default_factory=list, max_length=120)
    manualEdits: list[Short] = Field(default_factory=list, max_length=120)


class DraftIntent(Contract):
    day: str
    meal: Meal
    foods: list[Payload] = Field(min_length=1, max_length=20)
    choices: list[Choice] = Field(default_factory=list, max_length=20)
    sample: Sample | None = None


class EditIntent(Contract):
    kind: Literal["reviseDay"]
    day: str
    snapshot: str = Field(max_length=500000)
    entryIds: list[Id] = Field(min_length=1, max_length=200)
    revision: Payload
    correctionText: list[Short] | None = Field(None, max_length=120)
    requestId: Id | None = None


class DraftReference(Contract):
    taskId: Id
    expectedVersion: int = Field(strict=True, ge=1)


class ProposalIntent(Contract):
    windowDay: str
    clientTurnId: Id
    taskId: Id | None = None
    expectedVersion: int | None = Field(None, strict=True, ge=1)
    draft: DraftIntent | None = None
    edit: EditIntent | None = None
    merge: DraftReference | None = None
    ask: Short | None = None

    @model_validator(mode="after")
    def single(self):
        if sum(v is not None for v in (self.draft, self.edit, self.merge)) != 1:
            raise ValueError("select one action")
        if self.merge and (not self.taskId or self.taskId == self.merge.taskId or self.ask is not None):
            raise ValueError("select two different drafts")
        return self
