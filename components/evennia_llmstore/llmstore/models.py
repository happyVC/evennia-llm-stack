from __future__ import annotations

from django.db import models
from django.db.models import Q


class LLMStore(models.Model):
    class EntryType(models.TextChoices):
        MEMORY_EVENT = "memory_event", "Memory event"
        MEMORY_SUMMARY = "memory_summary", "Memory summary"
        CHARACTER_LORE = "character_lore", "Character lore"
        MANUAL_NOTE = "manual_note", "Manual note"
        WORLD_LORE = "world_lore", "World lore"
        LOCATION_LORE = "location_lore", "Location lore"
        FACTION_LORE = "faction_lore", "Faction lore"
        RULE_LORE = "rule_lore", "Rule lore"
        SYSTEM = "system", "System"

    class SourceType(models.TextChoices):
        OBSERVED = "observed", "Observed"
        AUTHORED = "authored", "Authored"
        INFERRED = "inferred", "Inferred"
        IMPORTED = "imported", "Imported"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        DISABLED = "disabled", "Disabled"
        ARCHIVED = "archived", "Archived"

    class Visibility(models.TextChoices):
        PRIVATE = "private", "Private"
        SHARED = "shared", "Shared"
        ROOM = "room", "Room"
        STAFF = "staff", "Staff"
        LLM_ONLY = "llm_only", "LLM only"

    class Scope(models.TextChoices):
        GLOBAL = "global", "Global"
        ACCOUNT = "account", "Account"
        CHARACTER = "character", "Character"
        NPC = "npc", "NPC"
        ROOM = "room", "Room"
        AREA = "area", "Area"
        FACTION = "faction", "Faction"
        CONVERSATION = "conversation", "Conversation"

    class MatchMode(models.TextChoices):
        ANY = "any", "Any"
        ALL = "all", "All"
        REGEX = "regex", "Regex"
        SEMANTIC = "semantic", "Semantic"

    class InsertionMode(models.TextChoices):
        SYSTEM_BLOCK = "system_block", "System block"
        LORE_BLOCK = "lore_block", "Lore block"
        MEMORY_BLOCK = "memory_block", "Memory block"
        BEFORE_PROMPT = "before_prompt", "Before prompt"
        AFTER_PROMPT = "after_prompt", "After prompt"

    class MemoryState(models.TextChoices):
        RAW = "raw", "Raw"
        SUMMARIZED = "summarized", "Summarized"
        PINNED = "pinned", "Pinned"
        SUPERSEDED = "superseded", "Superseded"
        FORGOTTEN = "forgotten", "Forgotten"

    entry_type = models.CharField(max_length=32, choices=EntryType.choices, db_index=True)
    source_type = models.CharField(max_length=32, choices=SourceType.choices, db_index=True)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    visibility = models.CharField(
        max_length=32, choices=Visibility.choices, default=Visibility.SHARED, db_index=True
    )
    scope = models.CharField(max_length=32, choices=Scope.choices, default=Scope.GLOBAL, db_index=True)

    title = models.CharField(max_length=255, blank=True)
    body = models.TextField()
    summary = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    keys = models.JSONField(default=list, blank=True)
    secondary_keys = models.JSONField(default=list, blank=True)
    match_mode = models.CharField(max_length=32, choices=MatchMode.choices, default=MatchMode.ANY)
    always_on = models.BooleanField(default=False, db_index=True)
    condition = models.JSONField(default=dict, blank=True)

    priority = models.IntegerField(default=0, db_index=True)
    importance = models.IntegerField(default=0, db_index=True)
    confidence = models.FloatField(default=1.0)
    token_estimate = models.IntegerField(default=0)
    include_in_context = models.BooleanField(default=True, db_index=True)
    insertion_mode = models.CharField(
        max_length=32, choices=InsertionMode.choices, default=InsertionMode.LORE_BLOCK
    )
    insertion_depth = models.IntegerField(default=0)

    account = models.ForeignKey(
        "accounts.AccountDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="llmstore_entries"
    )
    character = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="llmstore_character_entries"
    )
    actor = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="llmstore_actor_entries"
    )
    target = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="llmstore_target_entries"
    )
    location = models.ForeignKey(
        "objects.ObjectDB", null=True, blank=True, on_delete=models.SET_NULL, related_name="llmstore_location_entries"
    )

    conversation_id = models.CharField(max_length=64, blank=True, db_index=True)
    turn_index = models.IntegerField(null=True, blank=True)
    memory_state = models.CharField(
        max_length=32, choices=MemoryState.choices, default=MemoryState.RAW, db_index=True
    )
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children")
    content_hash = models.CharField(max_length=64, blank=True, db_index=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ["-priority", "-importance", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["content_hash"],
                condition=Q(status="active") & ~Q(content_hash=""),
                name="llmstore_active_content_hash_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["entry_type", "status"]),
            models.Index(fields=["scope", "status"]),
            models.Index(fields=["include_in_context", "status"]),
            models.Index(fields=["character", "created_at"]),
            models.Index(fields=["target", "created_at"]),
            models.Index(fields=["location", "created_at"]),
            models.Index(fields=["conversation_id", "turn_index"]),
        ]

    def __str__(self):
        label = self.title or self.body[:40]
        return f"{self.entry_type}: {label}"


class ContextBlueprint(models.Model):
    """Purpose-specific, Builder-editable context composition."""

    purpose = models.CharField(max_length=96, unique=True, db_index=True)
    enabled = models.BooleanField(default=True, db_index=True)
    token_budget = models.PositiveIntegerField(default=0)
    providers = models.JSONField(default=list, blank=True)
    system_prompt = models.TextField(blank=True)
    prompt_prefix = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    revision = models.PositiveBigIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["purpose"]

    def __str__(self):
        return f"{self.purpose} (rev {self.revision})"


class ContextBlueprintChange(models.Model):
    """Append-only audit record for a ContextBlueprint mutation."""

    blueprint = models.ForeignKey(
        ContextBlueprint,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="changes",
    )
    purpose = models.CharField(max_length=96, db_index=True)
    revision = models.PositiveBigIntegerField()
    before = models.JSONField(default=dict, blank=True)
    after = models.JSONField(default=dict, blank=True)
    actor_ref = models.CharField(max_length=255, blank=True)
    reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.purpose} revision {self.revision}"
