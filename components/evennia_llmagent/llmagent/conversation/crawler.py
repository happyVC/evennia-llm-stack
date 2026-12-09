"""CrawlerBrain execution handler for autonomous conversation invitations."""

from __future__ import annotations

from django.conf import settings

from crawlerbrain.brain import ExecutionResult
from crawlerbrain.execution import ExecutionHandler

from .tools import ConversationToolError, tools


class ConversationExecutionHandler(ExecutionHandler):
    def execute(self, *, npc, step):
        if not bool(getattr(settings, "LLMAGENT_CONVERSATION_AUTONOMOUS_ENABLED", False)):
            return ExecutionResult(
                False,
                "Autonomous conversations are disabled.",
                command=f"conversation:{step.command}",
            )
        params = dict(step.params or {})
        candidates = tools.candidates(npc, location=getattr(npc, "location", None))
        if not candidates:
            return ExecutionResult(False, "No eligible conversation target.", command="conversation:invite")
        requested = params.get("target")
        selected = candidates[0]
        requested_is_eligible = any(candidate.obj == requested for candidate in candidates)
        try:
            session = tools.propose(
                initiator=npc,
                invitee=selected.obj,
                topic=str(params.get("topic") or "轻松聊聊"),
                goal=str(params.get("goal") or "满足社交需要并了解对方近况"),
                source="crawler",
                metadata={
                    "action_id": str(getattr(step, "action_id", "") or ""),
                    "candidate_score": float(selected.score),
                    "candidate_reason": str(selected.reason or ""),
                    "requested_target_id": getattr(requested, "id", None),
                    "requested_target_was_eligible": requested_is_eligible,
                },
            )
        except ConversationToolError as err:
            return ExecutionResult(False, str(err), command="conversation:invite")
        return ExecutionResult(
            True,
            f"conversation #{session.id} invitation queued for {selected.obj.key}",
            command=f"conversation:{session.id}",
        )
