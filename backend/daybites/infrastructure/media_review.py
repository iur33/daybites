"""One scoped, expiring media tool shared by the UI and agent. Text exits the tool."""

from pydantic import Field, StrictInt

from agent_core.contracts import Contract, Fault
from agent_core.execution import Tool, Tools

from ..agent.evidence import review_prompt
from ..infrastructure.photo_lookup import read_images, review_group


class Selection(Contract):
    group: StrictInt = Field(ge=1)


class Observation(Contract):
    notes: str = Field(min_length=1, max_length=2000)


class MediaReview:
    def __init__(self, execution, key, info, question):
        self.execution = execution
        self.owner = execution.scope.actor.owner
        self.day = execution.task.conversation
        self.key, self.info, self.question = key, info, question
        self.used = False

    def validate(self, db, key, required):
        scope = self.execution.scope
        if not self.execution.media_allowed():
            raise Fault("media_disabled", 403)
        scope.user(db)
        order = [
            r[0]
            for r in db.execute(
                "SELECT position FROM media WHERE owner=? AND day=? AND id=? AND expires>unixepoch() ORDER BY position",
                (self.owner, self.day, key),
            )
        ]
        live = db.execute(
            "SELECT 1 FROM chat WHERE owner=? AND day=? AND id=? AND expires>unixepoch()",
            (self.owner, self.day, key),
        ).fetchone()
        if not live or order != list(range(required)) or required not in (1, 2, 3):
            raise Fault("photo_expired", 404)

    async def explicit(self, model, key):
        if key != self.key:
            raise Fault("photo_expired", 404)
        ex = self.execution

        async def read(actor, selection):
            if selection.group != 1 or self.used:
                raise Fault("photo_expired", 404)
            self.used = True
            info = self.info
            with ex.scope.store.connection() as db:
                self.validate(db, key, info["张数"])
                photos = read_images(db, actor.owner, self.day, key)
            if len(photos) != info["张数"]:
                raise Fault("photo_expired", 404)
            ex.media_guard = lambda db: self.validate(db, key, len(photos))
            ex.context_stats.update(imageGroups=1, reviewImages=len(photos))
            try:
                reviewed = await review_group(
                    model, photos, {"原图说明": review_prompt(info)}, self.question
                )
            finally:
                ex.media_guard = None
            return Observation(notes=reviewed["观察"])

        registry = Tools(
            {
                "review_photo": Tool(
                    Selection, Observation, read, "photo", seconds=19, effect="metered"
                )
            },
            frozenset({"review_photo"}),
            readonly=True,
        )
        result = await registry.invoke(
            ex.scope.actor, "review_photo", {"group": 1}, ex.budget
        )
        return {**self.info, "观察": result["notes"]}
