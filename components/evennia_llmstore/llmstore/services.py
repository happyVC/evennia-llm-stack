from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .models import LLMStore


AUTO_MEMORY_ENTRY_TYPES = {
    LLMStore.EntryType.MEMORY_EVENT,
    LLMStore.EntryType.MEMORY_SUMMARY,
    LLMStore.EntryType.CHARACTER_LORE,
}

LORE_ENTRY_TYPES = {
    LLMStore.EntryType.WORLD_LORE,
    LLMStore.EntryType.LOCATION_LORE,
    LLMStore.EntryType.FACTION_LORE,
    LLMStore.EntryType.RULE_LORE,
    LLMStore.EntryType.CHARACTER_LORE,
}

MEMORY_ENTRY_TYPES = {
    LLMStore.EntryType.MEMORY_EVENT,
    LLMStore.EntryType.MEMORY_SUMMARY,
    LLMStore.EntryType.MANUAL_NOTE,
    LLMStore.EntryType.CHARACTER_LORE,
}

DEMO_LORE_TITLE = "Example Harbor Beacon"
DEMO_LORE_BODY = (
    "Example Harbor has an old signal beacon. Local archivists record promises "
    "spoken beside it in the public ledger."
)
DEMO_LORE_KEYS = ["Example Harbor", "Harbor Beacon", "promise", "beacon"]


class LLMStoreValidationError(ValueError):
    pass


@dataclass(frozen=True)
class MemoryWriteResult:
    entry: LLMStore | None
    accepted: bool
    reason: str


def is_builder(caller) -> bool:
    account = getattr(caller, "account", None)
    return bool(
        getattr(caller, "check_permstring", lambda perm: False)("Builder")
        or (account and getattr(account, "check_permstring", lambda perm: False)("Builder"))
    )


def normalize_terms(value: str | None) -> list[str]:
    if not value:
        return []
    terms = []
    for raw in value.replace(",", " ").split():
        term = raw.strip().lower()
        if term and term not in terms:
            terms.append(term)
    return terms


def make_content_hash(
    *,
    entry_type: str,
    body: str,
    scope: str = "",
    target=None,
    character=None,
    location=None,
) -> str:
    parts = [
        entry_type,
        scope or "",
        str(getattr(target, "id", "") or ""),
        str(getattr(character, "id", "") or ""),
        str(getattr(location, "id", "") or ""),
        body.strip().lower(),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def create_entry(**kwargs) -> LLMStore:
    body = kwargs.get("body", "")
    if not body or not body.strip():
        raise LLMStoreValidationError("LLMStore entries require body text.")
    kwargs["body"] = body.strip()
    kwargs.setdefault("content_hash", make_content_hash(**{
        "entry_type": kwargs.get("entry_type", ""),
        "body": kwargs["body"],
        "scope": kwargs.get("scope", ""),
        "target": kwargs.get("target"),
        "character": kwargs.get("character"),
        "location": kwargs.get("location"),
    }))
    if kwargs["content_hash"]:
        existing = LLMStore.objects.filter(content_hash=kwargs["content_hash"], status=LLMStore.Status.ACTIVE).first()
        if existing:
            return existing
        try:
            with transaction.atomic():
                return LLMStore.objects.create(**kwargs)
        except IntegrityError:
            # A concurrent writer may win between the read and insert. The
            # conditional database constraint makes that race exactly-once.
            existing = LLMStore.objects.filter(
                content_hash=kwargs["content_hash"], status=LLMStore.Status.ACTIVE
            ).first()
            if existing:
                return existing
            raise
    return LLMStore.objects.create(**kwargs)


def create_manual_note(caller, body: str, target=None) -> LLMStore:
    return create_entry(
        entry_type=LLMStore.EntryType.MANUAL_NOTE,
        source_type=LLMStore.SourceType.AUTHORED,
        visibility=LLMStore.Visibility.PRIVATE if target is None else LLMStore.Visibility.SHARED,
        scope=LLMStore.Scope.CHARACTER,
        title="Manual memory",
        body=body,
        importance=70,
        confidence=1.0,
        insertion_mode=LLMStore.InsertionMode.MEMORY_BLOCK,
        account=getattr(caller, "account", None),
        character=caller,
        actor=caller,
        target=target,
        location=getattr(caller, "location", None),
        metadata={"created_by_command": "remember"},
    )


def create_world_lore(*, title: str, body: str, keys: list[str] | None = None, scope: str = LLMStore.Scope.GLOBAL) -> LLMStore:
    return create_entry(
        entry_type=LLMStore.EntryType.WORLD_LORE,
        source_type=LLMStore.SourceType.AUTHORED,
        visibility=LLMStore.Visibility.SHARED,
        scope=scope,
        title=title,
        body=body,
        keys=keys or [],
        priority=50,
        confidence=1.0,
        insertion_mode=LLMStore.InsertionMode.LORE_BLOCK,
        metadata={"created_by_command": "lore/create"},
    )


def ensure_demo_world_lore() -> LLMStore:
    entry, _ = LLMStore.objects.update_or_create(
        title=DEMO_LORE_TITLE,
        entry_type=LLMStore.EntryType.WORLD_LORE,
        defaults={
            "source_type": LLMStore.SourceType.AUTHORED,
            "status": LLMStore.Status.ACTIVE,
            "visibility": LLMStore.Visibility.SHARED,
            "scope": LLMStore.Scope.GLOBAL,
            "body": DEMO_LORE_BODY,
            "keys": DEMO_LORE_KEYS,
            "priority": 50,
            "confidence": 1.0,
            "include_in_context": True,
            "insertion_mode": LLMStore.InsertionMode.LORE_BLOCK,
            "metadata": {"demo": True},
            "content_hash": make_content_hash(
                entry_type=LLMStore.EntryType.WORLD_LORE,
                scope=LLMStore.Scope.GLOBAL,
                body=DEMO_LORE_BODY,
            ),
        },
    )
    return entry


def search_entries(query: str, *, entry_types: set[str] | None = None, limit: int = 10):
    query = (query or "").strip()
    entries = active_entries()
    if entry_types:
        entries = entries.filter(entry_type__in=entry_types)
    if query:
        entries = entries.filter(Q(title__icontains=query) | Q(body__icontains=query) | Q(summary__icontains=query))
    results = list(entries[: max(limit * 3, limit)])
    if query:
        terms = normalize_terms(query)
        key_hits = [
            entry
            for entry in active_entries().filter(entry_type__in=entry_types or LORE_ENTRY_TYPES)
            if _keys_match(entry, terms)
        ]
        by_id = {entry.id: entry for entry in results}
        for entry in key_hits:
            by_id.setdefault(entry.id, entry)
        results = list(by_id.values())
    return sorted(results, key=lambda entry: (-entry.priority, -entry.importance, entry.title or ""))[:limit]


def active_entries():
    now = timezone.now()
    return LLMStore.objects.filter(
        status=LLMStore.Status.ACTIVE,
    ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))


