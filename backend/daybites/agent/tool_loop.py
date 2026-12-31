"""Bounded model ↔ tool exchange, independent of food estimation and persistence."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..context import encode
from ..model import ModelError
from ..tools import TOOLS, Session, specs

if TYPE_CHECKING:
    from ..infrastructure.tool_session import ToolSession


class StopTools(Exception):
    """End this exchange with a clarification. Never retry a failed write."""


@dataclass
class ToolLoop:
    session: Session
    linked: bool
    stats: dict | None
    gateway: ToolSession | None
    span: Callable[[str], AbstractContextManager]

    def count(self, field):
        if self.stats is not None:
            self.stats[field] = self.stats.get(field, 0) + 1

    def visible(self, ctx, enabled):
        tools = []
        if enabled:
            tools = self.gateway.visible() if self.gateway else specs(self.session.edit)
        if self.gateway:
            names = {t["function"]["name"] for t in tools}
            self.stats.update(
                toolCount=len(names),
                visibleReads=int("get_records" in names),
                visibleProposal=int("propose_changes" in names),
                visibleReview=int("review_photo" in names),
            )
        return tools

    def check(self, calls, available, remaining):
        if (
            not available
            or len(calls) > remaining
            or len({c.id for c in calls}) != len(calls)
        ):
            if self.linked and (self.session.edit or self.gateway):
                self.count("toolRejections")
                raise StopTools
            raise ModelError("invalid tool round")
        proposals = sum(c.function.name == "propose_changes" for c in calls)
        mixed = bool(proposals and len(calls) > 1 and self.session.edit)
        if proposals and (mixed or self.session.attempted):
            if not self.linked:
                raise ModelError("proposal requires a separate round")
            if self.session.preview or proposals > 1:
                self.count("toolRejections")
                raise StopTools
            if not mixed:
                self.count("toolRetries")
        return mixed

    async def invoke(self, call, *, mixed):
        name = call.function.name
        if name == "propose_changes" and mixed:
            # A read in this same response cannot authorize its paired proposal.
            self.session.attempted = True
            if self.gateway:
                self.count("toolAttempts")
                self.count(name)
                return self.gateway.error("mixed_proposal")
            return encode(
                {
                    "error": "本轮只查询，未生成预览。根据本轮查到的行号，下一轮单独调用 propose_changes。若有歧义，仅追问缺失项。"
                }
            )
        if name == "review_photo":
            self.count("toolRejections")
            raise StopTools("需要检查原图时，请点对应照片下的「引用原图追问」。")
        if name not in TOOLS:
            if self.gateway:
                return self.gateway.error("tool_unavailable")
            raise ModelError("unknown tool")
        with self.span("tool." + name):
            return (
                await self.gateway.execute(call)
                if self.gateway
                else self.session.execute(call)
            )

    async def preview_resizes(self, changes):
        """A server-derived batch still needs an observed read before the proposal."""
        for name, args in (
            ("get_records", {"day": changes[0]["day"]}),
            ("propose_changes", {"changes": changes}),
        ):
            with self.span("tool." + name):
                result = await self.gateway.invoke(name, args)
            if result.startswith('{"error":'):
                self.count("toolRejections")
                return
        if self.session.preview:
            self.count("recoveredBatch")

    async def complete(self, generate, policy, history, tools):
        remaining = policy.calls
        for i in range(policy.rounds + 1):
            available = (
                tools
                if i < policy.rounds
                and remaining
                and not (self.gateway and self.gateway.exhausted)
                else []
            )
            message = await generate("meal", history, available)
            calls = message.tool_calls
            if not calls:
                return message
            mixed = self.check(calls, available, remaining)
            if self.gateway:
                remaining -= len(calls)
            history.append({"role": "assistant", **message.model_dump()})
            for call in calls:
                content = await self.invoke(call, mixed=mixed)
                if content.startswith('{"error":'):
                    self.count("toolRejections")
                history.append(
                    {"role": "tool", "tool_call_id": call.id, "content": content}
                )
        raise ModelError("tool limit")
