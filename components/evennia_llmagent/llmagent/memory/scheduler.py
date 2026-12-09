from __future__ import annotations

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from twisted.internet import reactor

from llmagent.client import OpenAICompatibleClient
from llmagent.dispatcher import get_dispatcher
from llmagent.models import LLMAgentProfile, MemoryGenerationRequest
from llmagent.registry import LLMPurpose, registry

from .evidence import collect_evidence, serialize_evidence
from .prompt import SYSTEM_PROMPT, build_prompt
from .protocol import memory_response_schema, parse_memory_response
from .service import mark_generation_failure, save_generation_result


class MemoryScheduler:
    def recover_running(self) -> int:
        return MemoryGenerationRequest.objects.exclude(source="cognition").filter(status=MemoryGenerationRequest.Status.RUNNING).update(
            status=MemoryGenerationRequest.Status.RETRY,
            next_retry_at=timezone.now(),
            started_at=None,
            error="recovered after server restart",
        )

    def pump(self) -> int:
        if not bool(getattr(settings, "LLMAGENT_MEMORY_ENABLED", False)):
            return 0
        maximum = _bounded_int("LLMAGENT_MEMORY_MAX_IN_FLIGHT", 1, 1, 1)
        if MemoryGenerationRequest.objects.exclude(source="cognition").filter(
            status=MemoryGenerationRequest.Status.RUNNING
        ).count() >= maximum:
            return 0
        snapshot = get_dispatcher().snapshot()
        if snapshot["in_flight"] or snapshot["queued"]:
            return 0
        request = self._claim_next()
        if request is None:
            return 0
        self.process_request(request.id)
        return 1

    def _claim_next(self):
        now = timezone.now()
        with transaction.atomic():
            request = (
                MemoryGenerationRequest.objects.select_for_update()
                .exclude(source="cognition")
                .filter(
                    status__in=[
                        MemoryGenerationRequest.Status.PENDING,
                        MemoryGenerationRequest.Status.RETRY,
                    ],
                    next_retry_at__lte=now,
                )
                .order_by("queued_at", "id")
                .first()
            )
            if request is None or get_dispatcher().is_npc_busy(request.npc_id):
                return None
            request.status = MemoryGenerationRequest.Status.RUNNING
            request.attempts += 1
            request.started_at = now
            request.error = ""
            request.save(update_fields=["status", "attempts", "started_at", "error", "updated_at"])
            return request

    def process_request(self, request_id: int, *, client=None):
        request = (
            MemoryGenerationRequest.objects.select_related("npc")
            .exclude(source="cognition")
            .filter(id=int(request_id), status=MemoryGenerationRequest.Status.RUNNING)
            .first()
        )
        if request is None:
            return None
        profile = LLMAgentProfile.objects.filter(npc_id=request.npc_id, active=True).first()
        if profile is None:
            return mark_generation_failure(request.id, "LLMNPC profile is inactive or missing")
        events = collect_evidence(request)
        event_ids = [event.id for event in events]
        try:
            purpose = LLMPurpose.MEMORY_GENERATE
            purpose_policy = registry.resolve_policy(purpose)
            resolved_config = registry.resolve(purpose, profile=profile)
        except Exception as err:
            return mark_generation_failure(request.id, str(err))
        request.evidence_event_ids = event_ids
        request.provider_model = resolved_config.model
        request.metadata = {
            **(request.metadata or {}),
            "llm_resolution": resolved_config.audit_snapshot(),
        }
        request.save(
            update_fields=[
                "evidence_event_ids",
                "provider_model",
                "metadata",
                "updated_at",
            ]
        )
        if not events:
            return save_generation_result(
                request.id,
                {"version": request.schema_version, "episodes": []},
                [],
            )
        maximum = _bounded_int("LLMAGENT_MEMORY_MAX_ENTRIES", 3, 0, 10)
        prompt = build_prompt(request=request, profile=profile, evidence=serialize_evidence(events))
        llm_client = client or OpenAICompatibleClient()
        try:
            def run_completion():
                return llm_client.complete_structured_resolved(
                    resolved_config,
                    prompt,
                    system=SYSTEM_PROMPT,
                    schema_name="llmstore_memory_generation",
                    schema=memory_response_schema(maximum),
                )

            deferred = get_dispatcher().submit(
                npc_id=request.npc_id,
                priority=purpose_policy.priority,
                kind="memory",
                purpose=purpose,
                work_class=purpose_policy.work_class,
                parallel_group=purpose_policy.parallel_group,
                provider_key=resolved_config.endpoint_key,
                deadline_seconds=purpose_policy.queue_deadline_seconds,
                factory=run_completion,
            )
        except Exception as err:
            return mark_generation_failure(request.id, str(err))
        deferred.addTimeout(purpose_policy.total_deadline_seconds, reactor)
        deferred.addCallback(
            lambda content: save_generation_result(
                request.id,
                _parse_memory_content(
                    content,
                    allowed_event_ids=set(event_ids),
                    max_entries=maximum,
                ),
                event_ids,
            )
        )
        deferred.addErrback(lambda failure: mark_generation_failure(request.id, failure.getErrorMessage()))
        return deferred


def _parse_memory_content(content, *, allowed_event_ids, max_entries):
    try:
        return parse_memory_response(
            content,
            allowed_event_ids=allowed_event_ids,
            max_entries=max_entries,
        )
    except Exception as err:
        raise ValueError(
            f"{err}; memory_response_preview={str(content or '')[:1600]!r}"
        ) from err


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


scheduler = MemoryScheduler()