def apply_memory_write(data: dict[str, Any], *, actor=None, location=None) -> MemoryWriteResult:
    entry_type = data.get("entry_type")
    if entry_type not in AUTO_MEMORY_ENTRY_TYPES:
        return MemoryWriteResult(None, False, f"automatic writes cannot create {entry_type!r}")
    evidence_ids = data.get("evidence_ids") or []
    if not evidence_ids:
        return MemoryWriteResult(None, False, "automatic writes require evidence_ids")
    confidence = float(data.get("confidence", 0.0))
    if confidence < 0.4:
        return MemoryWriteResult(None, False, "confidence below 0.4")
    body = str(data.get("body", "")).strip()
    if not body:
        return MemoryWriteResult(None, False, "body is required")

    target = data.get("target")
    character = data.get("character") or actor
    entry = create_entry(
        entry_type=entry_type,
        source_type=LLMStore.SourceType.INFERRED,
        visibility=LLMStore.Visibility.SHARED,
        scope=data.get("scope", LLMStore.Scope.CHARACTER),
        title=data.get("title", "Inferred memory"),
        body=body,
        importance=int(data.get("importance", 50)),
        confidence=confidence,
        insertion_mode=LLMStore.InsertionMode.MEMORY_BLOCK,
        character=character,
        actor=actor,
        target=target,
        location=location,
        metadata={
            "extractor": data.get("extractor", "runtime_agent"),
            "evidence_ids": evidence_ids,
            "reason": data.get("reason", ""),
        },
    )
    return MemoryWriteResult(entry, True, "accepted")


