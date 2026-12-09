from __future__ import annotations

from django.db import models


class EasyNPCProfile(models.Model):
    """Persistent crawlerbrain state for one easyNPC."""

    npc = models.OneToOneField("objects.ObjectDB", on_delete=models.CASCADE, related_name="crawlerbrain_profile")
    active = models.BooleanField(default=True, db_index=True)
    behavior = models.CharField(max_length=64, default="wanderer", db_index=True)
    current_goal = models.CharField(max_length=64, blank=True)
    goal_stack = models.JSONField(default=list, blank=True)
    pinned_directives = models.JSONField(default=list, blank=True)
    last_action = models.TextField(blank=True)
    last_error = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    needs = models.JSONField(default=dict, blank=True)
    traits = models.JSONField(default=dict, blank=True)
    action_weights = models.JSONField(default=dict, blank=True)
    daily_plan = models.JSONField(default=list, blank=True)
    cooldowns = models.JSONField(default=dict, blank=True)
    current_activity_id = models.CharField(max_length=64, blank=True)
    last_scores = models.JSONField(default=list, blank=True)
    llm_patches = models.JSONField(default=list, blank=True)
    last_evaluated_second = models.IntegerField(null=True, blank=True, db_index=True)
    plan_revision = models.PositiveIntegerField(default=0)
    resume_state = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["npc__db_key"]
        indexes = [
            models.Index(fields=["active", "behavior"], name="crawlerbra_active_b_4ee2dd_idx"),
        ]

    def __str__(self):
        npc_key = self.npc.key if self.npc else "None"
        state = "active" if self.active else "inactive"
        return f"{npc_key} crawlerbrain ({state}, {self.behavior})"
