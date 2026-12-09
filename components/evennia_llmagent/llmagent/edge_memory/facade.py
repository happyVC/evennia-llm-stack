from __future__ import annotations

import json
import os
import re
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from activity.models import ActivityEvent
from llmagent.models import (
    MemoryEpoch,
    MemoryEvidenceClaim,
    MemoryRecallTrace,
    MemoryRetainOperation,
    MemorySpace,
    RPObservationReceipt,
)

from .backend import get_backend
from .types import MemoryAddress, MemoryQuery


class EdgeMemoryError(ValueError):
    pass


class EdgeMemoryPermissionError(EdgeMemoryError):
    pass


class EdgeMemoryRollbackError(EdgeMemoryError):
    """Raised when the database Epoch disagrees with the external guard."""


class EdgeMemoryFacade:
    """Stable host API for isolated, durable edge-memory operations."""

    owner_attribute = "llm_memory_owner_uid"

    def game_uid(self) -> str:
        value = str(
            getattr(settings, "LLMAGENT_MEMORY_GAME_UID", "") or ""
        ).strip().lower()
        if not value or len(value) > 96:
            raise EdgeMemoryError(
                "LLMAGENT_MEMORY_GAME_UID must be a stable non-empty value of at most 96 characters"
            )
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", value):
            raise EdgeMemoryError(
                "LLMAGENT_MEMORY_GAME_UID must use lowercase letters, numbers, dots, underscores, or hyphens"
            )
        return value

    def ensure_active_epoch(self, *, game_uid: str | None = None) -> MemoryEpoch:
        game_uid = str(game_uid or self.game_uid()).strip().lower()
        created = False
        with transaction.atomic():
            epoch = (
                MemoryEpoch.objects.select_for_update()
                .filter(game_uid=game_uid, status=MemoryEpoch.Status.ACTIVE)
                .first()
            )
            if epoch is None:
                epoch = MemoryEpoch.objects.create(
                    game_uid=game_uid,
                    status=MemoryEpoch.Status.ACTIVE,
                    reset_reason="initial_world",
                    inherit_policy=MemoryEpoch.InheritPolicy.FRESH,
                )
                created = True
        self._assert_epoch_guard(epoch, initialize_if_missing=created)
        return epoch

    def rotate_epoch(
        self,
        *,
        reason: str,
        parent: MemoryEpoch | None = None,
        inherit_policy: str = MemoryEpoch.InheritPolicy.FRESH,
        metadata: dict | None = None,
    ) -> MemoryEpoch:
        reason = str(reason or "").strip()[:320]
        if not reason:
            raise EdgeMemoryError("Epoch rotation requires a reason")
        allowed = {value for value, _label in MemoryEpoch.InheritPolicy.choices}
        if inherit_policy not in allowed:
            raise EdgeMemoryError(f"Unsupported inheritance policy: {inherit_policy}")
        game_uid = self.game_uid()
        now = timezone.now()
        with transaction.atomic():
            current = (
                MemoryEpoch.objects.select_for_update()
                .filter(game_uid=game_uid, status=MemoryEpoch.Status.ACTIVE)
                .first()
            )
            if parent is not None and parent.game_uid != game_uid:
                raise EdgeMemoryError("Parent Epoch belongs to another game")
            if parent is None:
                parent = current
            if current is not None:
                current.status = MemoryEpoch.Status.SEALED
                current.sealed_at = now
                current.save(
                    update_fields=["status", "sealed_at", "updated_at"]
                )
                current.spaces.filter(status=MemorySpace.Status.ACTIVE).update(
                    status=MemorySpace.Status.SEALED,
                    sealed_at=now,
                )
                MemoryRetainOperation.objects.filter(
                    space__epoch=current,
                    status__in=[
                        MemoryRetainOperation.Status.PENDING,
                        MemoryRetainOperation.Status.RUNNING,
                        MemoryRetainOperation.Status.WAITING,
                        MemoryRetainOperation.Status.RETRY,
                    ],
                ).update(
                    status=MemoryRetainOperation.Status.STALE,
                    finished_at=now,
                    error="Epoch sealed before retain completed",
                )
                MemoryRecallTrace.objects.filter(
                    space__epoch=current,
                    status__in=[
                        MemoryRecallTrace.Status.PENDING,
                        MemoryRecallTrace.Status.RUNNING,
                    ],
                ).update(
                    status=MemoryRecallTrace.Status.STALE,
                    finished_at=now,
                    error="Epoch sealed before recall completed",
                )
            epoch = MemoryEpoch.objects.create(
                game_uid=game_uid,
                parent=parent,
                status=MemoryEpoch.Status.ACTIVE,
                reset_reason=reason,
                inherit_policy=inherit_policy,
                metadata=dict(metadata or {}),
            )
        self._write_epoch_guard(epoch)
        return epoch

    def branch_epoch(
        self,
        *,
        parent_epoch,
        reason: str,
        inherit_policy: str = MemoryEpoch.InheritPolicy.FRESH,
        metadata: dict | None = None,
    ) -> MemoryEpoch:
        if not isinstance(parent_epoch, MemoryEpoch):
            try:
                parent_epoch = MemoryEpoch.objects.get(epoch_uid=UUID(str(parent_epoch)))
            except (ValueError, MemoryEpoch.DoesNotExist):
                raise EdgeMemoryError("Unknown parent Epoch") from None
        return self.rotate_epoch(
            reason=reason,
            parent=parent_epoch,
            inherit_policy=inherit_policy,
            metadata={
                **dict(metadata or {}),
                "branch": True,
                "parent_epoch_uid": str(parent_epoch.epoch_uid),
            },
        )

    def epoch_guard_status(self, *, epoch: MemoryEpoch | None = None) -> dict:
        """Return a non-throwing comparison of DB state and the external guard."""

        path = self._epoch_guard_path()
        if path is None:
            return {
                "status": "disabled",
                "configured": False,
                "matches": None,
                "path": "",
            }
        epoch = epoch or (
            MemoryEpoch.objects.filter(
                game_uid=self.game_uid(),
                status=MemoryEpoch.Status.ACTIVE,
            )
            .order_by("-id")
            .first()
        )
        base = {
            "configured": True,
            "path": str(path),
            "database_epoch_uid": str(epoch.epoch_uid) if epoch else "",
        }
        if not path.exists():
            return {**base, "status": "missing", "matches": False}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as err:
            return {
                **base,
                "status": "invalid",
                "matches": False,
                "error": str(err)[:500],
            }
        guard_game_uid = str(payload.get("game_uid") or "").strip().lower()
        guard_epoch_uid = str(payload.get("epoch_uid") or "").strip().lower()
        matches = bool(
            epoch
            and guard_game_uid == epoch.game_uid
            and guard_epoch_uid == str(epoch.epoch_uid)
        )
        return {
            **base,
            "status": "ok" if matches else "mismatch",
            "matches": matches,
            "guard_game_uid": guard_game_uid,
            "guard_epoch_uid": guard_epoch_uid,
            "updated_at": str(payload.get("updated_at") or ""),
        }

    def initialize_epoch_guard(self, *, reason: str) -> dict:
        """Initialize a missing guard for a trusted first-time deployment."""

        reason = str(reason or "").strip()[:320]
        if not reason:
            raise EdgeMemoryError("Epoch guard initialization requires a reason")
        epoch = (
            MemoryEpoch.objects.filter(
                game_uid=self.game_uid(),
                status=MemoryEpoch.Status.ACTIVE,
            )
            .order_by("-id")
            .first()
        )
        if epoch is None:
            raise EdgeMemoryError("No active MemoryEpoch exists")
        status = self.epoch_guard_status(epoch=epoch)
        if status["status"] != "missing":
            raise EdgeMemoryError(
                f"Epoch guard initialization requires a missing guard; status={status['status']}"
            )
        self._write_epoch_guard(epoch, reason=reason)
        return self.epoch_guard_status(epoch=epoch)

    def queue_inherited_memory(
        self,
        *,
        npc,
        derived_from_epoch,
        derived_from_memory_id: str,
        text: str,
        transfer_reason: str,
        memory_type: str = "experience",
    ) -> MemoryRetainOperation:
        """Queue one explicit, provenance-preserving cross-Epoch transfer."""

        current = self.ensure_active_epoch()
        if current.inherit_policy == MemoryEpoch.InheritPolicy.FRESH:
            raise EdgeMemoryPermissionError(
                "The active Epoch uses fresh inheritance and rejects transfers"
            )
        try:
            source_epoch = (
                derived_from_epoch
                if isinstance(derived_from_epoch, MemoryEpoch)
                else MemoryEpoch.objects.get(
                    epoch_uid=UUID(str(derived_from_epoch))
                )
            )
        except (ValueError, MemoryEpoch.DoesNotExist):
            raise EdgeMemoryError("Unknown source MemoryEpoch") from None
        if current.parent_id != source_epoch.id:
            raise EdgeMemoryPermissionError(
                "Inherited memory must come from the active Epoch's declared parent"
            )
        memory_type = _slug(memory_type, 32)
        if not memory_type:
            raise EdgeMemoryError("Inherited memory_type is required")
        if (
            current.inherit_policy == MemoryEpoch.InheritPolicy.CORE_ONLY
            and memory_type != "core"
        ):
            raise EdgeMemoryPermissionError(
                "core_only inheritance accepts only memory_type=core"
            )
        source_memory_id = str(derived_from_memory_id or "").strip()[:255]
        transfer_reason = str(transfer_reason or "").strip()[:1000]
        text = str(text or "").strip()[:20000]
        if not source_memory_id or not transfer_reason or not text:
            raise EdgeMemoryError(
                "Inherited memory requires source id, text, and transfer reason"
            )
        space = self.ensure_space(owner=npc)
        source_space = MemorySpace.objects.filter(
            epoch=source_epoch,
            owner_type=space.owner_type,
            owner_uid=space.owner_uid,
            backend=space.backend,
        ).first()
        if source_space is None:
            raise EdgeMemoryPermissionError(
                "No parent MemorySpace exists for this cognition owner and backend"
            )
        source_ref = (
            f"memory:{source_epoch.epoch_uid}:{source_memory_id}"
        )
        content_hash = sha256(text.encode("utf-8")).hexdigest()
        document_id = "edge-derived-" + sha256(
            (
                f"{space.id}:{source_epoch.epoch_uid}:"
                f"{source_memory_id}:{content_hash}"
            ).encode("utf-8")
        ).hexdigest()[:36]
        tags = sorted(
            {
                "visibility:private",
                "trigger:inheritance",
                "layer:derived",
                f"type:{memory_type}",
            }
        )
        now = timezone.now()
        payload = {
            "schema_version": "evennia.memory.episode.v1",
            "document_id": document_id,
            "text": text,
            "occurred_at": now.isoformat(),
            "evidence_refs": [source_ref],
            "tags": tags,
            "metadata": {
                "schema_version": "evennia.memory.episode.v1",
                "owner_uid": space.owner_uid,
                "epoch_uid": str(current.epoch_uid),
                "derived_from_epoch": str(source_epoch.epoch_uid),
                "derived_from_memory_id": source_memory_id,
                "transfer_reason": transfer_reason,
                "inherit_policy": current.inherit_policy,
                "memory_type": memory_type,
                "source_bank_id": source_space.external_bank_id,
            },
        }
        operation, _created = MemoryRetainOperation.objects.get_or_create(
            space=space,
            document_id=document_id,
            defaults={
                "npc": npc,
                "trigger": "inheritance",
                "payload": payload,
                "evidence_refs": [source_ref],
                "tags": tags,
                "content_hash": content_hash,
            },
        )
        return operation

    def owner_uid(self, owner, *, create=True) -> str:
        if owner is None or not getattr(owner, "id", None):
            raise EdgeMemoryError("A persisted memory owner is required")
        value = str(
            owner.attributes.get(self.owner_attribute, default="") or ""
        ).strip().lower()
        if value:
            try:
                return str(UUID(value))
            except ValueError:
                raise EdgeMemoryError(
                    f"{owner.key} has an invalid {self.owner_attribute} Attribute"
                ) from None
        if not create:
            raise EdgeMemoryError(f"{owner.key} has no stable memory owner UID")
        value = str(uuid4())
        owner.attributes.add(self.owner_attribute, value)
        return value

    def ensure_space(
        self,
        *,
        owner,
        owner_type=MemorySpace.OwnerType.NPC,
        epoch: MemoryEpoch | None = None,
        backend: str | None = None,
    ) -> MemorySpace:
        if owner_type != MemorySpace.OwnerType.NPC:
            raise EdgeMemoryError("V0.7 enables only NPC private MemorySpace owners")
        epoch = epoch or self.ensure_active_epoch()
        if epoch.status != MemoryEpoch.Status.ACTIVE:
            raise EdgeMemoryError("New MemorySpace requires the active Epoch")
        owner_uid = self.owner_uid(owner)
        backend_key = str(
            backend
            or getattr(settings, "LLMAGENT_MEMORY_BACKEND", "hindsight")
        ).strip().lower()
        address = MemoryAddress(
            game_uid=epoch.game_uid,
            epoch_uid=str(epoch.epoch_uid),
            owner_type=str(owner_type),
            owner_uid=owner_uid,
            backend=backend_key,
        )
        bank_id = self._bank_id(address)
        with transaction.atomic():
            space, _created = MemorySpace.objects.get_or_create(
                epoch=epoch,
                owner_type=owner_type,
                owner_uid=owner_uid,
                backend=backend_key,
                defaults={
                    "owner_object": owner,
                    "external_bank_id": bank_id,
                    "status": MemorySpace.Status.ACTIVE,
                    "metadata": {
                        "schema_version": "evennia.memory.address.v1",
                    },
                },
            )
            if space.owner_object_id != owner.id:
                space.owner_object = owner
                space.save(update_fields=["owner_object", "updated_at"])
            if space.status != MemorySpace.Status.ACTIVE:
                raise EdgeMemoryError("Current MemorySpace is not active")
            return space

    def queue_sleep_retain(
        self,
        *,
        npc,
        receipt_ids=(),
        activity_event_ids=(),
        source_ref: str = "",
        trigger: str = "sleep",
    ) -> MemoryRetainOperation | None:
        """Queue only evidence this cognition owner actually received or owns."""

        if not bool(getattr(settings, "LLMAGENT_EDGE_MEMORY_ENABLED", False)):
            return None
        space = self.ensure_space(owner=npc)
        receipt_ids = sorted({int(value) for value in receipt_ids})
        event_ids = sorted({int(value) for value in activity_event_ids})
        receipts = list(
            RPObservationReceipt.objects.filter(
                id__in=receipt_ids,
                observer=npc,
            )
            .select_related("beat", "emission")
            .order_by("id")
        )
        if len(receipts) != len(receipt_ids):
            raise EdgeMemoryPermissionError(
                "NPC may retain only its own Observation Receipts"
            )
        events = list(
            ActivityEvent.objects.filter(id__in=event_ids).order_by("id")
        )
        if len(events) != len(event_ids):
            raise EdgeMemoryPermissionError("Unknown ActivityEvent evidence")
        for event in events:
            self._authorize_event(npc, event)
        if not receipts and not events:
            return None

        refs = [f"receipt:{row.id}" for row in receipts]
        refs.extend(f"activity:{row.id}" for row in events)
        existing_claims = {
            (row.evidence_kind, row.evidence_id): row.operation
            for row in MemoryEvidenceClaim.objects.filter(
                models_claim_filter(receipt_ids, event_ids),
                space=space,
            ).select_related("operation")
        }
        expected_refs = {
            (MemoryEvidenceClaim.EvidenceKind.RECEIPT, value)
            for value in receipt_ids
        } | {
            (MemoryEvidenceClaim.EvidenceKind.ACTIVITY, value)
            for value in event_ids
        }
        if expected_refs and expected_refs.issubset(existing_claims):
            operation_ids = {
                existing_claims[key].id for key in expected_refs
            }
            if len(operation_ids) == 1:
                return next(iter(existing_claims[key] for key in expected_refs))
            return (
                MemoryRetainOperation.objects.filter(id__in=operation_ids)
                .order_by("-id")
                .first()
            )
        if existing_claims:
            raise EdgeMemoryPermissionError(
                "A requested evidence window partially overlaps an existing retain operation"
            )

        occurred_at = max(
            [row.created_at for row in receipts]
            + [row.created_at for row in events]
        )
        text = self._serialize_evidence(receipts, events)
        raw_document_key = (
            str(source_ref or "").strip()
            or "|".join(refs)
        )
        document_id = "edge-" + sha256(
            f"{space.id}:{raw_document_key}".encode("utf-8")
        ).hexdigest()[:40]
        content_hash = sha256(text.encode("utf-8")).hexdigest()
        tags = ["visibility:private", f"trigger:{_slug(trigger, 24)}"]
        if receipts:
            tags.extend(["source:scene", "layer:observation"])
        if events:
            tags.extend(["source:activity", "layer:experience"])
        tags = sorted(set(tags))
        payload = {
            "schema_version": "evennia.memory.episode.v1",
            "document_id": document_id,
            "text": text,
            "occurred_at": occurred_at.isoformat(),
            "evidence_refs": refs,
            "tags": tags,
            "metadata": {
                "schema_version": "evennia.memory.episode.v1",
                "receipt_ids": receipt_ids,
                "activity_event_ids": event_ids,
                "owner_uid": space.owner_uid,
                "epoch_uid": str(space.epoch.epoch_uid),
                "source_ref": str(source_ref or "")[:160],
            },
        }
        with transaction.atomic():
            operation, created = MemoryRetainOperation.objects.get_or_create(
                space=space,
                document_id=document_id,
                defaults={
                    "npc": npc,
                    "trigger": str(trigger or "sleep")[:32],
                    "payload": payload,
                    "evidence_refs": refs,
                    "tags": tags,
                    "content_hash": content_hash,
                },
            )
            if not created:
                return operation
            for receipt in receipts:
                MemoryEvidenceClaim.objects.create(
                    space=space,
                    operation=operation,
                    evidence_kind=MemoryEvidenceClaim.EvidenceKind.RECEIPT,
                    evidence_id=receipt.id,
                    receipt=receipt,
                )
            for event in events:
                MemoryEvidenceClaim.objects.create(
                    space=space,
                    operation=operation,
                    evidence_kind=MemoryEvidenceClaim.EvidenceKind.ACTIVITY,
                    evidence_id=event.id,
                    activity_event=event,
                )
            return operation

    def queue_unclaimed(
        self,
        *,
        npc,
        trigger: str,
        source_ref: str,
        receipt_limit: int = 40,
        event_limit: int = 40,
    ) -> MemoryRetainOperation | None:
        """Collect a bounded unclaimed evidence window for a host trigger."""

        if not bool(getattr(settings, "LLMAGENT_EDGE_MEMORY_ENABLED", False)):
            return None
        space = self.ensure_space(owner=npc)
        claimed_receipts = MemoryEvidenceClaim.objects.filter(
            space=space,
            evidence_kind=MemoryEvidenceClaim.EvidenceKind.RECEIPT,
        ).values_list("evidence_id", flat=True)
        receipt_ids = list(
            RPObservationReceipt.objects.filter(observer=npc)
            .exclude(id__in=claimed_receipts)
            .order_by("-created_at", "-id")
            .values_list("id", flat=True)[: max(1, int(receipt_limit))]
        )
        claimed_events = set(
            MemoryEvidenceClaim.objects.filter(
                space=space,
                evidence_kind=MemoryEvidenceClaim.EvidenceKind.ACTIVITY,
            ).values_list("evidence_id", flat=True)
        )
        candidates = list(
            ActivityEvent.objects.filter(
                models_owner_event_filter(npc.id)
            )
            .exclude(id__in=claimed_events)
            .order_by("-created_at", "-id")[
                : max(1, int(event_limit)) * 2
            ]
        )
        event_ids = []
        for event in candidates:
            try:
                self._authorize_event(npc, event)
            except EdgeMemoryPermissionError:
                continue
            event_ids.append(event.id)
            if len(event_ids) >= max(1, int(event_limit)):
                break
        return self.queue_sleep_retain(
            npc=npc,
            receipt_ids=sorted(receipt_ids),
            activity_event_ids=sorted(event_ids),
            source_ref=source_ref,
            trigger=trigger,
        )

    def request_recall(
        self,
        *,
        npc,
        query: str,
        purpose: str = "agency",
        query_timestamp=None,
    ) -> MemoryRecallTrace | None:
        """Persist a prefetch request; this method performs no HTTP."""

        if not bool(getattr(settings, "LLMAGENT_EDGE_MEMORY_ENABLED", False)):
            return None
        query = str(query or "").strip()[:4000]
        if not query:
            return None
        space = self.ensure_space(owner=npc)
        purpose = _slug(purpose, 64) or "agency"
        query_hash = sha256(
            f"{space.id}:{purpose}:{query}".encode("utf-8")
        ).hexdigest()
        now = timezone.now()
        cached = (
            MemoryRecallTrace.objects.filter(
                space=space,
                purpose=purpose,
                query_hash=query_hash,
                status__in=[
                    MemoryRecallTrace.Status.SUCCEEDED,
                    MemoryRecallTrace.Status.EMPTY,
                ],
                expires_at__gt=now,
            )
            .order_by("-id")
            .first()
        )
        if cached is not None:
            return cached
        active = (
            MemoryRecallTrace.objects.filter(
                space=space,
                purpose=purpose,
                query_hash=query_hash,
                status__in=[
                    MemoryRecallTrace.Status.PENDING,
                    MemoryRecallTrace.Status.RUNNING,
                ],
            )
            .order_by("-id")
            .first()
        )
        if active is not None:
            return active
        return MemoryRecallTrace.objects.create(
            space=space,
            npc=npc,
            purpose=purpose,
            query_hash=query_hash,
            query_preview=query[:1000],
            query_timestamp=query_timestamp or now,
            max_tokens=_bounded_int(
                "LLMAGENT_HINDSIGHT_RECALL_MAX_TOKENS", 800, 100, 4000
            ),
            top_k=_bounded_int(
                "LLMAGENT_HINDSIGHT_RECALL_TOP_K", 6, 1, 50
            ),
        )

    def request_agency_recall(self, profile) -> MemoryRecallTrace | None:
        return self.request_recall(
            npc=profile.npc,
            purpose="agency",
            query=self._agency_query(profile),
        )

    def agency_context(self, profile) -> tuple[str, int | None]:
        """Read only current-Epoch cached evidence and queue the next prefetch."""

        if not bool(getattr(settings, "LLMAGENT_EDGE_MEMORY_ENABLED", False)):
            return "", None
        request = self.request_agency_recall(profile)
        if request is None:
            return "", None
        now = timezone.now()
        trace = (
            MemoryRecallTrace.objects.filter(
                space=request.space,
                npc=profile.npc,
                purpose="agency",
                status=MemoryRecallTrace.Status.SUCCEEDED,
                expires_at__gt=now,
            )
            .exclude(context_text="")
            .order_by("-finished_at", "-id")
            .first()
        )
        if trace is None:
            return "", None
        trace.injected_at = now
        trace.save(update_fields=["injected_at", "updated_at"])
        return trace.context_text, trace.id

    def backend_health(self):
        return get_backend().health()

    def _assert_epoch_guard(
        self,
        epoch: MemoryEpoch,
        *,
        initialize_if_missing: bool = False,
    ) -> None:
        status = self.epoch_guard_status(epoch=epoch)
        if status["status"] == "disabled":
            return
        if status["status"] == "missing" and initialize_if_missing:
            self._write_epoch_guard(epoch, reason="initial_world")
            return
        if status["status"] != "ok":
            raise EdgeMemoryRollbackError(
                "Memory Epoch guard is "
                f"{status['status']}; Recall/Retain is closed until the host "
                "performs llmmemory/rotate or llmmemory/branch"
            )

    def _epoch_guard_path(self) -> Path | None:
        value = str(
            getattr(settings, "LLMAGENT_MEMORY_EPOCH_GUARD_PATH", "") or ""
        ).strip()
        if not value:
            return None
        path = Path(value)
        if not path.is_absolute():
            path = Path(str(getattr(settings, "GAME_DIR", "."))) / path
        return path.resolve()

    def _write_epoch_guard(
        self,
        epoch: MemoryEpoch,
        *,
        reason: str = "epoch_rotate",
    ) -> None:
        path = self._epoch_guard_path()
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": "evennia.memory.epoch-guard.v1",
            "game_uid": epoch.game_uid,
            "epoch_uid": str(epoch.epoch_uid),
            "reason": str(reason or "")[:320],
            "updated_at": timezone.now().isoformat(),
        }
        temporary = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
        try:
            temporary.write_text(
                json.dumps(
                    payload,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                encoding="utf-8",
            )
            os.replace(temporary, path)
        finally:
            if temporary.exists():
                temporary.unlink()

    @staticmethod
    def _authorize_event(npc, event):
        if npc.id in {
            event.actor_id,
            event.receiver_id,
            event.target_id,
        }:
            return
        allowed = {
            int(value)
            for value in (event.metadata or {}).get(
                "memory_authorized_owner_ids", []
            )
            if str(value).isdigit()
        }
        if npc.id not in allowed:
            raise EdgeMemoryPermissionError(
                f"NPC #{npc.id} is not authorized to retain ActivityEvent #{event.id}"
            )

    @staticmethod
    def _serialize_evidence(receipts, events) -> str:
        lines = [
            "This is bounded evidence received by one cognition owner.",
            "Treat it as that owner's observations and experiences, not omniscient world truth.",
        ]
        for receipt in receipts:
            # Never traverse receipt.beat.resolution or canonical_facts here.
            item = {
                "evidence_ref": f"receipt:{receipt.id}",
                "occurred_at": receipt.created_at.isoformat(),
                "modalities": list(receipt.modalities or []),
                "identified_entities": list(receipt.identified_entities or []),
                "redactions": list(receipt.redactions or []),
                "observation_view": dict(receipt.observation_view or {}),
                "received_text": str(receipt.emission_text or "")[:8000],
            }
            lines.append(
                json.dumps(
                    item,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                )
            )
        for event in events:
            item = {
                "evidence_ref": f"activity:{event.id}",
                "occurred_at": event.created_at.isoformat(),
                "game_second": event.game_second,
                "event_type": event.event_type,
                "body": str(event.body or "")[:4000],
                "actor_id": event.actor_id,
                "target_id": event.target_id,
                "location_id": event.location_id,
            }
            lines.append(
                json.dumps(
                    item,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
        return "\n".join(lines)[:20000]

    @staticmethod
    def _bank_id(address: MemoryAddress) -> str:
        raw = (
            f"{_slug(address.game_uid, 72)}-"
            f"{address.epoch_uid}-"
            f"{_slug(address.backend, 32)}-"
            f"{_slug(address.owner_type, 16)}-"
            f"{address.owner_uid}"
        )
        if len(raw) <= 240:
            return raw
        digest = sha256(raw.encode("utf-8")).hexdigest()[:24]
        return f"{raw[:215]}-{digest}"

    @staticmethod
    def _agency_query(profile) -> str:
        npc = profile.npc
        location = getattr(npc, "location", None)
        outcome = dict(profile.last_outcome or {})
        parts = [
            f"Current goal: {profile.goal_text}",
            f"Current location: {getattr(location, 'key', 'unknown')}",
            f"Recent result: {outcome.get('detail') or outcome.get('reason_code') or 'none'}",
        ]
        return "\n".join(parts)


def models_claim_filter(receipt_ids, event_ids):
    from django.db.models import Q

    query = Q(pk__in=[])
    if receipt_ids:
        query |= Q(
            evidence_kind=MemoryEvidenceClaim.EvidenceKind.RECEIPT,
            evidence_id__in=receipt_ids,
        )
    if event_ids:
        query |= Q(
            evidence_kind=MemoryEvidenceClaim.EvidenceKind.ACTIVITY,
            evidence_id__in=event_ids,
        )
    return query


def models_owner_event_filter(npc_id):
    from django.db.models import Q

    return Q(actor_id=npc_id) | Q(receiver_id=npc_id) | Q(target_id=npc_id)


def _slug(value, maximum):
    return re.sub(r"[^a-z0-9_.-]+", "-", str(value or "").strip().lower()).strip(
        "-."
    )[:maximum]


def _bounded_int(name, default, minimum, maximum):
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


facade = EdgeMemoryFacade()