def apply_generated_memory(
    data: dict[str, Any],
    *,
    actor,
    source_namespace: str,
    source_ref: str,
    request_id: int,
) -> MemoryWriteResult:
    """Validate evidence ownership and atomically create one generated memory event."""

    if actor is None or not getattr(actor, "id", None):
        return MemoryWriteResult(None, False, "generated memory requires a persisted actor")
    source_namespace = str(source_namespace or "").strip()
    source_ref = str(source_ref or "").strip()
    if not source_namespace.startswith("llmagent.memory:"):
        return MemoryWriteResult(None, False, "generated memory requires llmagent.memory source namespace")
    if not source_ref:
        return MemoryWriteResult(None, False, "generated memory requires source_ref")
    if data.get("entry_type") != LLMStore.EntryType.MEMORY_EVENT:
        return MemoryWriteResult(None, False, "generated memory may only create memory_event")
    try:
        evidence_ids = [int(value) for value in (data.get("evidence_ids") or [])]
        target_id = int(data["target_id"]) if data.get("target_id") else None
        location_id = int(data["location_id"]) if data.get("location_id") else None
        request_id = int(request_id)
    except (TypeError, ValueError):
        return MemoryWriteResult(None, False, "generated memory identifiers must be integers")
    if not evidence_ids:
        return MemoryWriteResult(None, False, "generated memory requires evidence")
    from activity.models import ActivityEvent
    from evennia.objects.models import ObjectDB

    events = list(ActivityEvent.objects.filter(id__in=evidence_ids).order_by("id"))
    if len(events) != len(evidence_ids):
        return MemoryWriteResult(None, False, "generated memory evidence is missing or duplicated")
    for event in events:
        if actor.id not in {event.actor_id, event.target_id, event.receiver_id}:
            return MemoryWriteResult(None, False, "generated memory evidence is unrelated to actor")
    target = ObjectDB.objects.filter(id=target_id).first() if target_id else None
    location = ObjectDB.objects.filter(id=location_id).first() if location_id else None
    if target_id and target is None:
        return MemoryWriteResult(None, False, "generated memory target does not exist")
    if location_id and location is None:
        return MemoryWriteResult(None, False, "generated memory location does not exist")
    participant_ids = {
        value
        for event in events
        for value in (event.actor_id, event.target_id, event.receiver_id)
        if value
    }
    location_ids = {event.location_id for event in events if event.location_id}
    if target_id and int(target_id) not in participant_ids:
        return MemoryWriteResult(None, False, "generated memory target is absent from evidence")
    if location_id and int(location_id) not in location_ids:
        return MemoryWriteResult(None, False, "generated memory location is absent from evidence")
    body = " ".join(str(data.get("body") or "").split())
    if not body:
        return MemoryWriteResult(None, False, "generated memory body is required")
    confidence = max(0.0, min(1.0, float(data.get("confidence", 0.0))))
    importance = max(0, min(100, int(data.get("importance", 50))))
    keys = []
    for value in data.get("keys") or []:
        key = str(value).strip()[:80]
        if key and key not in keys:
            keys.append(key)
    with transaction.atomic():
        entry = create_entry(
            entry_type=LLMStore.EntryType.MEMORY_EVENT,
            source_type=(
                LLMStore.SourceType.INFERRED
                if data.get("kind") == "reflection"
                else LLMStore.SourceType.OBSERVED
            ),
            visibility=LLMStore.Visibility.LLM_ONLY,
            scope=LLMStore.Scope.CHARACTER,
            title=f"Memory: {str(data.get('kind') or 'event').replace('_', ' ')}",
            body=body,
            keys=keys,
            priority=importance,
            importance=importance,
            confidence=confidence,
            insertion_mode=LLMStore.InsertionMode.MEMORY_BLOCK,
            character=actor,
            actor=actor,
            target=target,
            location=location,
            memory_state=LLMStore.MemoryState.RAW,
            metadata={
                "extractor": "llmagent.memory",
                "source_namespace": source_namespace,
                "source_ref": source_ref,
                "request_id": request_id,
                "evidence_ids": evidence_ids,
                "kind": str(data.get("kind") or "event"),
                "durability": str(data.get("durability") or "temporary"),
            },
        )
    return MemoryWriteResult(entry, True, "accepted")


def rebuild_generated_summary(*, actor, source_namespace: str, interval: int = 7) -> LLMStore | None:
    """Rebuild a pinned summary from episodic memories at exact interval boundaries."""

    interval = max(2, int(interval or 7))
    events = LLMStore.objects.filter(
        entry_type=LLMStore.EntryType.MEMORY_EVENT,
        status=LLMStore.Status.ACTIVE,
        actor=actor,
        metadata__source_namespace=source_namespace,
    ).order_by("-created_at", "-id")
    count = events.count()
    generation = count // interval
    existing_summaries = LLMStore.objects.filter(
        entry_type=LLMStore.EntryType.MEMORY_SUMMARY,
        actor=actor,
        metadata__source_namespace=source_namespace,
    ).count()
    if generation <= existing_summaries:
        return None
    recent = list(events[:interval])
    body = "Recent durable experiences:\n" + "\n".join(f"- {entry.body}" for entry in reversed(recent))
    with transaction.atomic():
        LLMStore.objects.filter(
            entry_type=LLMStore.EntryType.MEMORY_SUMMARY,
            status=LLMStore.Status.ACTIVE,
            actor=actor,
            metadata__source_namespace=source_namespace,
        ).update(memory_state=LLMStore.MemoryState.SUPERSEDED)
        return create_entry(
            entry_type=LLMStore.EntryType.MEMORY_SUMMARY,
            source_type=LLMStore.SourceType.INFERRED,
            visibility=LLMStore.Visibility.LLM_ONLY,
            scope=LLMStore.Scope.CHARACTER,
            title="Current memory summary",
            body=body,
            priority=90,
            importance=90,
            confidence=min(entry.confidence for entry in recent),
            insertion_mode=LLMStore.InsertionMode.MEMORY_BLOCK,
            character=actor,
            actor=actor,
            memory_state=LLMStore.MemoryState.PINNED,
            parent=recent[0],
            metadata={
                "extractor": "llmagent.memory.summary",
                "source_namespace": source_namespace,
                "source_event_ids": [entry.id for entry in reversed(recent)],
                "generation": generation,
            },
        )


def _keys_match(entry: LLMStore, terms: list[str]) -> bool:
    if not terms:
        return False
    keys = [str(key).lower() for key in (entry.keys or []) + (entry.secondary_keys or [])]
    if not keys:
        return False
    if entry.match_mode == LLMStore.MatchMode.ALL:
        return all(any(term in key or key in term for key in keys) for term in terms)
    return any(term in key or key in term for key in keys for term in terms)
