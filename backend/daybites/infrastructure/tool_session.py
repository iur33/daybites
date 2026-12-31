"""V2 typed tool boundary. Only a validated preview can leave the request."""

import json

from pydantic import JsonValue

from agent_core.contracts import Contract, Fault, fingerprint
from agent_core.execution import Tool, Tools

from ..context import encode
from ..tools import TOOLS, Session, specs


class Observation(Contract):
    value: JsonValue


HINTS = {
    "mixed_proposal": "本轮只查询，未生成预览。根据已读行号，下一轮单独调用 propose_changes。",
    "needs_read": "先用 get_records 核对原日期与行号，再根据结果单独预览。",
    "invalid_arguments": "请检查日期、数量和行号等参数，不能猜测记录。",
    "invalid_change": "改动与原记录不符。更正菜名或配料要返回整道菜的 revise/replace。",
    "wrong_target": "原记录和目标不符，只能修改已定位的那一项。",
    "wrong_operation": "改动种类和要求不符，请核对是改量、改菜、移餐还是删除。",
    "wrong_quantity": "份量与要求不符，请核实吃下的量和剩余量。",
    "wrong_day": "日期与本次明确提到的日期不符，请核对来源和目标日期。",
    "wrong_replacement": "请按已核实的整道菜总重，返回原目标的完整替换。",
    "ambiguous_target": "有多条候选，只追问需要修改哪份。",
    "unresolved_target": "还不能确认目标。只问缺少的菜名或餐次。",
    "invalid_evidence": "缺少本轮原文依据。核对请求，不能引用历史授权。",
    "uncertain_intent": "先澄清是试算还是修改。",
    "not_permitted": "本次不能提出修改，请只回答或澄清。",
    "tool_unavailable": "当前没有这个工具，请按本轮可见工具与约束回答。",
    "no_progress": "没有获得新信息，请停止重复调用，只问缺少的信息。",
}


class ToolSession:
    def __init__(self, execution, state, today, allow):
        self.execution = execution
        self.policy = execution.route
        self.session = Session(state, today, allow)
        self.last = set()
        self.failed = 0
        self.exhausted = False
        self.stats = execution.context_stats
        self.registry = Tools(
            {
                name: Tool(
                    args,
                    Observation,
                    self.handler(name),
                    "propose" if name == "propose_changes" else "read",
                    effect="proposal" if name == "propose_changes" else "read",
                )
                for name, (_, args) in TOOLS.items()
            },
            frozenset(TOOLS),
            readonly=not allow,
        )

    def visible(self):
        permitted = self.registry.visible(self.execution.scope.actor)
        return [spec for spec in specs(True) if spec["function"]["name"] in permitted]

    def handler(self, name):
        async def invoke(actor, args):
            session = self.session
            # The snapshot is request-local. Revalidate the current login on every call.
            scope = self.execution.scope
            with scope.store.connection() as db:
                scope.user(db)
            if name == "propose_changes":
                if any((p.day, p.row) not in session.seen for p in args.changes):
                    raise Fault("needs_read")
                try:
                    preview = session.plan(args)
                except (ValueError, IndexError, OverflowError):
                    raise Fault("invalid_change") from None
                if not self.policy.validate(preview, queried=True):
                    raise Fault(self.policy.rejected)
                session.preview = preview
                return Observation(
                    value={k: v for k, v in preview.items() if k != "snapshots"}
                )
            try:
                return Observation(value=session.query(name, args))
            except (ValueError, IndexError, OverflowError):
                raise Fault("invalid_arguments") from None

        return invoke

    def error(self, reason):
        self.stats["lastToolError"] = reason
        self.failed += 1
        self.exhausted = self.failed >= 2 or reason == "no_progress"
        return encode(
            {"error": HINTS[reason], "code": reason, "retryable": not self.exhausted}
        )

    async def execute(self, call):
        return await self.invoke(call.function.name, call.function.arguments)

    async def invoke(self, name, arguments):
        """Shared policy, caller, budget and evidence checks for every origin."""
        if name not in TOOLS:
            return self.error("tool_unavailable")
        if self.exhausted:
            return self.error("no_progress")
        self.stats["toolAttempts"] = self.stats.get("toolAttempts", 0) + 1
        self.stats[name] = self.stats.get(name, 0) + 1
        if name == "propose_changes":
            self.session.attempted = True
            self.session.preview = None
        try:
            args = json.loads(arguments) if isinstance(arguments, str) else arguments
            key = fingerprint(
                [
                    name,
                    args,
                    len(self.session.seen) if name == "propose_changes" else None,
                ]
            )
        except (ValueError, RecursionError):
            return self.error("invalid_arguments")
        if key in self.last:
            return self.error("no_progress")
        self.last.add(key)
        ex = self.execution
        before = len(self.session.seen)
        try:
            obs = await self.registry.invoke(ex.scope.actor, name, args, ex.budget)
        except Fault as err:
            if err.code not in HINTS:
                raise
            return self.error(err.code)
        if self.failed and self.session.preview:
            self.stats["toolRepaired"] = 1
        if len(self.session.seen) > before:
            self.stats["newEvidence"] = 1
        return encode(obs["value"])
