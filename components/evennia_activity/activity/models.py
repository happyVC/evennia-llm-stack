from __future__ import annotations

from django.db import models


class ActivityClock(models.Model):
    key = models.CharField(max_length=64, unique=True, default="default")
    current_second = models.IntegerField(default=8 * 60 * 60, db_index=True)
    last_real_tick_at = models.DateTimeField(blank=True, null=True)
    speed = models.FloatField(default=1.0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["key"]

    def __str__(self):
        return f"{self.key}: {self.current_second}s"


class ActiveActivity(models.Model):
    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        CANCELED = "canceled", "Canceled"
        FAILED = "failed", "Failed"

    activity_key = models.CharField(max_length=64, db_index=True)
    actor = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="activity_actor_entries"
    )
    target = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="activity_target_entries"
    )
    location = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="activity_location_entries"
    )
    started_second = models.IntegerField(db_index=True)
    due_second = models.IntegerField(db_index=True)
    completed_second = models.IntegerField(blank=True, null=True, db_index=True)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.RUNNING, db_index=True)
    locks = models.JSONField(default=list, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["due_second", "created_at"]
        indexes = [
            models.Index(fields=["actor", "status", "due_second"]),
            models.Index(fields=["location", "status", "due_second"]),
            models.Index(fields=["activity_key", "status"]),
        ]

    def __str__(self):
        actor = self.actor.key if self.actor else "None"
        return f"{actor} {self.activity_key} -> {self.status} at {self.due_second}"


class ActivityEvent(models.Model):
    event_type = models.CharField(max_length=64, db_index=True)
    receiver = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="activity_received_events"
    )
    actor = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="activity_actor_events"
    )
    target = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="activity_target_events"
    )
    location = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="activity_location_events"
    )
    game_second = models.IntegerField(db_index=True)
    body = models.TextField()
    metadata = models.JSONField(default=dict, blank=True)
    seen_at = models.DateTimeField(blank=True, null=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-game_second", "-created_at"]
        indexes = [
            models.Index(fields=["receiver", "seen_at"]),
            models.Index(fields=["actor", "game_second"]),
            models.Index(fields=["location", "game_second"]),
        ]

    def __str__(self):
        return f"{self.game_second} {self.event_type}: {self.body[:60]}"
