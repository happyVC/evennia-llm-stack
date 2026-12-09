from __future__ import annotations

from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from twisted.internet import defer, reactor

from llmagent.dispatcher import get_dispatcher
from llmagent.models import (
    MemoryEpoch,
    MemoryRecallTrace,
    MemoryRetainOperation,
    MemorySpace,
)

from .backend import get_backend
from .types import MemoryEpisode, MemoryQuery, RecallResult


class EdgeMemoryScheduler:
    """Bounded sidecar scheduler; gameplay work always outranks retain."""

    def recover_running(self) -> int:
        now = timezone.now()
        retain = MemoryRetainOperation.objects.filter(
            status=MemoryRetainOperation.Status.RUNNING
        ).update(
            status=MemoryRetainOperation.Status.RETRY,
            due_at=now,
            started_at=None,
            error="Recovered after server restart; operation UUID remains stable",
        )
        recall = MemoryRecallTrace.objects.filter(
            status=MemoryRecallTrace.Status.RUNNING
        ).update(
            status=MemoryRecallTrace.Status.PENDING,
            due_at=now,
            started_at=None,
            error="Recovered after server restart",
        )
        return retain + recall

    def pump(self) -> int:
        if not bool(getattr(settings, "LLMAGENT_EDGE_MEMORY_ENABLED", False)):
            return 0
        started = 0
        recall_limit = _bounded_int(
            "LLMAGENT_EDGE_MEMORY_MAX_RECALL_IN_FLIGHT", 2, 1, 8
        )
        recall_running = MemoryRecallTrace.objects.filter(
            status=MemoryRecallTrace.Status.RUNNING
        ).count()
        while recall_running + started < recall_limit:
            trace = self._claim_recall()
            if trace is None:
                break
            self.process_recall(trace.id)
            started += 1

        # Retain is sleep/low-load work. It never competes with Stack LLM work.
        dispatcher = get_dispatcher().snapshot()
        if dispatcher["in_flight"] or dispatcher["queued"]:
            return started
        retain_limit = _bounded_int(
            "LLMAGENT_EDGE_MEMORY_MAX_RETAIN_IN_FLIGHT", 1, 1, 4
        )
        retain_running = MemoryRetainOperation.objects.filter(
            status=MemoryRetainOperation.Status.RUNNING
        ).count()
        if retain_running < retain_limit:
            operation = self._claim_retain()
            if operation is not None:
                self.process_retain(operation.id)
                started += 1
        return started

    def _claim_recall(self):
        now = timezone.now()
        with transaction.atomic():
            trace = (
                MemoryRecallTrace.objects.select_for_update()
                .select_related("space__epoch", "npc")
                .filter(
                    status=MemoryRecallTrace.Status.PENDING,
                    due_at__lte=now,
                )
                .order_by("due_at", "id")
                .first()
            )
            if trace is None:
                return None
            if not self._space_is_current(trace.space):
                trace.status = MemoryRecallTrace.Status.STALE
                trace.finished_at = now
                trace.error = "Recall belongs to a sealed or non-current Epoch"
                trace.save(
                    update_fields=[
                        "status",
                        "finished_at",
                        "error",
                        "updated_at",
                    ]
                )
                return None
            trace.status = MemoryRecallTrace.Status.RUNNING
            trace.attempts += 1
            trace.started_at = now
            trace.error = ""
            trace.save(
                update_fields=[
                    "status",
                    "attempts",
                    "started_at",
                    "error",
                    "updated_at",
                ]
            )
            return trace

    def process_recall(self, trace_id: int, *, backend=None):
        trace = (
            MemoryRecallTrace.objects.select_related("space__epoch", "npc")
            .filter(
                id=int(trace_id),
                status=MemoryRecallTrace.Status.RUNNING,
            )
            .first()
        )
        if trace is None:
            return None
        backend = backend or get_backend(trace.space.backend)
        query = MemoryQuery(
            text=trace.query_preview,
            query_timestamp=trace.query_timestamp,
            memory_types=tuple(
                getattr(
                    settings,
                    "LLMAGENT_HINDSIGHT_RECALL_TYPES",
                    ("world", "experience", "observation"),
                )
            ),
            budget=str(
                getattr(
                    settings,
                    "LLMAGENT_HINDSIGHT_RECALL_BUDGET",
                    "low",
                )
            ),
            max_tokens=trace.max_tokens,
            top_k=trace.top_k,
            tags=("visibility:private",),
        )
        started = timezone.now()
        try:
            pending = backend.recall(trace.space, query)
            if not isinstance(pending, defer.Deferred):
                pending = defer.succeed(pending)
            pending.addTimeout(
                _bounded_float(
                    "LLMAGENT_HINDSIGHT_RECALL_TIMEOUT", 2.0, 0.1, 30.0
                ),
                reactor,
            )
            pending.addCallback(
                lambda result: self._finish_recall(
                    trace.id,
                    result,
                    started=started,
                )
            )
            pending.addErrback(
                lambda failure: self._fail_recall(
                    trace.id,
                    failure,
                    started=started,
                )
            )
            return pending
        except Exception as err:
            return self._fail_recall(trace.id, err, started=started)

    def _finish_recall(self, trace_id, result, *, started):
        if not isinstance(result, RecallResult):
            return self._fail_recall(
                trace_id,
                ValueError("Memory backend returned an invalid RecallResult"),
                started=started,
            )
        now = timezone.now()
        with transaction.atomic():
            trace = (
                MemoryRecallTrace.objects.select_for_update()
                .select_related("space__epoch")
                .get(id=trace_id)
            )
            if trace.status != MemoryRecallTrace.Status.RUNNING:
                return trace
            if not self._space_is_current(trace.space):
                trace.status = MemoryRecallTrace.Status.STALE
                trace.finished_at = now
                trace.error = "Epoch changed before recall callback"
            else:
                context, refs = _render_context(
                    result,
                    max_tokens=trace.max_tokens,
                    top_k=trace.top_k,
                )
                trace.context_text = context
                trace.result_refs = refs
                trace.result_count = len(result.hits)
                trace.backend_trace = dict(result.trace or {})
                trace.latency_ms = _elapsed_ms(started, now)
                trace.status = (
                    MemoryRecallTrace.Status.SUCCEEDED
                    if context
                    else MemoryRecallTrace.Status.EMPTY
                )
                trace.error = ""
                trace.finished_at = now
                trace.expires_at = now + timedelta(
                    seconds=_bounded_int(
                        "LLMAGENT_EDGE_MEMORY_RECALL_CACHE_SECONDS",
                        300,
                        1,
                        86400,
                    )
                )
            trace.save(
                update_fields=[
                    "status",
                    "context_text",
                    "result_refs",
                    "result_count",
                    "backend_trace",
                    "latency_ms",
                    "error",
                    "finished_at",
                    "expires_at",
                    "updated_at",
                ]
            )
            return trace

    def _fail_recall(self, trace_id, failure, *, started):
        now = timezone.now()
        message = _failure_message(failure)
        timed_out = "timeout" in message.lower()
        with transaction.atomic():
            trace = MemoryRecallTrace.objects.select_for_update().get(id=trace_id)
            if trace.status != MemoryRecallTrace.Status.RUNNING:
                return trace
            trace.status = (
                MemoryRecallTrace.Status.TIMED_OUT
                if timed_out
                else MemoryRecallTrace.Status.FAILED
            )
            trace.context_text = ""
            trace.result_refs = []
            trace.result_count = 0
            trace.latency_ms = _elapsed_ms(started, now)
            trace.error = message[:2000]
            trace.finished_at = now
            trace.expires_at = now + timedelta(
                seconds=_bounded_int(
                    "LLMAGENT_EDGE_MEMORY_FAILURE_CACHE_SECONDS",
                    15,
                    1,
                    3600,
                )
            )
            trace.save(
                update_fields=[
                    "status",
                    "context_text",
                    "result_refs",
                    "result_count",
                    "latency_ms",
                    "error",
                    "finished_at",
                    "expires_at",
                    "updated_at",
                ]
            )
            return trace

    def _claim_retain(self):
        now = timezone.now()
        with transaction.atomic():
            operation = (
                MemoryRetainOperation.objects.select_for_update()
                .select_related("space__epoch", "npc")
                .filter(
                    status__in=[
                        MemoryRetainOperation.Status.PENDING,
                        MemoryRetainOperation.Status.RETRY,
                        MemoryRetainOperation.Status.WAITING,
                    ],
                    due_at__lte=now,
                )
                .order_by("due_at", "id")
                .first()
            )
            if operation is None:
                return None
            if not self._space_is_current(operation.space):
                operation.status = MemoryRetainOperation.Status.STALE
                operation.finished_at = now
                operation.error = "Retain belongs to a sealed or non-current Epoch"
                operation.save(
                    update_fields=[
                        "status",
                        "finished_at",
                        "error",
                        "updated_at",
                    ]
                )
                return None
            previous_status = operation.status
            operation.status = MemoryRetainOperation.Status.RUNNING
            operation.attempts += 1
            operation.started_at = now
            operation.error = ""
            operation.backend_status = (
                "polling" if previous_status == MemoryRetainOperation.Status.WAITING else "submitting"
            )
            operation.save(
                update_fields=[
                    "status",
                    "attempts",
                    "started_at",
                    "error",
                    "backend_status",
                    "updated_at",
                ]
            )
            operation._edge_previous_status = previous_status
            return operation

    def process_retain(self, operation_id: int, *, backend=None):
        operation = (
            MemoryRetainOperation.objects.select_related("space__epoch", "npc")
            .filter(
                id=int(operation_id),
                status=MemoryRetainOperation.Status.RUNNING,
            )
            .first()
        )
        if operation is None:
            return None
        backend = backend or get_backend(operation.space.backend)
        previous = getattr(operation, "_edge_previous_status", None)
        polling = bool(
            operation.external_operation_id
            and operation.backend_status == "polling"
        ) or previous == MemoryRetainOperation.Status.WAITING
        try:
            if polling:
                pending = backend.operation(
                    operation.space,
                    operation.external_operation_id,
                )
            else:
                episode = _episode_from_payload(operation.payload)
                pending = backend.retain(
                    operation.space,
                    episode,
                    operation_id=str(operation.operation_uuid),
                )
            if not isinstance(pending, defer.Deferred):
                pending = defer.succeed(pending)
            pending.addTimeout(
                _bounded_float(
                    "LLMAGENT_HINDSIGHT_RETAIN_TIMEOUT", 10.0, 0.1, 120.0
                ),
                reactor,
            )
            if polling:
                pending.addCallback(
                    lambda result: self._finish_retain_poll(operation.id, result)
                )
            else:
                pending.addCallback(
                    lambda result: self._finish_retain_submit(operation.id, result)
                )
            pending.addErrback(
                lambda failure: self._retry_retain(operation.id, failure)
            )
            return pending
        except Exception as err:
            return self._retry_retain(operation.id, err)

    def _finish_retain_submit(self, operation_id, receipt):
        now = timezone.now()
        with transaction.atomic():
            operation = (
                MemoryRetainOperation.objects.select_for_update()
                .select_related("space__epoch")
                .get(id=operation_id)
            )
            if operation.status != MemoryRetainOperation.Status.RUNNING:
                return operation
            if not self._space_is_current(operation.space):
                operation.status = MemoryRetainOperation.Status.STALE
                operation.error = "Epoch changed before retain callback"
                operation.finished_at = now
            else:
                status = str(getattr(receipt, "status", "") or "").lower()
                operation.external_operation_id = str(
                    getattr(receipt, "external_operation_id", "")
                    or operation.operation_uuid
                )
                operation.backend_status = status or "accepted"
                operation.backend_trace = dict(
                    getattr(receipt, "trace", {}) or {}
                )
                if status in {"complete", "completed", "succeeded", "success", "done"}:
                    operation.status = MemoryRetainOperation.Status.COMMITTED
                    operation.finished_at = now
                elif bool(
                    getattr(settings, "LLMAGENT_HINDSIGHT_RETAIN_ASYNC", True)
                ):
                    operation.status = MemoryRetainOperation.Status.WAITING
                    operation.due_at = now + timedelta(
                        seconds=_bounded_int(
                            "LLMAGENT_HINDSIGHT_OPERATION_POLL_SECONDS",
                            2,
                            1,
                            300,
                        )
                    )
                else:
                    operation.status = MemoryRetainOperation.Status.COMMITTED
                    operation.finished_at = now
                operation.error = ""
            operation.save(
                update_fields=[
                    "status",
                    "external_operation_id",
                    "backend_status",
                    "backend_trace",
                    "due_at",
                    "error",
                    "finished_at",
                    "updated_at",
                ]
            )
            return operation

    def _finish_retain_poll(self, operation_id, payload):
        now = timezone.now()
        if not isinstance(payload, dict):
            return self._retry_retain(
                operation_id,
                ValueError("Hindsight operation response must be a JSON object"),
            )
        status = str(
            payload.get("status")
            or payload.get("state")
            or "pending"
        ).lower()
        with transaction.atomic():
            operation = (
                MemoryRetainOperation.objects.select_for_update()
                .select_related("space__epoch")
                .get(id=operation_id)
            )
            if operation.status != MemoryRetainOperation.Status.RUNNING:
                return operation
            if not self._space_is_current(operation.space):
                operation.status = MemoryRetainOperation.Status.STALE
                operation.error = "Epoch changed before operation poll callback"
                operation.finished_at = now
            elif status in {"complete", "completed", "succeeded", "success", "done"}:
                operation.status = MemoryRetainOperation.Status.COMMITTED
                operation.error = ""
                operation.finished_at = now
            elif status in {"failed", "error", "cancelled", "canceled"}:
                operation.status = MemoryRetainOperation.Status.FAILED
                operation.error = str(
                    payload.get("error") or payload.get("message") or status
                )[:2000]
                operation.finished_at = now
            else:
                operation.status = MemoryRetainOperation.Status.WAITING
                operation.error = ""
                operation.due_at = now + timedelta(
                    seconds=_bounded_int(
                        "LLMAGENT_HINDSIGHT_OPERATION_POLL_SECONDS",
                        2,
                        1,
                        300,
                    )
                )
            operation.backend_status = status
            operation.backend_trace = _trace(payload)
            operation.save(
                update_fields=[
                    "status",
                    "backend_status",
                    "backend_trace",
                    "due_at",
                    "error",
                    "finished_at",
                    "updated_at",
                ]
            )
            return operation

    def _retry_retain(self, operation_id, failure):
        now = timezone.now()
        message = _failure_message(failure)
        maximum = _bounded_int(
            "LLMAGENT_EDGE_MEMORY_MAX_RETAIN_ATTEMPTS", 5, 1, 20
        )
        with transaction.atomic():
            operation = MemoryRetainOperation.objects.select_for_update().get(
                id=operation_id
            )
            if operation.status != MemoryRetainOperation.Status.RUNNING:
                return operation
            if operation.attempts >= maximum:
                operation.status = MemoryRetainOperation.Status.FAILED
                operation.finished_at = now
            else:
                operation.status = MemoryRetainOperation.Status.RETRY
                delay = (2, 10, 30, 120, 600)[
                    min(max(0, operation.attempts - 1), 4)
                ]
                operation.due_at = now + timedelta(seconds=delay)
            operation.error = message[:2000]
            operation.backend_status = "transport_error"
            operation.save(
                update_fields=[
                    "status",
                    "due_at",
                    "finished_at",
                    "error",
                    "backend_status",
                    "updated_at",
                ]
            )
            return operation

    @staticmethod
    def _space_is_current(space) -> bool:
        if not (
            space.status == MemorySpace.Status.ACTIVE
            and space.epoch.status == MemoryEpoch.Status.ACTIVE
            and MemoryEpoch.objects.filter(
                id=space.epoch_id,
                game_uid=space.epoch.game_uid,
                status=MemoryEpoch.Status.ACTIVE,
            ).exists()
        ):
            return False
        try:
            from .facade import facade

            return facade.ensure_active_epoch(
                game_uid=space.epoch.game_uid
            ).id == space.epoch_id
        except Exception:
            # A missing, invalid, or mismatched external Epoch guard is a
            # fail-closed condition for both queued Recall and Retain work.
            return False


