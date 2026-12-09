"""Small durable scheduler layered above the existing bounded LLM dispatcher."""

from __future__ import annotations

from time import monotonic

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from twisted.internet import defer, reactor

from ..dispatcher import get_dispatcher
from ..models import LLMAgentProfile, RPDecisionLog, RPWakeRequest
from ..registry import LLMPurpose, registry
from ..tools import ReactionResult, tools as llmagent_tools
from .wake import tools as wake_tools


class RPWakeScheduler:
    """Claims persistent wake rows, while the dispatcher remains the HTTP concurrency owner."""

    def expire_due(self) -> int:
        now = timezone.now()
        with transaction.atomic():
            request_ids = list(
                RPWakeRequest.objects.select_for_update()
                .filter(
                    status=RPWakeRequest.Status.PENDING,
                    expires_real_at__isnull=False,
                    expires_real_at__lte=now,
                )
                .values_list("id", flat=True)
            )
            if not request_ids:
                return 0
            count = RPWakeRequest.objects.filter(id__in=request_ids).update(
                status=RPWakeRequest.Status.EXPIRED,
                finished_at=now,
                error="wake expired before dispatch",
            )
        for request_id in request_ids:
            wake_tools.settle(request_id, ReactionResult(False, "LLMNPC wake expired before dispatch."))
        return count

    def recover_running(self) -> int:
        """After a server restart no in-memory dispatcher job exists, so requeue safely."""

        now = timezone.now()
        return RPWakeRequest.objects.filter(status=RPWakeRequest.Status.RUNNING).update(
            status=RPWakeRequest.Status.PENDING,
            due_real_at=now,
            started_at=None,
            error="recovered after server restart",
        )

    def pump(self) -> int:
        self.expire_due()
        try:
            limit = max(1, int(getattr(settings, "RP_SCHEDULER_MAX_STARTS_PER_PUMP", 2)))
        except (TypeError, ValueError):
            limit = 2
        started = 0
        for _ in range(limit):
            request = self._claim_next()
            if request is None:
                break
            self._start(request)
            started += 1
        return started

    def _claim_next(self):
        now = timezone.now()
        with transaction.atomic():
            candidates = list(
                RPWakeRequest.objects.select_for_update()
                .filter(status=RPWakeRequest.Status.PENDING, due_real_at__lte=now)
                .order_by("-priority", "due_real_at", "queued_at")[:16]
            )
            for request in candidates:
                if request.expires_real_at and request.expires_real_at <= now:
                    request.status = RPWakeRequest.Status.EXPIRED
                    request.finished_at = now
                    request.error = "wake expired before dispatch"
                    request.save(update_fields=["status", "finished_at", "error"])
                    continue
                if get_dispatcher().is_npc_busy(request.npc_id):
                    continue
                request.status = RPWakeRequest.Status.RUNNING
                request.attempts += 1
                request.started_at = now
                request.save(update_fields=["status", "attempts", "started_at"])
                return request
        return None

    def _start(self, request) -> None:
        profile = LLMAgentProfile.objects.filter(npc_id=request.npc_id, active=True).select_related("npc").first()
        if not profile:
            self._finish(request.id, ReactionResult(False, "LLMNPC profile is inactive."))
            return
        npc = profile.npc
        actor = request.actor
        purpose = (
            LLMPurpose.NPC_REFLECTION
            if request.kind == RPWakeRequest.Kind.REFLECTION
            else LLMPurpose.NPC_DIRECT
            if request.kind == RPWakeRequest.Kind.DIRECT
            else LLMPurpose.NPC_EVENT
        )
        try:
            purpose_policy = registry.resolve_policy(purpose)
            resolved_config = registry.resolve(
                purpose,
                profile=profile,
            )
        except Exception as err:
            self._finish(
                request.id,
                ReactionResult(False, "LLMNPC model route is unavailable."),
                error=str(err),
            )
            return
        repair_config = registry.resolve(LLMPurpose.DECISION_REPAIR, profile=profile)
        runtime = {
            "provider_model": resolved_config.model,
            "max_tokens": resolved_config.max_tokens,
            "formatter_model": repair_config.model,
            "model_resolution": resolved_config.audit_snapshot(),
        }
        request.metadata = {**(request.metadata or {}), "runtime": runtime}
        request.save(update_fields=["metadata"])
        snapshot = llmagent_tools._capture_scene(npc=npc, actor=actor)
        snapshot = snapshot.__class__(
            npc_id=snapshot.npc_id,
            actor_id=snapshot.actor_id,
            location_id=request.scene_location_id,
            actor_location_id=snapshot.actor_location_id,
            roleplay_revision=request.context_revision,
        )
        envelope = llmagent_tools.build_prompt_envelope(
            profile=profile,
            npc=npc,
            actor=actor,
            text=request.input_text,
            event_type=str((request.metadata or {}).get("event_type", request.kind)),
        )
        started_at = monotonic()
        try:
            response = get_dispatcher().submit(
                npc_id=npc.id,
                priority=purpose_policy.priority,
                purpose=purpose,
                work_class=purpose_policy.work_class,
                parallel_group=purpose_policy.parallel_group,
                provider_key=resolved_config.endpoint_key,
                deadline_seconds=purpose_policy.queue_deadline_seconds,
                factory=lambda: llmagent_tools._run_reaction(
                    profile=profile,
                    prompt=envelope.prompt,
                    system_prompt=envelope.system_prompt,
                    snapshot=snapshot,
                    actor=actor,
                    client=wake_tools.client_for(request.id),
                    resolved_config=resolved_config,
                ),
            )
        except Exception as err:
            self._finish(request.id, ReactionResult(False, f"LLMNPC dispatch rejected: {err}"), error=str(err), started_at=started_at)
            return
        response.addTimeout(purpose_policy.total_deadline_seconds, reactor)
        response.addCallback(lambda result: self._finish(request.id, result, started_at=started_at))
        response.addErrback(lambda failure: self._failure(request.id, failure, started_at))

    def _finish(self, request_id: int, result, *, error: str = "", started_at: float | None = None):
        now = timezone.now()
        request = RPWakeRequest.objects.select_related("npc").filter(id=request_id).first()
        if not request:
            return result
        ok = isinstance(result, ReactionResult) and result.ok
        message = getattr(result, "message", "LLMNPC request failed.")
        stale = "discarded because the scene changed" in message or "revision" in message.lower()
        request.status = RPWakeRequest.Status.SUCCEEDED if ok else RPWakeRequest.Status.FAILED
        request.finished_at = now
        request.error = error or ("" if ok else message)
        request.save(update_fields=["status", "finished_at", "error"])
        decision = getattr(result, "decision", None)
        runtime = (request.metadata or {}).get("runtime") or {}
        RPDecisionLog.objects.create(
            request=request,
            npc_id=request.npc_id,
            status="succeeded" if ok else "failed",
            parsed={
                "intent": getattr(decision, "intent", ""),
                "reason": getattr(decision, "reason", ""),
                "resolution_stage": getattr(decision, "resolution_stage", ""),
                "provider_model": runtime.get("provider_model", ""),
                "max_tokens": runtime.get("max_tokens"),
                "formatter_model": runtime.get("formatter_model", ""),
            },
            applied={"message": message[:500]},
            model_metadata=dict(runtime.get("model_resolution") or {}),
            stale=stale,
            error=request.error[:1000],
            queue_seconds=max(0.0, (request.started_at - request.queued_at).total_seconds()) if request.started_at else 0.0,
            total_seconds=max(0.0, monotonic() - started_at) if started_at is not None else 0.0,
        )
        wake_tools.settle(request_id, result)
        self.pump()
        return result

    def _failure(self, request_id: int, failure, started_at: float):
        result = ReactionResult(False, "LLMNPC request failed.")
        self._finish(request_id, result, error=failure.getErrorMessage(), started_at=started_at)
        wake_tools.fail(request_id, failure)
        return None


scheduler = RPWakeScheduler()
