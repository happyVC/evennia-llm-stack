from __future__ import annotations

from uuid import uuid4

from django.db import models
from django.core.validators import RegexValidator
from django.utils import timezone


def default_allowed_intents() -> list[str]:
    return ["say", "sayto", "none"]


class LLMAgentProfile(models.Model):
    """Persistent LLM configuration for one NPC."""

    npc = models.OneToOneField("objects.ObjectDB", on_delete=models.CASCADE, related_name="llmagent_profile")
    active = models.BooleanField(default=True, db_index=True)
    persona = models.TextField()
    temperature = models.FloatField(default=0.4)
    max_tokens = models.IntegerField(default=220)
    allowed_intents = models.JSONField(default=default_allowed_intents, blank=True)
    cooldown_seconds = models.IntegerField(default=0)
    last_error = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["npc__db_key"]

    def __str__(self):
        return f"{self.npc.key} LLM agent ({'active' if self.active else 'inactive'})"


class RoleplayState(models.Model):
    """Short-lived, model-editable RP direction for one LLMNPC.

    World facts and relation values deliberately remain outside this model.
    """

    class Activation(models.TextChoices):
        HOT = "hot", "Hot"
        WARM = "warm", "Warm"
        COLD = "cold", "Cold"

    npc = models.OneToOneField("objects.ObjectDB", on_delete=models.CASCADE, related_name="roleplay_state")
    activation = models.CharField(max_length=16, choices=Activation.choices, default=Activation.COLD, db_index=True)
    scene_goal = models.CharField(max_length=320, blank=True)
    stance = models.CharField(max_length=80, blank=True)
    attention_target = models.ForeignKey(
        "objects.ObjectDB",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="roleplay_attention_entries",
    )
    preferred_tags = models.JSONField(default=list, blank=True)
    avoid_tags = models.JSONField(default=list, blank=True)
    open_threads = models.JSONField(default=list, blank=True)
    interrupt_triggers = models.JSONField(default=list, blank=True)
    scene_summary = models.TextField(blank=True)
    intent_expires_second = models.IntegerField(null=True, blank=True, db_index=True)
    pending_salience = models.PositiveIntegerField(default=0)
    revision = models.PositiveIntegerField(default=0)
    last_llm_second = models.IntegerField(null=True, blank=True)
    last_player_seen_second = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["npc__db_key"]
        indexes = [
            models.Index(fields=["activation", "intent_expires_second"], name="llmagent_rp_active_1864e2_idx"),
        ]

    def __str__(self):
        return f"{self.npc.key} RP state ({self.activation}, rev={self.revision})"