def _episode_from_payload(payload):
    occurred_at = datetime.fromisoformat(
        str(payload["occurred_at"]).replace("Z", "+00:00")
    )
    return MemoryEpisode(
        document_id=str(payload["document_id"]),
        text=str(payload["text"]),
        occurred_at=occurred_at,
        evidence_refs=tuple(payload.get("evidence_refs") or ()),
        tags=tuple(payload.get("tags") or ()),
        metadata=dict(payload.get("metadata") or {}),
    )


def _render_context(result: RecallResult, *, max_tokens, top_k):
    remaining = max(400, int(max_tokens) * 4)
    lines = [
        "Long-term memory evidence (private to this NPC; may be incomplete or mistaken):"
    ]
    refs = []
    for hit in result.hits[: int(top_k)]:
        prefix = (
            f"- [{hit.memory_type}; memory={hit.external_memory_id}; "
            f"evidence={','.join(hit.evidence_refs) or 'unlinked'}] "
        )
        text = " ".join(str(hit.text or "").split())
        piece = (prefix + text)[:remaining]
        if len(piece) <= len(prefix):
            break
        lines.append(piece)
        refs.append(
            {
                "memory_id": hit.external_memory_id,
                "memory_type": hit.memory_type,
                "evidence_refs": list(hit.evidence_refs),
                "score": hit.score,
            }
        )
        remaining -= len(piece)
        if remaining < 100:
            break
    return ("\n".join(lines) if refs else ""), refs


def _trace(payload):
    trace = payload.get("trace")
    if isinstance(trace, dict):
        return trace
    return {
        key: payload[key]
        for key in ("operation_id", "status", "duration_ms")
        if key in payload
    }


def _failure_message(value):
    if hasattr(value, "getErrorMessage"):
        return str(value.getErrorMessage() or "edge-memory request failed")
    return str(value or "edge-memory request failed")


def _elapsed_ms(started, finished):
    return max(0, int((finished - started).total_seconds() * 1000))


def _bounded_int(name, default, minimum, maximum):
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _bounded_float(name, default, minimum, maximum):
    try:
        value = float(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


scheduler = EdgeMemoryScheduler()
