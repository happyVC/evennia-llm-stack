from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.utils import timezone


class Motive(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        DORMANT = "dormant", "Dormant"
        RESOLVED = "resolved", "Resolved"
        ABANDONED = "abandoned", "Abandoned"

    npc = models.ForeignKey(
        "objects.ObjectDB",
        on_delete=models.CASCADE,
        related_name="agency_motives",
    )
    key = models.CharField(max_length=96)
    text = models.TextField()
    priority = models.PositiveSmallIntegerField(default=50, db_index=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    source = models.CharField(max_length=32, default="builder")
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["npc_id", "-priority", "id"]
        constraints = [
            models.UniqueConstraint(fields=["npc", "key"], name="agency_motive_npc_key_uniq"),
        ]
        indexes = [
            models.Index(fields=["npc", "status", "priority"], name="agency_motive_active_idx"),
        ]

    def __str__(self):
        return f"{self.npc.key}:{self.key} ({self.status})"


class AgencyProfile(models.Model):
    class GoalStatus(models.TextChoices):
        EMPTY = "empty", "Empty"
        ACTIVE = "active", "Active"
        COMPLETED = "completed", "Completed"
        ABANDONED = "abandoned", "Abandoned"
        BLOCKED = "blocked", "Blocked"

    npc = models.OneToOneField(
        "objects.ObjectDB",
        on_delete=models.CASCADE,
        related_name="agency_profile",
    )
    active = models.BooleanField(default=True, db_index=True)
    current_motive = models.ForeignKey(
        Motive,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="selected_profiles",
    )
    goal_candidate_key = models.CharField(max_length=96, blank=True)
    goal_text = models.TextField(blank=True)
    goal_status = models.CharField(
        max_length=16,
        choices=GoalStatus.choices,
        default=GoalStatus.EMPTY,
        db_index=True,
    )
    goal_revision = models.PositiveBigIntegerField(default=0)
    checker_key = models.CharField(max_length=96, blank=True)
    checker_args = models.JSONField(default=dict, blank=True)
    last_check_truth = models.CharField(max_length=16, default="unknown")
    last_check_evidence = models.TextField(blank=True)
    last_outcome = models.JSONField(default=dict, blank=True)
    next_review_game_second = models.IntegerField(default=0, db_index=True)
    consecutive_failures = models.PositiveIntegerField(default=0)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["npc__db_key"]
        indexes = [
            models.Index(
                fields=["active", "goal_status", "next_review_game_second"],
                name="agency_profile_due_idx",
            ),
        ]

    def __str__(self):
        return f"{self.npc.key} goal rev={self.goal_revision} ({self.goal_status})"


class AgencyDecisionLog(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        INTERRUPTED = "interrupted", "Interrupted"
        TIMED_OUT = "timed_out", "Timed out"
        STALE = "stale", "Stale"

    class OutcomeStatus(models.TextChoices):
        NONE = "none", "None"
        STARTED = "started", "Started"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        INTERRUPTED = "interrupted", "Interrupted"
        STALE = "stale", "Stale"

    profile = models.ForeignKey(
        AgencyProfile,
        on_delete=models.CASCADE,
        related_name="decisions",
    )
    motive = models.ForeignKey(
        Motive,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="decisions",
    )
    expected_revision = models.PositiveBigIntegerField()
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    priority = models.PositiveSmallIntegerField(default=60, db_index=True)
    reason = models.CharField(max_length=160, blank=True)
    idempotency_key = models.CharField(max_length=160, unique=True)
    due_at = models.DateTimeField(default=timezone.now, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    raw_response = models.TextField(blank=True)
    parsed = models.JSONField(default=dict, blank=True)
    action_id = models.CharField(max_length=96, blank=True)
    target = models.ForeignKey(
        "objects.ObjectDB",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="agency_decision_targets",
    )
    speech = models.TextField(blank=True)
    goal_op = models.CharField(max_length=16, blank=True)
    new_goal_candidate_key = models.CharField(max_length=96, blank=True)
    outcome_status = models.CharField(
        max_length=16,
        choices=OutcomeStatus.choices,
        default=OutcomeStatus.NONE,
        db_index=True,
    )
    outcome = models.JSONField(default=dict, blank=True)
    activity_event_ids = models.JSONField(default=list, blank=True)
    model_metadata = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["profile"],
                condition=Q(status__in=["pending", "running"]),
                name="agency_decision_singleflight_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "priority", "due_at"], name="agency_decision_due_idx"),
            models.Index(fields=["profile", "status"], name="agency_decision_prof_idx"),
        ]

    def __str__(self):
        return f"Agency decision #{self.id} rev={self.expected_revision} ({self.status})"
