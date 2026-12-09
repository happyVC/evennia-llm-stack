from __future__ import annotations

from copy import deepcopy
from typing import Any

from .models import LLMStore
from .services import MEMORY_ENTRY_TYPES


PACK_SCHEMA = "llmstore.pack.v1"


class LLMStorePackValidationError(ValueError):
    """Raised when a llmstore pack does not match the supported schema."""


def normalize_pack(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise LLMStorePackValidationError("Pack must be a JSON object.")
    if data.get("schema") != PACK_SCHEMA:
        raise LLMStorePackValidationError(f"Unsupported pack schema: {data.get('schema')!r}")
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise LLMStorePackValidationError("Pack must include an entries list.")

    module = str(data.get("module") or "").strip()
    language = str(data.get("language") or "").strip()
    normalized_entries = [
        normalize_entry(entry, module=module, language=language, index=index)
        for index, entry in enumerate(entries)
    ]
    return {
        "schema": PACK_SCHEMA,
        "module": module,
        "language": language,
        "entries": normalized_entries,
    }


def normalize_entry(entry: dict[str, Any], *, module: str = "", language: str = "", index: int = 0) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise LLMStorePackValidationError(f"Entry #{index + 1} must be a JSON object.")

    source_id = _required_str(entry, "id", index=index)
    entry_type = _choice(entry.get("type"), LLMStore.EntryType.values, "type", index=index)
    title = _required_str(entry, "title", index=index)
    body = _required_str(entry, "prompt", index=index)
    tags = entry.get("tags") or {}
    if not isinstance(tags, dict):
        raise LLMStorePackValidationError(f"Entry {source_id}: tags must be an object.")

    triggers = _string_list(tags.get("triggers"))
    if not triggers:
        raise LLMStorePackValidationError(f"Entry {source_id}: tags.triggers must include at least one value.")

    activation = entry.get("activation") or {}
    placement = entry.get("placement") or {}
    source = entry.get("source") or {}
    memory = entry.get("memory") or {}
    if not isinstance(activation, dict):
        raise LLMStorePackValidationError(f"Entry {source_id}: activation must be an object.")
    if not isinstance(placement, dict):
        raise LLMStorePackValidationError(f"Entry {source_id}: placement must be an object.")
    if not isinstance(source, dict):
        raise LLMStorePackValidationError(f"Entry {source_id}: source must be an object.")
    if not isinstance(memory, dict):
        raise LLMStorePackValidationError(f"Entry {source_id}: memory must be an object.")

    insertion_mode = placement.get("slot") or _default_insertion_mode(entry_type)
    normalized = {
        "source_id": source_id,
        "entry_type": entry_type,
        "source_type": _choice(
            source.get("type") or LLMStore.SourceType.IMPORTED,
            LLMStore.SourceType.values,
            "source.type",
            index=index,
        ),
        "status": LLMStore.Status.ACTIVE,
        "visibility": _choice(
            entry.get("visibility") or tags.get("visibility") or LLMStore.Visibility.SHARED,
            LLMStore.Visibility.values,
            "visibility",
            index=index,
        ),
        "scope": _choice(tags.get("scope") or LLMStore.Scope.GLOBAL, LLMStore.Scope.values, "tags.scope", index=index),
        "title": title,
        "body": body,
        "summary": str(entry.get("summary") or "").strip(),
        "keys": triggers,
        "secondary_keys": _string_list(tags.get("secondary")),
        "match_mode": _choice(
            activation.get("mode") or LLMStore.MatchMode.ANY,
            LLMStore.MatchMode.values,
            "activation.mode",
            index=index,
        ),
        "always_on": bool(activation.get("always_on", False)),
        "condition": deepcopy(activation.get("conditions") or {}),
        "priority": int(placement.get("priority", 0) or 0),
        "importance": int(placement.get("importance", 0) or 0),
        "confidence": float(source.get("confidence", 1.0) or 1.0),
        "include_in_context": bool(placement.get("include_in_context", True)),
        "insertion_mode": _choice(insertion_mode, LLMStore.InsertionMode.values, "placement.slot", index=index),
        "insertion_depth": int(placement.get("depth", 0) or 0),
        "memory_state": _choice(
            memory.get("state") or LLMStore.MemoryState.RAW,
            LLMStore.MemoryState.values,
            "memory.state",
            index=index,
        ),
        "conversation_id": str(memory.get("conversation_id") or "").strip(),
        "turn_index": memory.get("turn_index"),
        "metadata": {
            "source_id": source_id,
            "module": module,
            "language": language,
            "tags": {
                "topics": _string_list(tags.get("topics")),
                "locations": _string_list(tags.get("locations")),
                "characters": _string_list(tags.get("characters")),
                "factions": _string_list(tags.get("factions")),
            },
            "cacheable": bool(placement.get("cacheable", False)),
            "memory": deepcopy(memory),
            "raw_entry": deepcopy(entry),
        },
    }
    if normalized["turn_index"] is not None:
        normalized["turn_index"] = int(normalized["turn_index"])
    if normalized["entry_type"] not in MEMORY_ENTRY_TYPES:
        normalized["memory_state"] = LLMStore.MemoryState.RAW
    return normalized


def _required_str(entry: dict[str, Any], field: str, *, index: int) -> str:
    value = entry.get(field)
    if not isinstance(value, str) or not value.strip():
        raise LLMStorePackValidationError(f"Entry #{index + 1}: {field} is required.")
    return value.strip()


def _choice(value: Any, valid: list[str], field: str, *, index: int) -> str:
    normalized = str(value or "").strip().lower()
    if normalized not in valid:
        raise LLMStorePackValidationError(f"Entry #{index + 1}: invalid {field}: {value!r}")
    return normalized


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _default_insertion_mode(entry_type: str) -> str:
    return LLMStore.InsertionMode.MEMORY_BLOCK if entry_type in MEMORY_ENTRY_TYPES else LLMStore.InsertionMode.LORE_BLOCK