class RPWakeRequest(models.Model):
    """A durable, coalescible request for one NPC to reconsider an RP event."""

    class Kind(models.TextChoices):
        DIRECT = "direct", "Direct"
        EVENT = "event", "Event"
        ORIENT = "orient", "Orient"
        REFLECTION = "reflection", "Reflection"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"

    npc = models.ForeignKey("objects.ObjectDB", on_delete=models.CASCADE, related_name="rp_wake_requests")
    actor = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="rp_wake_actor_requests"
    )
    location = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="rp_wake_location_requests"
    )
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.EVENT, db_index=True)
    priority = models.PositiveIntegerField(default=40, db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    event_ids = models.JSONField(default=list, blank=True)
    input_text = models.TextField(blank=True)
    dedupe_key = models.CharField(max_length=160, db_index=True)
    context_revision = models.PositiveIntegerField(default=0)
    scene_location_id = models.IntegerField(null=True, blank=True)
    due_real_at = models.DateTimeField(default=timezone.now, db_index=True)
    expires_real_at = models.DateTimeField(null=True, blank=True, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    queued_at = models.DateTimeField(auto_now_add=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-priority", "due_real_at", "queued_at"]
        indexes = [
            models.Index(fields=["status", "priority", "due_real_at"], name="llmagent_wake_queue_7b5f83_idx"),
            models.Index(fields=["npc", "status"], name="llmagent_wake_npc_71d3a4_idx"),
        ]

    def __str__(self):
        return f"#{self.id} {self.npc.key} {self.kind} ({self.status}, p={self.priority})"


class RPDecisionLog(models.Model):
    """Trace data for one applied or discarded RP wake without storing secrets."""

    request = models.ForeignKey(
        RPWakeRequest, null=True, blank=True, on_delete=models.SET_NULL, related_name="decision_logs"
    )
    npc = models.ForeignKey("objects.ObjectDB", on_delete=models.CASCADE, related_name="rp_decision_logs")
    mode = models.CharField(max_length=32, default="direct_reply")
    status = models.CharField(max_length=16, default="pending", db_index=True)
    context_trace = models.TextField(blank=True)
    parsed = models.JSONField(default=dict, blank=True)
    applied = models.JSONField(default=dict, blank=True)
    model_metadata = models.JSONField(default=dict, blank=True)
    stale = models.BooleanField(default=False)
    error = models.TextField(blank=True)
    queue_seconds = models.FloatField(default=0.0)
    total_seconds = models.FloatField(default=0.0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["npc", "created_at"], name="llmagent_log_npc_2a19a9_idx")]

    def __str__(self):
        return f"RP decision #{self.id} for {self.npc.key}: {self.status}"


class RPCommitment(models.Model):
    """A game-time promise that the utility/plan layer can execute without an LLM poll."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACTIVE = "active", "Active"
        FULFILLED = "fulfilled", "Fulfilled"
        BROKEN = "broken", "Broken"
        CANCELLED = "cancelled", "Cancelled"

    npc = models.ForeignKey("objects.ObjectDB", on_delete=models.CASCADE, related_name="rp_commitments")
    target = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="rp_commitments_targeted"
    )
    action_id = models.CharField(max_length=96, db_index=True)
    summary = models.CharField(max_length=320)
    earliest_second = models.IntegerField(default=0, db_index=True)
    due_second = models.IntegerField(null=True, blank=True, db_index=True)
    priority = models.PositiveIntegerField(default=70, db_index=True)
    hard_anchor = models.BooleanField(default=False)
    interruptible = models.BooleanField(default=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    source_revision = models.PositiveIntegerField(default=0)
    metadata = models.JSONField(default=dict, blank=True)
    fulfilled_second = models.IntegerField(null=True, blank=True)
    broken_second = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-priority", "due_second", "created_at"]
        indexes = [
            models.Index(fields=["npc", "status", "due_second"], name="llmagent_commit_due_9c55ea_idx"),
        ]

    def __str__(self):
        return f"#{self.id} {self.npc.key}: {self.summary} ({self.status})"


class RPExperienceCandidate(models.Model):
    """A model-proposed summary that needs factual evidence and explicit promotion."""

    class Status(models.TextChoices):
        CANDIDATE = "candidate", "Candidate"
        PROMOTED = "promoted", "Promoted"
        REJECTED = "rejected", "Rejected"

    npc = models.ForeignKey("objects.ObjectDB", on_delete=models.CASCADE, related_name="rp_experience_candidates")
    target = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="rp_experience_candidate_targets"
    )
    summary = models.CharField(max_length=480)
    evidence_event_ids = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.CANDIDATE, db_index=True)
    source_revision = models.PositiveIntegerField(default=0)
    promoted_memory_id = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["npc", "status", "created_at"], name="llmagent_experience_6d936a_idx")]

    def __str__(self):
        return f"#{self.id} {self.npc.key} experience ({self.status})"


class MemoryEvidenceCursor(models.Model):
    """Last ActivityEvent durably consumed by one NPC memory stream."""

    npc = models.ForeignKey("objects.ObjectDB", on_delete=models.CASCADE, related_name="memory_evidence_cursors")
    stream_key = models.CharField(max_length=64, default="activity")
    last_committed_event_id = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["npc", "stream_key"], name="llmagent_memory_cursor_unique"),
        ]

    def __str__(self):
        return f"{self.npc.key} {self.stream_key} cursor={self.last_committed_event_id}"


class MemoryGenerationRequest(models.Model):
    """Durable, idempotent request to consolidate evidence into LLMStore memory."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        READY = "ready", "Ready"
        COMMITTED = "committed", "Committed"
        REVIEW = "review", "Review"
        NOOP = "noop", "No memory"
        RETRY = "retry", "Retry"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    class CommitPolicy(models.TextChoices):
        CONFIRMED = "confirmed", "Confirmed"
        IMMEDIATE = "immediate", "Immediate"

    npc = models.ForeignKey("objects.ObjectDB", on_delete=models.CASCADE, related_name="memory_generation_requests")
    source = models.CharField(max_length=96, db_index=True)
    source_ref = models.CharField(max_length=160)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    commit_policy = models.CharField(
        max_length=16, choices=CommitPolicy.choices, default=CommitPolicy.CONFIRMED
    )
    commit_authorized_at = models.DateTimeField(null=True, blank=True)
    evidence_start_event_id = models.PositiveBigIntegerField(default=1)
    evidence_end_event_id = models.PositiveBigIntegerField(default=0)
    evidence_event_ids = models.JSONField(default=list, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    next_retry_at = models.DateTimeField(default=timezone.now, db_index=True)
    prompt_version = models.CharField(max_length=64, default="memory.sleep.v1")
    schema_version = models.CharField(max_length=64, default="llmstore.memory.generation.v1")
    provider_model = models.CharField(max_length=255, blank=True)
    result_json = models.JSONField(default=dict, blank=True)
    committed_memory_ids = models.JSONField(default=list, blank=True)
    dedupe_key = models.CharField(max_length=64, db_index=True)
    error = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    queued_at = models.DateTimeField(auto_now_add=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["queued_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["npc", "source", "source_ref"], name="llmagent_memory_request_unique"
            ),
        ]
        indexes = [
            models.Index(fields=["status", "next_retry_at"], name="llmagent_memory_due_idx"),
            models.Index(fields=["npc", "status"], name="llmagent_memory_npc_idx"),
        ]

    def __str__(self):
        return f"#{self.id} {self.npc.key} {self.source_ref} ({self.status})"


# ============================================================================
# Edge Memory control-plane models (v0.7.0)
# ============================================================================


class MemoryEpoch(models.Model):
    """One isolated external-memory timeline for a game installation."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        SEALED = "sealed", "Sealed"
        ARCHIVED = "archived", "Archived"

    class InheritPolicy(models.TextChoices):
        FRESH = "fresh", "Fresh"
        CORE_ONLY = "core_only", "Core only"
        SELECTED = "selected", "Selected"

    game_uid = models.CharField(max_length=96, db_index=True)
    epoch_uid = models.UUIDField(default=uuid4, unique=True, editable=False)
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="branches",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    reset_reason = models.CharField(max_length=320, blank=True)
    inherit_policy = models.CharField(
        max_length=16,
        choices=InheritPolicy.choices,
        default=InheritPolicy.FRESH,
    )
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    sealed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["game_uid", "-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["game_uid"],
                condition=models.Q(status="active"),
                name="llma_memepoch_game_active_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=["game_uid", "status", "created_at"],
                name="llma_memepoch_game_idx",
            ),
        ]

    def __str__(self):
        return f"{self.game_uid}:{self.epoch_uid} ({self.status})"


class MemorySpace(models.Model):
    """Stable local address for one cognition owner's external memory bank."""

    class OwnerType(models.TextChoices):
        NPC = "npc", "NPC"
        FACTION = "faction", "Faction"
        PARTY = "party", "Party"
        ACCOUNT = "account", "Account"
        PUBLIC = "public", "Public"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        SEALED = "sealed", "Sealed"
        ERROR = "error", "Error"

    epoch = models.ForeignKey(
        MemoryEpoch,
        on_delete=models.CASCADE,
        related_name="spaces",
    )
    owner_type = models.CharField(
        max_length=16,
        choices=OwnerType.choices,
        default=OwnerType.NPC,
    )
    owner_uid = models.CharField(max_length=96)
    owner_object = models.ForeignKey(
        "objects.ObjectDB",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="edge_memory_spaces",
    )
    backend = models.CharField(max_length=32, default="hindsight")
    external_bank_id = models.CharField(max_length=255, unique=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    sealed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["epoch_id", "owner_type", "owner_uid"]
        constraints = [
            models.UniqueConstraint(
                fields=["epoch", "owner_type", "owner_uid", "backend"],
                name="llma_memspace_address_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=["epoch", "status", "owner_type"],
                name="llma_memspace_epoch_idx",
            ),
            models.Index(
                fields=["owner_object", "status"],
                name="llma_memspace_owner_idx",
            ),
        ]

    def __str__(self):
        return f"{self.external_bank_id} ({self.status})"


class MemoryRetainOperation(models.Model):
    """Durable and idempotent outbox item for one Hindsight retain."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        WAITING = "waiting", "Waiting"
        RETRY = "retry", "Retry"
        COMMITTED = "committed", "Committed"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"
        STALE = "stale", "Stale"

    space = models.ForeignKey(
        MemorySpace,
        on_delete=models.CASCADE,
        related_name="retain_operations",
    )
    npc = models.ForeignKey(
        "objects.ObjectDB",
        on_delete=models.CASCADE,
        related_name="edge_memory_retain_operations",
    )
    trigger = models.CharField(max_length=32, default="sleep", db_index=True)
    document_id = models.CharField(max_length=160)
    operation_uuid = models.UUIDField(default=uuid4, unique=True, editable=False)
    payload = models.JSONField(default=dict, blank=True)
    evidence_refs = models.JSONField(default=list, blank=True)
    tags = models.JSONField(default=list, blank=True)
    content_hash = models.CharField(max_length=64)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    attempts = models.PositiveIntegerField(default=0)
    due_at = models.DateTimeField(default=timezone.now, db_index=True)
    external_operation_id = models.CharField(max_length=160, blank=True)
    backend_status = models.CharField(max_length=64, blank=True)
    backend_trace = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["due_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["space", "document_id"],
                name="llma_memretain_document_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=["status", "due_at"],
                name="llma_memretain_due_idx",
            ),
            models.Index(
                fields=["npc", "status"],
                name="llma_memretain_npc_idx",
            ),
        ]

    def __str__(self):
        return f"Retain #{self.id} {self.document_id} ({self.status})"


class MemoryEvidenceClaim(models.Model):
    """Hard dedupe and provenance edge from an outbox item to owned evidence."""

    class EvidenceKind(models.TextChoices):
        RECEIPT = "receipt", "Observation receipt"
        ACTIVITY = "activity", "Activity event"

    space = models.ForeignKey(
        MemorySpace,
        on_delete=models.CASCADE,
        related_name="evidence_claims",
    )
    operation = models.ForeignKey(
        MemoryRetainOperation,
        on_delete=models.CASCADE,
        related_name="evidence_claims",
    )
    evidence_kind = models.CharField(max_length=16, choices=EvidenceKind.choices)
    evidence_id = models.PositiveBigIntegerField()
    receipt = models.ForeignKey(
        "llmagent.RPObservationReceipt",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="memory_evidence_claims",
    )
    activity_event = models.ForeignKey(
        "activity.ActivityEvent",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="edge_memory_evidence_claims",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["operation_id", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["space", "evidence_kind", "evidence_id"],
                name="llma_memevidence_space_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=["evidence_kind", "evidence_id"],
                name="llma_memevidence_ref_idx",
            ),
        ]


class MemoryRecallTrace(models.Model):
    """Durable recall request, result cache, and injection audit record."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        EMPTY = "empty", "Empty"
        FAILED = "failed", "Failed"
        TIMED_OUT = "timed_out", "Timed out"
        STALE = "stale", "Stale"

    space = models.ForeignKey(
        MemorySpace,
        on_delete=models.CASCADE,
        related_name="recall_traces",
    )
    npc = models.ForeignKey(
        "objects.ObjectDB",
        on_delete=models.CASCADE,
        related_name="edge_memory_recall_traces",
    )
    purpose = models.CharField(max_length=64, default="agency")
    query_hash = models.CharField(max_length=64)
    query_preview = models.CharField(max_length=1000)
    query_timestamp = models.DateTimeField(default=timezone.now)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    max_tokens = models.PositiveIntegerField(default=800)
    top_k = models.PositiveIntegerField(default=6)
    result_count = models.PositiveIntegerField(default=0)
    result_refs = models.JSONField(default=list, blank=True)
    context_text = models.TextField(blank=True)
    backend_trace = models.JSONField(default=dict, blank=True)
    latency_ms = models.PositiveIntegerField(default=0)
    injected_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    due_at = models.DateTimeField(default=timezone.now, db_index=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["due_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["space", "purpose", "query_hash"],
                condition=models.Q(status__in=["pending", "running"]),
                name="llma_memrecall_singleflight_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=["status", "due_at"],
                name="llma_memrecall_due_idx",
            ),
            models.Index(
                fields=["npc", "purpose", "created_at"],
                name="llma_memrecall_npc_idx",
            ),
        ]

    def __str__(self):
        return f"Recall #{self.id} {self.purpose} ({self.status})"


class ConversationSession(models.Model):
    """Persistent lifecycle state for one bounded two-party conversation."""

    class Kind(models.TextChoices):
        ONE_TO_ONE = "one_to_one", "One to one"

    class Status(models.TextChoices):
        PROPOSED = "proposed", "Proposed"
        ACTIVE = "active", "Active"
        CLOSING = "closing", "Closing"
        CLOSED = "closed", "Closed"
        DECLINED = "declined", "Declined"
        EXPIRED = "expired", "Expired"
        INTERRUPTED = "interrupted", "Interrupted"
        FAILED = "failed", "Failed"

    schema_version = models.CharField(max_length=64, default="conversation.session.v1")
    kind = models.CharField(max_length=24, choices=Kind.choices, default=Kind.ONE_TO_ONE)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PROPOSED, db_index=True)
    authority_mode = models.CharField(
        max_length=16,
        choices=(("free", "Free"), ("actions_only", "Actions Only"), ("full_beat", "Full Beat")),
        default="free",
        db_index=True,
    )
    initiator = models.ForeignKey(
        "objects.ObjectDB",
        on_delete=models.CASCADE,
        related_name="conversation_sessions_started",
    )
    location = models.ForeignKey(
        "objects.ObjectDB",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="conversation_sessions",
    )
    topic = models.CharField(max_length=320, blank=True)
    goal = models.CharField(max_length=480, blank=True)
    current_speaker = models.ForeignKey(
        "objects.ObjectDB",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="conversation_speaker_sessions",
    )
    revision = models.PositiveIntegerField(default=0)
    turn_count = models.PositiveIntegerField(default=0)
    max_turns = models.PositiveIntegerField(default=8)
    closing_turns_remaining = models.PositiveIntegerField(default=1)
    started_game_second = models.IntegerField(null=True, blank=True)
    last_turn_game_second = models.IntegerField(null=True, blank=True)
    deadline_game_second = models.IntegerField(null=True, blank=True, db_index=True)
    invite_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    idle_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    source = models.CharField(max_length=32, default="api", db_index=True)
    end_reason = models.CharField(max_length=64, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["status", "deadline_game_second"], name="llma_conv_status_dead_idx"),
            models.Index(fields=["location", "status"], name="llma_conv_loc_stat_idx"),
        ]

    def __str__(self):
        return f"Conversation #{self.id} ({self.status}, turn={self.turn_count})"


class ConversationParticipant(models.Model):
    """One reserved or active participant in a conversation."""

    class Role(models.TextChoices):
        INITIATOR = "initiator", "Initiator"
        INVITEE = "invitee", "Invitee"

    class State(models.TextChoices):
        INVITED = "invited", "Invited"
        ACCEPTED = "accepted", "Accepted"
        DECLINED = "declined", "Declined"
        LEFT = "left", "Left"

    session = models.ForeignKey(
        ConversationSession,
        on_delete=models.CASCADE,
        related_name="participants",
    )
    object = models.ForeignKey(
        "objects.ObjectDB",
        on_delete=models.CASCADE,
        related_name="conversation_participations",
    )
    role = models.CharField(max_length=16, choices=Role.choices)
    state = models.CharField(max_length=16, choices=State.choices, default=State.INVITED, db_index=True)
    active = models.BooleanField(default=True, db_index=True)
    joined_at = models.DateTimeField(null=True, blank=True)
    left_at = models.DateTimeField(null=True, blank=True)
    last_turn_at = models.DateTimeField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["session_id", "role", "id"]
        constraints = [
            models.UniqueConstraint(fields=["session", "object"], name="llma_convpart_member_uniq"),
            models.UniqueConstraint(
                fields=["object"],
                condition=models.Q(active=True),
                name="llma_convpart_active_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=["object", "active"], name="llma_convpart_obj_act_idx"),
        ]

    def __str__(self):
        return f"{self.object.key} in conversation #{self.session_id} ({self.state})"


class ConversationTurn(models.Model):
    """One applied and auditable conversation turn."""

    class Action(models.TextChoices):
        SPEAK = "speak", "Speak"
        YIELD = "yield", "Yield"
        END = "end", "End"

    class Source(models.TextChoices):
        PLAYER = "player", "Player"
        LLM = "llm", "LLM"
        SYSTEM = "system", "System"

    session = models.ForeignKey(
        ConversationSession,
        on_delete=models.CASCADE,
        related_name="turns",
    )
    turn_index = models.PositiveIntegerField()
    speaker = models.ForeignKey(
        "objects.ObjectDB",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="conversation_turns_spoken",
    )
    receiver = models.ForeignKey(
        "objects.ObjectDB",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="conversation_turns_received",
    )
    action = models.CharField(max_length=16, choices=Action.choices, default=Action.SPEAK)
    text = models.TextField(blank=True)
    source = models.CharField(max_length=16, choices=Source.choices, default=Source.LLM)
    activity_event = models.ForeignKey(
        "activity.ActivityEvent",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="conversation_turns",
    )
    end_reason = models.CharField(max_length=64, blank=True)
    model_metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["session_id", "turn_index"]
        constraints = [
            models.UniqueConstraint(fields=["session", "turn_index"], name="llma_convturn_idx_uniq"),
        ]
        indexes = [
            models.Index(fields=["session", "created_at"], name="llma_convturn_sess_idx"),
        ]

    def __str__(self):
        return f"Conversation #{self.session_id} turn {self.turn_index} ({self.action})"


class ConversationTurnRequest(models.Model):
    """Durable, idempotent request for an invitation or conversation turn."""

    class Kind(models.TextChoices):
        INVITATION = "invitation", "Invitation"
        INVITATION_RESPONSE = "invitation_response", "Invitation response"
        NORMAL = "normal", "Normal"
        CLOSING = "closing", "Closing"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        EXPIRED = "expired", "Expired"

    session = models.ForeignKey(
        ConversationSession,
        on_delete=models.CASCADE,
        related_name="turn_requests",
    )
    speaker = models.ForeignKey(
        "objects.ObjectDB",
        on_delete=models.CASCADE,
        related_name="conversation_turn_requests",
    )
    expected_revision = models.PositiveIntegerField(default=0)
    turn_index = models.PositiveIntegerField(default=0)
    kind = models.CharField(max_length=24, choices=Kind.choices, default=Kind.NORMAL, db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    due_at = models.DateTimeField(default=timezone.now, db_index=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    idempotency_key = models.CharField(max_length=160, unique=True)
    error = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["due_at", "id"]
        indexes = [
            models.Index(fields=["status", "due_at"], name="llma_convreq_due_idx"),
            models.Index(fields=["session", "status"], name="llma_convreq_sess_idx"),
        ]

    def __str__(self):
        return f"Conversation request #{self.id} ({self.kind}, {self.status})"


# ============================================================================
# Scene Authority and RP Authority models (v0.6.0)
# ============================================================================


class RPScene(models.Model):

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        CLOSING = "closing", "Closing"
        CLOSED = "closed", "Closed"
        INTERRUPTED = "interrupted", "Interrupted"

    schema_version = models.CharField(max_length=32, default="rp.scene.v1")
    scope_object = models.ForeignKey(
        "objects.ObjectDB",
        on_delete=models.CASCADE,
        related_name="rp_scenes_scoped",
    )
    scene_kind = models.CharField(max_length=64, default="roleplay", db_index=True)
    source_session = models.ForeignKey(
        ConversationSession,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="scene_authority_scenes",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    revision = models.PositiveBigIntegerField(default=1)
    input_seq = models.PositiveBigIntegerField(default=0)
    current_beat_index = models.PositiveIntegerField(default=0)
    director_profile_key = models.CharField(max_length=96, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["scope_object", "scene_kind"],
                condition=models.Q(status="active"),
                name="llma_scene_scope_active_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=["status", "scene_kind", "created_at"],
                name="llma_scene_active_idx",
            ),
        ]

    def __str__(self):
        return (
            f"Scene #{self.id} {self.scene_kind} scope=#{self.scope_object_id} "
            f"({self.status}, rev={self.revision})"
        )


class RPSceneMember(models.Model):

    class Role(models.TextChoices):
        ACTOR = "actor", "Actor"
        OBSERVER = "observer", "Observer"

    class Presence(models.TextChoices):
        LOCAL = "local", "Local"
        REMOTE = "remote", "Remote"
        HIDDEN = "hidden", "Hidden"

    scene = models.ForeignKey(
        RPScene,
        on_delete=models.CASCADE,
        related_name="members",
    )
    object = models.ForeignKey(
        "objects.ObjectDB",
        on_delete=models.CASCADE,
        related_name="rp_scene_memberships",
    )
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.ACTOR)
    presence = models.CharField(
        max_length=16,
        choices=Presence.choices,
        default=Presence.LOCAL,
    )
    can_submit = models.BooleanField(default=True)
    joined_revision = models.PositiveBigIntegerField(default=1)
    joined_input_seq = models.PositiveBigIntegerField(default=0)
    eligible_beat_index = models.PositiveIntegerField(default=1)
    left_revision = models.PositiveBigIntegerField(null=True, blank=True)
    active = models.BooleanField(default=True, db_index=True)
    metadata = models.JSONField(default=dict, blank=True)
    joined_at = models.DateTimeField(auto_now_add=True)
    left_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["scene_id", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["scene", "object"],
                name="llma_scene_member_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=["scene", "active", "role"],
                name="llma_scene_member_idx",
            ),
        ]

    def __str__(self):
        return (
            f"Scene #{self.scene_id} member #{self.object_id} "
            f"({self.role}/{self.presence}, active={self.active})"
        )


class RPSceneInvitation(models.Model):

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        DECLINED = "declined", "Declined"
        REVOKED = "revoked", "Revoked"
        EXPIRED = "expired", "Expired"

    scene = models.ForeignKey(
        RPScene,
        on_delete=models.CASCADE,
        related_name="invitations",
    )
    inviter = models.ForeignKey(
        "objects.ObjectDB",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="rp_scene_invitations_sent",
    )
    invitee = models.ForeignKey(
        "objects.ObjectDB",
        on_delete=models.CASCADE,
        related_name="rp_scene_invitations_received",
    )
    role = models.CharField(
        max_length=16,
        choices=RPSceneMember.Role.choices,
        default=RPSceneMember.Role.ACTOR,
    )
    presence = models.CharField(
        max_length=16,
        choices=RPSceneMember.Presence.choices,
        default=RPSceneMember.Presence.LOCAL,
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    expected_revision = models.PositiveBigIntegerField(default=0)
    idempotency_key = models.CharField(max_length=160, unique=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
        indexes = [
            models.Index(
                fields=["scene", "status", "expires_at"],
                name="llma_scene_invite_idx",
            ),
        ]


class RPBeat(models.Model):

    class Status(models.TextChoices):
        COLLECTING = "collecting", "Collecting"
        LOCKED = "locked", "Locked"
        RESOLVING = "resolving", "Resolving"
        FACTS_COMMITTED = "facts_committed", "Facts Committed"
        RENDERING = "rendering", "Rendering"
        COMMITTED = "committed", "Committed"

    class Mode(models.TextChoices):
        FREE = "free", "Free"
        ACTIONS_ONLY = "actions_only", "Actions Only"
        FULL_BEAT = "full_beat", "Full Beat"

    class Phase(models.TextChoices):
        SETUP = "setup", "Setup"
        RISING = "rising", "Rising"
        TURN = "turn", "Turn"
        CLIMAX = "climax", "Climax"
        AFTERMATH = "aftermath", "Aftermath"
        CLOSED = "closed", "Closed"

    scene = models.ForeignKey(
        RPScene,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="beats",
    )
    session = models.ForeignKey(
        ConversationSession,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="rp_beats",
    )
    beat_index = models.PositiveIntegerField()
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.COLLECTING, db_index=True
    )
    authority_mode = models.CharField(
        max_length=16, choices=Mode.choices, default=Mode.FREE
    )
    phase = models.CharField(
        max_length=16, choices=Phase.choices, default=Phase.TURN
    )
    expected_revision = models.PositiveIntegerField(default=0)
    membership_revision = models.PositiveBigIntegerField(default=0)
    opened_at = models.DateTimeField(auto_now_add=True)
    locked_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    committed_at = models.DateTimeField(null=True, blank=True)
    deadline_at = models.DateTimeField(null=True, blank=True, db_index=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["session", "beat_index"],
                condition=models.Q(session__isnull=False),
                name="llma_rpbeat_sess_idx_uniq",
            ),
            models.UniqueConstraint(
                fields=["scene", "beat_index"],
                condition=models.Q(scene__isnull=False),
                name="llma_rpbeat_scene_idx_uniq",
            ),
        ]
        ordering = ["scene_id", "session_id", "beat_index"]

    def __str__(self):
        owner = (
            f"scene=#{self.scene_id}"
            if self.scene_id is not None
            else f"legacy-session=#{self.session_id}"
        )
        return f"Beat #{self.beat_index} {owner} ({self.status})"


class RPSceneInput(models.Model):

    class Kind(models.TextChoices):
        SPEECH = "speech", "Speech"
        ACTION = "action", "Action"
        COMPOSITE = "composite", "Speech and action"
        PASS = "pass", "Pass"
        SYSTEM = "system", "System"

    class Source(models.TextChoices):
        PLAYER = "player", "Player"
        LLM = "llm", "LLM"
        SCRIPT = "script", "Script"
        AGENCY = "agency", "Agency"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        LOCKED = "locked", "Locked"
        RESOLVED = "resolved", "Resolved"
        REJECTED = "rejected", "Rejected"
        STALE = "stale", "Stale"

    scene = models.ForeignKey(
        RPScene,
        on_delete=models.CASCADE,
        related_name="inputs",
    )
    beat = models.ForeignKey(
        RPBeat,
        on_delete=models.CASCADE,
        related_name="scene_inputs",
    )
    actor = models.ForeignKey(
        "objects.ObjectDB",
        on_delete=models.CASCADE,
        related_name="rp_scene_inputs",
    )
    input_seq = models.PositiveBigIntegerField()
    membership_revision = models.PositiveBigIntegerField(default=0)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    source = models.CharField(
        max_length=16,
        choices=Source.choices,
        default=Source.PLAYER,
    )
    speech = models.TextField(blank=True)
    action_id = models.CharField(max_length=96, blank=True)
    target_ids = models.JSONField(default=list, blank=True)
    params = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    idempotency_key = models.CharField(max_length=160, unique=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["scene_id", "input_seq"]
        constraints = [
            models.UniqueConstraint(
                fields=["scene", "input_seq"],
                name="llma_scene_input_seq_uniq",
            ),
            models.UniqueConstraint(
                fields=["beat", "actor"],
                name="llma_scene_input_actor_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=["beat", "status", "input_seq"],
                name="llma_scene_input_idx",
            ),
        ]

    def __str__(self):
        return (
            f"Scene input #{self.input_seq} beat=#{self.beat_id} "
            f"actor=#{self.actor_id} ({self.kind}/{self.status})"
        )


class RPProposal(models.Model):

    class Source(models.TextChoices):
        PLAYER = "player", "Player"
        LLM = "llm", "LLM"
        SCRIPT = "script", "Script"

    class ProposalType(models.TextChoices):
        SPEECH = "speech", "Speech"
        ACTION = "action", "Action"
        COMPOSITE = "composite", "Speech and action"
        REACTION = "reaction", "Reaction"
        PASS = "pass", "Pass"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        CANONICALIZED = "canonicalized", "Canonicalized"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        STALE = "stale", "Stale"

    beat = models.ForeignKey(RPBeat, on_delete=models.CASCADE, related_name="proposals")
    actor = models.ForeignKey(
        "objects.ObjectDB", on_delete=models.CASCADE, related_name="rp_proposals"
    )
    source = models.CharField(
        max_length=16, choices=Source.choices, default=Source.LLM
    )
    proposal_type = models.CharField(
        max_length=16, choices=ProposalType.choices, default=ProposalType.SPEECH
    )
    raw_text = models.TextField(blank=True)
    intent_envelope = models.JSONField(default=dict, blank=True)
    target_ids = models.JSONField(default=list, blank=True)
    expected_revision = models.PositiveIntegerField(default=0)
    visibility = models.CharField(max_length=16, default="public")
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    idempotency_key = models.CharField(max_length=160, unique=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["beat_id", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["beat", "actor"],
                name="llma_rpproposal_actor_uniq",
            ),
        ]

    def __str__(self):
        return f"Proposal #{self.id} beat=#{self.beat_id} ({self.proposal_type}, {self.status})"


class RPSceneProposalRequest(models.Model):

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        STALE = "stale", "Stale"
        TIMED_OUT = "timed_out", "Timed out"
        INTERRUPTED = "interrupted", "Interrupted"

    beat = models.ForeignKey(
        RPBeat,
        on_delete=models.CASCADE,
        related_name="proposal_requests",
    )
    actor = models.ForeignKey(
        "objects.ObjectDB",
        on_delete=models.CASCADE,
        related_name="rp_scene_proposal_requests",
    )
    expected_scene_revision = models.PositiveBigIntegerField(default=0)
    expected_membership_revision = models.PositiveBigIntegerField(default=0)
    observation_view = models.JSONField(default=dict, blank=True)
    view_hash = models.CharField(max_length=64, blank=True)
    allowed_action_ids = models.JSONField(default=list, blank=True)
    allowed_target_ids = models.JSONField(default=list, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    attempts = models.PositiveIntegerField(default=0)
    due_at = models.DateTimeField(default=timezone.now, db_index=True)
    idempotency_key = models.CharField(max_length=160, unique=True)
    raw_response = models.TextField(blank=True)
    parsed = models.JSONField(default=dict, blank=True)
    model_metadata = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["due_at", "id"]
        indexes = [
            models.Index(
                fields=["status", "due_at"],
                name="llma_scene_prop_due_idx",
            ),
            models.Index(
                fields=["beat", "status"],
                name="llma_scene_prop_beat_idx",
            ),
        ]


class RPResolution(models.Model):
    beat = models.OneToOneField(
        RPBeat, on_delete=models.CASCADE, related_name="resolution"
    )
    snapshot_revision = models.PositiveIntegerField(default=0)
    resolver_id = models.CharField(max_length=160)
    canonical_facts = models.JSONField(default=list, blank=True)
    canonical_actions = models.JSONField(default=list, blank=True)
    checks = models.JSONField(default=list, blank=True)
    accepted_claims = models.JSONField(default=list, blank=True)
    rejected_claims = models.JSONField(default=list, blank=True)
    state_patch = models.JSONField(default=list, blank=True)
    snapshot_before = models.JSONField(default=dict, blank=True)
    snapshot_after = models.JSONField(default=dict, blank=True)
    state_revisions = models.JSONField(default=dict, blank=True)
    activity_event_ids = models.JSONField(default=list, blank=True)
    result_hash = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["beat_id"]

    def __str__(self):
        return f"Resolution beat=#{self.beat_id} rev={self.snapshot_revision}"


class RPAudienceEmission(models.Model):

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FALLBACK = "fallback", "Deterministic fallback"
        STALE = "stale", "Stale"

    beat = models.ForeignKey(
        RPBeat,
        on_delete=models.CASCADE,
        related_name="audience_emissions",
    )
    view_hash = models.CharField(max_length=64)
    observation_view = models.JSONField(default=dict, blank=True)
    text = models.TextField(blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    renderer_kind = models.CharField(max_length=24, default="llm")
    attempts = models.PositiveIntegerField(default=0)
    idempotency_key = models.CharField(max_length=160, unique=True)
    model_metadata = models.JSONField(default=dict, blank=True)
    validation_stage = models.CharField(max_length=32, default="pending")
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["beat_id", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["beat", "view_hash"],
                name="llma_scene_emission_view_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=["status", "created_at"],
                name="llma_scene_emit_status_idx",
            ),
        ]


class RPObservationReceipt(models.Model):

    class DeliveryStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        DELIVERED = "delivered", "Delivered"
        REPLAY_PENDING = "replay_pending", "Replay pending"
        FAILED = "failed", "Failed"

    beat = models.ForeignKey(
        RPBeat,
        on_delete=models.CASCADE,
        related_name="observation_receipts",
    )
    observer = models.ForeignKey(
        "objects.ObjectDB",
        on_delete=models.CASCADE,
        related_name="rp_observation_receipts",
    )
    emission = models.ForeignKey(
        RPAudienceEmission,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="receipts",
    )
    view_hash = models.CharField(max_length=64)
    fact_refs = models.JSONField(default=list, blank=True)
    observation_view = models.JSONField(default=dict, blank=True)
    modalities = models.JSONField(default=list, blank=True)
    identified_entities = models.JSONField(default=list, blank=True)
    redactions = models.JSONField(default=list, blank=True)
    emission_text = models.TextField(blank=True)
    delivery_status = models.CharField(
        max_length=24,
        choices=DeliveryStatus.choices,
        default=DeliveryStatus.PENDING,
        db_index=True,
    )
    delivery_attempts = models.PositiveIntegerField(default=0)
    idempotency_key = models.CharField(max_length=160, unique=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["beat_id", "observer_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["beat", "observer"],
                name="llma_scene_receipt_observer_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=["observer", "delivery_status", "created_at"],
                name="llma_scene_receipt_due_idx",
            ),
        ]


class RPAuthorityEmission(models.Model):
    beat = models.OneToOneField(
        RPBeat, on_delete=models.CASCADE, related_name="emission"
    )
    history_text = models.TextField(blank=True)
    public_state_summary = models.JSONField(default=dict, blank=True)
    private_emissions = models.JSONField(default=list, blank=True)
    accepted_proposal_ids = models.JSONField(default=list, blank=True)
    state_patch = models.JSONField(default=list, blank=True)
    resolution = models.ForeignKey(
        RPResolution,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="emissions",
    )
    activity_event_ids = models.JSONField(default=list, blank=True)
    state_revision = models.PositiveIntegerField(default=0)
    renderer_model = models.CharField(max_length=255, blank=True)
    model_metadata = models.JSONField(default=dict, blank=True)
    validation_stage = models.CharField(max_length=32, default="pending")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["beat_id"]

    def __str__(self):
        return f"Emission beat=#{self.beat_id} rev={self.state_revision} ({self.validation_stage})"


registry_key_validator = RegexValidator(
    regex=r"^[a-z][a-z0-9_.-]{1,95}$",
    message="Registry keys must use lowercase letters, numbers, dots, underscores, or hyphens.",
)


class _RegistryValidatedModel(models.Model):
    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class LLMProviderEndpoint(_RegistryValidatedModel):
    """A reusable provider endpoint without persisted credentials."""

    key = models.CharField(max_length=96, unique=True, validators=[registry_key_validator])
    adapter_key = models.CharField(max_length=64, default="openai_compatible")
    base_url = models.URLField()
    credential_ref = models.CharField(max_length=96, blank=True)
    timeout = models.FloatField(default=45.0)
    options = models.JSONField(default=dict, blank=True)
    enabled = models.BooleanField(default=True, db_index=True)
    revision = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["key"]

    def clean(self):
        from .registry.validation import validate_provider_options

        validate_provider_options(self.options)

    def __str__(self):
        return self.key


class LLMModelPreset(_RegistryValidatedModel):
    """One named model plus canonical generation defaults."""

    key = models.CharField(max_length=96, unique=True, validators=[registry_key_validator])
    endpoint = models.ForeignKey(
        LLMProviderEndpoint,
        on_delete=models.PROTECT,
        related_name="model_presets",
    )
    model = models.CharField(max_length=255)
    temperature = models.FloatField(default=0.2)
    max_tokens = models.PositiveIntegerField(default=1024)
    top_p = models.FloatField(null=True, blank=True)
    response_format = models.CharField(max_length=24, default="auto")
    prompt_suffix = models.TextField(blank=True)
    provider_options = models.JSONField(default=dict, blank=True)
    capabilities = models.JSONField(default=list, blank=True)
    enabled = models.BooleanField(default=True, db_index=True)
    revision = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["key"]

    def clean(self):
        from .registry.validation import (
            normalize_parameters,
            validate_capabilities,
            validate_provider_options,
        )

        normalize_parameters(
            {
                "temperature": self.temperature,
                "max_tokens": self.max_tokens,
                "top_p": self.top_p,
                "response_format": self.response_format,
                "prompt_suffix": self.prompt_suffix,
            }
        )
        validate_provider_options(self.provider_options)
        validate_capabilities(self.capabilities)

    def __str__(self):
        return self.key


class LLMTaskRoute(_RegistryValidatedModel):
    """The active model preset for one semantic LLM purpose."""

    purpose = models.CharField(max_length=96, unique=True, validators=[registry_key_validator])
    preset = models.ForeignKey(
        LLMModelPreset,
        on_delete=models.PROTECT,
        related_name="task_routes",
    )
    parameters = models.JSONField(default=dict, blank=True)
    fallback_preset_keys = models.JSONField(default=list, blank=True)
    enabled = models.BooleanField(default=True, db_index=True)
    revision = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["purpose"]

    def clean(self):
        from .registry.validation import normalize_parameters, validate_fallbacks

        normalize_parameters(self.parameters)
        validate_fallbacks(
            self.fallback_preset_keys,
            primary=getattr(self.preset, "key", ""),
        )

    def __str__(self):
        return f"{self.purpose} -> {self.preset.key}"


class LLMPurposePolicy(_RegistryValidatedModel):
    """Editable execution policy for one semantic LLM purpose."""

    purpose = models.CharField(max_length=96, unique=True, validators=[registry_key_validator])
    temperature = models.FloatField(null=True, blank=True)
    max_tokens = models.PositiveIntegerField(null=True, blank=True)
    work_class = models.CharField(max_length=96, blank=True)
    parallel_group = models.CharField(max_length=96, blank=True)
    priority = models.IntegerField(null=True, blank=True)
    queue_deadline_seconds = models.FloatField(null=True, blank=True)
    total_deadline_seconds = models.FloatField(null=True, blank=True)
    enabled = models.BooleanField(default=True, db_index=True)
    revision = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["purpose"]

    def clean(self):
        from .registry.validation import normalize_purpose_policy

        normalize_purpose_policy(
            {
                "temperature": self.temperature,
                "max_tokens": self.max_tokens,
                "work_class": self.work_class,
                "parallel_group": self.parallel_group,
                "priority": self.priority,
                "queue_deadline_seconds": self.queue_deadline_seconds,
                "total_deadline_seconds": self.total_deadline_seconds,
                "enabled": self.enabled,
            }
        )

    def __str__(self):
        return self.purpose


class LLMProfileRouteOverride(_RegistryValidatedModel):
    """An optional per-purpose model override for one LLMNPC profile."""

    profile = models.ForeignKey(
        LLMAgentProfile,
        on_delete=models.CASCADE,
        related_name="route_overrides",
    )
    purpose = models.CharField(max_length=96, validators=[registry_key_validator])
    preset = models.ForeignKey(
        LLMModelPreset,
        on_delete=models.PROTECT,
        related_name="profile_overrides",
    )
    parameters = models.JSONField(default=dict, blank=True)
    enabled = models.BooleanField(default=True, db_index=True)
    revision = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["profile_id", "purpose"]
        constraints = [
            models.UniqueConstraint(
                fields=["profile", "purpose"],
                name="llma_profile_route_unique",
            ),
        ]

    def clean(self):
        from .registry.validation import normalize_parameters

        normalize_parameters(self.parameters)

    def __str__(self):
        return f"profile#{self.profile_id}:{self.purpose} -> {self.preset.key}"


class LLMRegistryChange(models.Model):
    """Immutable, redacted history for one registry mutation."""

    object_type = models.CharField(max_length=32, db_index=True)
    object_key = models.CharField(max_length=160, db_index=True)
    before = models.JSONField(default=dict, blank=True)
    after = models.JSONField(default=dict, blank=True)
    actor_ref = models.CharField(max_length=160, blank=True)
    source = models.CharField(max_length=32, default="api", db_index=True)
    reason = models.CharField(max_length=320, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-id"]
        indexes = [
            models.Index(
                fields=["object_type", "object_key", "created_at"],
                name="llma_registry_object_idx",
            ),
        ]

    @property
    def revision(self) -> int:
        return int(self.pk or 0)

    def __str__(self):
        return f"registry#{self.id} {self.object_type}:{self.object_key}"
