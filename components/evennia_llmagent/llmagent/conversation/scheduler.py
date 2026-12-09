"""Durable conversation request scheduler using the shared LLM dispatcher."""

from __future__ import annotations

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from twisted.internet import reactor

from llmstore.tools import tools as llmstore_tools

from llmagent.client import OpenAICompatibleClient
from llmagent.dispatcher import get_dispatcher
from llmagent.models import (
    ConversationSession,
    ConversationTurnRequest,
    LLMAgentProfile,
)
from llmagent.registry import LLMPurpose, registry

from .prompt import SYSTEM_PROMPT, build_prompt
from .protocol import (
    invitation_schema,
    parse_invitation,
    parse_response,
    parse_turn,
    response_schema,
    turn_schema,
)
from .tools import ConversationToolError, tools


class ConversationScheduler:
    def recover_running(self) -> int:
        return tools.recover_running()

    def pump(self) -> int:
        if not bool(getattr(settings, "LLMAGENT_CONVERSATION_ENABLED", False)):
            return 0
        tools.expire_due()
        maximum = _bounded_int("LLMAGENT_CONVERSATION_MAX_STARTS_PER_PUMP", 2, 1, 20)
        started = 0
        for _index in range(maximum):
            request = self._claim_next()
            if request is None:
                break
            self.process_request(request.id)
            started += 1
        return started

    def _claim_next(self):
        now = timezone.now()
        with transaction.atomic():
            request = (
                ConversationTurnRequest.objects.select_for_update()
                .select_related("session", "speaker")
                .filter(status=ConversationTurnRequest.Status.PENDING, due_at__lte=now)
                .order_by("due_at", "id")
                .first()
            )
            if request is None:
                return None
            if request.expires_at and request.expires_at <= now:
                request.status = ConversationTurnRequest.Status.EXPIRED
                request.finished_at = now
                request.error = "request expired before dispatch"
                request.save(update_fields=["status", "finished_at", "error", "updated_at"])
                return None
            if request.session.status in {
                ConversationSession.Status.CLOSED,
                ConversationSession.Status.DECLINED,
                ConversationSession.Status.EXPIRED,
                ConversationSession.Status.INTERRUPTED,
                ConversationSession.Status.FAILED,
            } or request.expected_revision != request.session.revision:
                request.status = ConversationTurnRequest.Status.EXPIRED
                request.finished_at = now
                request.error = "session ended or request revision is stale"
                request.save(update_fields=["status", "finished_at", "error", "updated_at"])
                return None
            if get_dispatcher().is_npc_busy(request.speaker_id):
                return None
            request.status = ConversationTurnRequest.Status.RUNNING
            request.attempts += 1
            request.started_at = now
            request.error = ""
            request.save(update_fields=["status", "attempts", "started_at", "error", "updated_at"])
            return request

    def process_request(self, request_id: int, *, client=None):
        request = (
            ConversationTurnRequest.objects.select_related("session", "speaker")
            .filter(id=int(request_id), status=ConversationTurnRequest.Status.RUNNING)
            .first()
        )
        if request is None:
            return None
        session = request.session
        profile = LLMAgentProfile.objects.filter(npc_id=request.speaker_id, active=True).first()
        if profile is None:
            return tools.mark_request_failure(request.id, "LLMNPC profile is inactive or missing")
        try:
            receiver = tools.other_participant(session, request.speaker)
            context = llmstore_tools.assemble_context(
                character=request.speaker,
                location=session.location,
                target=receiver,
                input_text=session.topic,
                command_name="conversation",
                token_budget=_bounded_int("LLMAGENT_CONVERSATION_CONTEXT_TOKEN_BUDGET", 2400, 400, 50000),
                mode="npc_reaction",
                purpose=LLMPurpose.NPC_CONVERSATION,
            )
            context_text = context.text
            if context.prompt_prefix:
                context_text = f"{context.prompt_prefix}\n\n{context_text}".strip()
            prompt = build_prompt(
                request=request,
                session=session,
                speaker=request.speaker,
                receiver=receiver,
                profile=profile,
                context_text=context_text,
            )
            schema_name, schema = self._schema(request)
            llm_client = client or OpenAICompatibleClient()
            purpose = LLMPurpose.NPC_CONVERSATION
            purpose_policy = registry.resolve_policy(purpose)
            resolved_config = registry.resolve(purpose, profile=profile)
            request.metadata = {
                **(request.metadata or {}),
                "llm_resolution": resolved_config.audit_snapshot(),
            }
            request.save(update_fields=["metadata", "updated_at"])

            def run_completion():
                return llm_client.complete_structured_resolved(
                    resolved_config,
                    prompt,
                    system=context.system_prompt
                    or str(
                        getattr(
                            settings,
                            "LLMAGENT_CONVERSATION_SYSTEM_PROMPT",
                            SYSTEM_PROMPT,
                        )
                    ),
                    schema_name=schema_name,
                    schema=schema,
                )

            deferred = get_dispatcher().submit(
                npc_id=request.speaker_id,
                priority=purpose_policy.priority,
                kind="conversation",
                purpose=purpose,
                work_class=purpose_policy.work_class,
                parallel_group=purpose_policy.parallel_group,
                provider_key=resolved_config.endpoint_key,
                deadline_seconds=purpose_policy.queue_deadline_seconds,
                factory=run_completion,
            )
        except Exception as err:
            return tools.mark_request_failure(request.id, str(err))
        deferred.addTimeout(
            purpose_policy.total_deadline_seconds,
            reactor,
        )
        deferred.addCallback(lambda content: self._apply_content(request.id, content))
        deferred.addErrback(lambda failure: tools.mark_request_failure(request.id, failure.getErrorMessage()))
        return deferred

    def _apply_content(self, request_id, content):
        request = ConversationTurnRequest.objects.select_related("session", "speaker").get(id=int(request_id))
        receiver = tools.other_participant(request.session, request.speaker)
        if request.kind == ConversationTurnRequest.Kind.INVITATION:
            decision = parse_invitation(
                content,
                allowed_target_ids={receiver.id},
                max_chars=_bounded_int("LLMAGENT_CONVERSATION_VISIBLE_CHAR_LIMIT", 480, 40, 4000),
            )
            return tools.apply_invitation_result(request.id, decision)
        if request.kind == ConversationTurnRequest.Kind.INVITATION_RESPONSE:
            decision = parse_response(
                content,
                max_chars=_bounded_int("LLMAGENT_CONVERSATION_VISIBLE_CHAR_LIMIT", 480, 40, 4000),
            )
            return tools.apply_response_result(request.id, decision)
        decision = parse_turn(
            content,
            allowed_target_ids={receiver.id},
            max_chars=_bounded_int("LLMAGENT_CONVERSATION_TURN_CHAR_LIMIT", 1200, 40, 8000),
        )
        result = tools.apply_turn_result(request.id, decision)
        if result is not None and hasattr(result, "model_metadata"):
            result.model_metadata = dict(
                (request.metadata or {}).get("llm_resolution") or {}
            )
            result.save(update_fields=["model_metadata"])
        return result

    @staticmethod
    def _schema(request):
        if request.kind == ConversationTurnRequest.Kind.INVITATION:
            return "conversation_invitation", invitation_schema()
        if request.kind == ConversationTurnRequest.Kind.INVITATION_RESPONSE:
            return "conversation_response", response_schema()
        return "conversation_turn", turn_schema()


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


scheduler = ConversationScheduler()
