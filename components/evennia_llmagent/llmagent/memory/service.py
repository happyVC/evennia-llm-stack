from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from llmagent.models import MemoryEvidenceCursor, MemoryGenerationRequest

from .protocol import AUTO_KINDS


class MemoryGenerationError(ValueError):
    pass


def save_generation_result(request_id: int, result: dict, event_ids: list[int]):
    with transaction.atomic():
        request = MemoryGenerationRequest.objects.select_for_update().get(id=request_id)
        if request.source == 'cognition':
            raise MemoryGenerationError('Cognition results must use cognition.service.apply_result')
        if request.status == MemoryGenerationRequest.Status.CANCELLED:
            return request
        if request.status != MemoryGenerationRequest.Status.RUNNING:
            raise MemoryGenerationError(f"request #{request.id} is not running")
        request.result_json = result
        request.evidence_event_ids = list(event_ids)
        request.status = MemoryGenerationRequest.Status.READY
        request.error = ""
        request.save(update_fields=["result_json", "evidence_event_ids", "status", "error", "updated_at"])
    return finalize_request(request_id)


def mark_generation_failure(request_id: int, error: str):
    with transaction.atomic():
        request = MemoryGenerationRequest.objects.select_for_update().get(id=request_id)
        if request.status == MemoryGenerationRequest.Status.CANCELLED:
            return request
        maximum = _bounded_int("LLMAGENT_MEMORY_MAX_ATTEMPTS", 3, 1, 10)
        now = timezone.now()
        if request.attempts >= maximum:
            request.status = MemoryGenerationRequest.Status.FAILED
            request.finished_at = now
        else:
            request.status = MemoryGenerationRequest.Status.RETRY
            delays = (30, 120, 600, 1800)
            delay = delays[min(max(0, request.attempts - 1), len(delays) - 1)]
            request.next_retry_at = now + timedelta(seconds=delay)
        request.error = str(error or "memory generation failed")[:2000]
        request.save(
            update_fields=["status", "next_retry_at", "finished_at", "error", "updated_at"]
        )
        return request


def finalize_request(request_id: int, *, force: bool = False):
    """Commit a READY request exactly once, or route the whole batch to review."""

    with transaction.atomic():
        if MemoryGenerationRequest.objects.filter(pk=request_id, source='cognition').exists():
            raise MemoryGenerationError('Cognition results must use cognition.service.apply_result')
        request = (
            MemoryGenerationRequest.objects.select_for_update()
            .select_related("npc")
            .get(id=request_id)
        )
        if request.status in {
            MemoryGenerationRequest.Status.COMMITTED,
            MemoryGenerationRequest.Status.NOOP,
            MemoryGenerationRequest.Status.CANCELLED,
        }:
            return request
        if request.status not in {MemoryGenerationRequest.Status.READY, MemoryGenerationRequest.Status.REVIEW}:
            return request
        authorized = bool(
            force
            or request.commit_policy == MemoryGenerationRequest.CommitPolicy.IMMEDIATE
            or request.commit_authorized_at
        )
        if not authorized:
            return request
        episodes = list((request.result_json or {}).get("episodes") or [])
        if not episodes:
            _advance_cursor(request)
            request.status = MemoryGenerationRequest.Status.NOOP
            request.finished_at = timezone.now()
            request.error = ""
            request.save(update_fields=["status", "finished_at", "error", "updated_at"])
            return request

        write_mode = str(getattr(settings, "LLMAGENT_MEMORY_WRITE_MODE", "review") or "review").lower()
        confidence_threshold = _bounded_float("LLMAGENT_MEMORY_CONFIDENCE_THRESHOLD", 0.8, 0.0, 1.0)
        auto_safe = all(
            str(item.get("kind") or "") in AUTO_KINDS
            and float(item.get("confidence", 0.0)) >= confidence_threshold
            for item in episodes
        )
        if not force and (write_mode != "auto" or not auto_safe):
            request.status = MemoryGenerationRequest.Status.REVIEW
            request.save(update_fields=["status", "updated_at"])
            return request

        from llmstore.tools import tools as llmstore_tools

        memory_ids = []
        source_namespace = f"llmagent.memory:{request.source}"
        for item in episodes:
            result = llmstore_tools.apply_generated_memory(
                {
                    "entry_type": "memory_event",
                    "body": item["summary"],
                    "kind": item["kind"],
                    "importance": item["importance"],
                    "confidence": item["confidence"],
                    "evidence_ids": item["evidence_event_ids"],
                    "target_id": item.get("target_id"),
                    "location_id": item.get("location_id"),
                    "keys": item.get("keys") or [],
                    "durability": item.get("durability", "temporary"),
                },
                actor=request.npc,
                source_namespace=source_namespace,
                source_ref=request.source_ref,
                request_id=request.id,
            )
            if not result.accepted or result.entry is None:
                raise MemoryGenerationError(result.reason)
            memory_ids.append(result.entry.id)

        summary = llmstore_tools.rebuild_generated_summary(
            actor=request.npc,
            source_namespace=source_namespace,
            interval=7,
        )
        if summary is not None:
            memory_ids.append(summary.id)
        _advance_cursor(request)
        request.committed_memory_ids = memory_ids
        request.status = MemoryGenerationRequest.Status.COMMITTED
        request.finished_at = timezone.now()
        request.error = ""
        request.save(
            update_fields=["committed_memory_ids", "status", "finished_at", "error", "updated_at"]
        )
        return request


def _advance_cursor(request: MemoryGenerationRequest) -> MemoryEvidenceCursor:
    cursor, _created = MemoryEvidenceCursor.objects.select_for_update().get_or_create(
        npc=request.npc,
        stream_key="activity",
        defaults={"last_committed_event_id": 0},
    )
    cursor.last_committed_event_id = max(
        int(cursor.last_committed_event_id or 0), int(request.evidence_end_event_id or 0)
    )
    cursor.save(update_fields=["last_committed_event_id", "updated_at"])
    return cursor


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _bounded_float(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))
