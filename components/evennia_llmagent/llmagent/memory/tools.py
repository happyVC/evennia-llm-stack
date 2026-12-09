from __future__ import annotations

from hashlib import sha256

from django.db import transaction
from django.utils import timezone

from llmagent.models import MemoryEvidenceCursor, MemoryGenerationRequest

from .service import finalize_request


class MemoryToolError(ValueError):
    pass


class MemoryTools:
    """Stable facade for project-specific memory consolidation triggers."""

    def request_generation(
        self,
        *,
        npc,
        source,
        source_ref,
        evidence_until_event_id,
        commit_policy="confirmed",
        metadata=None,
    ) -> MemoryGenerationRequest:
        source = str(source or "").strip()
        source_ref = str(source_ref or "").strip()
        if npc is None or not getattr(npc, "id", None):
            raise MemoryToolError("memory generation requires a persisted NPC")
        if not source or len(source) > 96 or not source_ref or len(source_ref) > 160:
            raise MemoryToolError("memory generation requires bounded source and source_ref values")
        if commit_policy not in {choice[0] for choice in MemoryGenerationRequest.CommitPolicy.choices}:
            raise MemoryToolError(f"unsupported memory commit policy: {commit_policy}")
        try:
            evidence_end = max(0, int(evidence_until_event_id))
        except (TypeError, ValueError):
            raise MemoryToolError("evidence_until_event_id must be an integer") from None
        with transaction.atomic():
            existing = (
                MemoryGenerationRequest.objects.select_for_update()
                .filter(npc=npc, source=source, source_ref=source_ref)
                .first()
            )
            if existing:
                return existing
            cursor, _created = MemoryEvidenceCursor.objects.select_for_update().get_or_create(
                npc=npc,
                stream_key="activity",
                defaults={"last_committed_event_id": 0},
            )
            raw_key = f"{npc.id}:{source}:{source_ref}"
            return MemoryGenerationRequest.objects.create(
                npc=npc,
                source=source,
                source_ref=source_ref,
                commit_policy=commit_policy,
                commit_authorized_at=(
                    timezone.now()
                    if commit_policy == MemoryGenerationRequest.CommitPolicy.IMMEDIATE
                    else None
                ),
                evidence_start_event_id=max(1, int(cursor.last_committed_event_id or 0) + 1),
                evidence_end_event_id=evidence_end,
                dedupe_key=sha256(raw_key.encode("utf-8")).hexdigest(),
                metadata=dict(metadata or {}),
            )

    def confirm_generation(self, *, source, source_ref) -> MemoryGenerationRequest:
        request = self._find(source, source_ref)
        with transaction.atomic():
            request = MemoryGenerationRequest.objects.select_for_update().get(id=request.id)
            if request.status == MemoryGenerationRequest.Status.CANCELLED:
                return request
            if request.commit_authorized_at is None:
                request.commit_authorized_at = timezone.now()
                request.save(update_fields=["commit_authorized_at", "updated_at"])
        return finalize_request(request.id)

    def cancel_generation(self, *, source, source_ref, reason="") -> MemoryGenerationRequest:
        request = self._find(source, source_ref)
        with transaction.atomic():
            request = MemoryGenerationRequest.objects.select_for_update().get(id=request.id)
            if request.status not in {
                MemoryGenerationRequest.Status.COMMITTED,
                MemoryGenerationRequest.Status.NOOP,
            }:
                request.status = MemoryGenerationRequest.Status.CANCELLED
                request.finished_at = timezone.now()
                request.error = str(reason or "cancelled")[:2000]
                request.save(update_fields=["status", "finished_at", "error", "updated_at"])
        return request

    def get_request(self, *, source, source_ref) -> MemoryGenerationRequest:
        return self._find(source, source_ref)

    def commit_request(self, request_id: int) -> MemoryGenerationRequest:
        return finalize_request(int(request_id), force=True)

    def reject_request(self, request_id: int, *, reason="rejected by Builder") -> MemoryGenerationRequest:
        with transaction.atomic():
            request = (
                MemoryGenerationRequest.objects.select_for_update()
                .filter(id=int(request_id))
                .first()
            )
            if not request:
                raise MemoryToolError(f"no memory request #{request_id}")
            if request.status not in {
                MemoryGenerationRequest.Status.COMMITTED,
                MemoryGenerationRequest.Status.NOOP,
            }:
                request.status = MemoryGenerationRequest.Status.CANCELLED
                request.finished_at = timezone.now()
                request.error = str(reason or "rejected by Builder")[:2000]
                request.save(update_fields=["status", "finished_at", "error", "updated_at"])
            return request

    def retry_request(self, request_id: int) -> MemoryGenerationRequest:
        with transaction.atomic():
            request = MemoryGenerationRequest.objects.select_for_update().filter(id=int(request_id)).first()
            if not request:
                raise MemoryToolError(f"no memory request #{request_id}")
            if request.status not in {
                MemoryGenerationRequest.Status.FAILED,
                MemoryGenerationRequest.Status.RETRY,
            }:
                raise MemoryToolError("only failed or retrying memory requests can be retried")
            request.status = MemoryGenerationRequest.Status.PENDING
            request.next_retry_at = timezone.now()
            request.error = ""
            request.finished_at = None
            request.save(
                update_fields=["status", "next_retry_at", "error", "finished_at", "updated_at"]
            )
            return request

    def _find(self, source, source_ref) -> MemoryGenerationRequest:
        requests = list(MemoryGenerationRequest.objects.filter(
            source=str(source or "").strip(), source_ref=str(source_ref or "").strip()
        ).order_by("id")[:2])
        if not requests:
            raise MemoryToolError(f"no memory request for {source}:{source_ref}")
        if len(requests) > 1:
            raise MemoryToolError(
                f"ambiguous memory request for {source}:{source_ref}; use a globally unique source_ref"
            )
        return requests[0]


tools = MemoryTools()
