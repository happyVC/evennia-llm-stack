from django.db import models


class Plan(models.Model):
    """One versioned near-term plan; Agency remains the authority for the goal."""

    npc = models.OneToOneField("objects.ObjectDB", on_delete=models.CASCADE)
    revision = models.PositiveBigIntegerField(default=0)
    goal_revision = models.PositiveBigIntegerField(default=0)
    milestones = models.JSONField(default=list)
    steps = models.JSONField(default=list)
    commitments = models.JSONField(default=list)
    blocked_reason = models.CharField(max_length=400, blank=True)
    source_request = models.ForeignKey(
        "llmagent.MemoryGenerationRequest", null=True, blank=True, on_delete=models.SET_NULL
    )
    updated_at = models.DateTimeField(auto_now=True)
