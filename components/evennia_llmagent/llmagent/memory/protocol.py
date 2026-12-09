from __future__ import annotations

import json
from typing import Any


MEMORY_SCHEMA_VERSION = "llmstore.memory.generation.v1"
AUTO_KINDS = {"event", "promise", "preference", "relationship_fact"}
ALL_KINDS = sorted(AUTO_KINDS | {"reflection"})


class MemoryProtocolError(ValueError):
    pass


def memory_response_schema(max_entries: int = 3) -> dict:
    episode = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "summary": {"type": "string", "maxLength": 480},
            "kind": {"type": "string", "enum": ALL_KINDS},
            "importance": {"type": "integer", "minimum": 0, "maximum": 100},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "evidence_event_ids": {
                "type": "array",
                "minItems": 1,
                "maxItems": 5,
                "items": {"type": "integer", "minimum": 1},
            },
            "target_id": {"type": ["integer", "null"], "minimum": 1},
            "location_id": {"type": ["integer", "null"], "minimum": 1},
            "keys": {
                "type": "array",
                "maxItems": 8,
                "items": {"type": "string", "maxLength": 80},
            },
            "durability": {"type": "string", "enum": ["temporary", "stable"]},
        },
        "required": [
            "summary",
            "kind",
            "importance",
            "confidence",
            "evidence_event_ids",
            "target_id",
            "location_id",
            "keys",
            "durability",
        ],
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "version": {"type": "string", "enum": [MEMORY_SCHEMA_VERSION]},
            "episodes": {"type": "array", "maxItems": max(0, int(max_entries)), "items": episode},
        },
        "required": ["version", "episodes"],
    }


def parse_memory_response(content: str, *, allowed_event_ids: set[int], max_entries: int = 3) -> dict[str, Any]:
    raw = str(content or "").strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as err:
        raise MemoryProtocolError(f"memory response is not valid JSON: {err.msg}") from None
    if (
        not isinstance(data, dict)
        or set(data) != {"version", "episodes"}
        or data.get("version") != MEMORY_SCHEMA_VERSION
    ):
        raise MemoryProtocolError("unsupported memory response version")
    episodes = data.get("episodes")
    if not isinstance(episodes, list) or len(episodes) > max(0, int(max_entries)):
        raise MemoryProtocolError("memory response has an invalid episode list")
    normalized = []
    required_episode_fields = {
        "summary",
        "kind",
        "importance",
        "confidence",
        "evidence_event_ids",
        "target_id",
        "location_id",
        "keys",
        "durability",
    }
    for item in episodes:
        if not isinstance(item, dict) or set(item) != required_episode_fields:
            raise MemoryProtocolError("memory episode must be an object")
        if not isinstance(item["summary"], str) or not isinstance(item["kind"], str):
            raise MemoryProtocolError("memory episode summary or kind is invalid")
        summary = " ".join(item["summary"].split())
        kind = item["kind"].strip()
        raw_event_ids = item["evidence_event_ids"]
        if not isinstance(raw_event_ids, list) or any(
            isinstance(value, bool) or not isinstance(value, int) for value in raw_event_ids
        ):
            raise MemoryProtocolError("memory episode evidence ids must be integers")
        event_ids = list(raw_event_ids)
        if not summary or len(summary) > 480 or kind not in ALL_KINDS:
            raise MemoryProtocolError("memory episode summary or kind is invalid")
        if (
            not event_ids
            or len(event_ids) > 5
            or len(event_ids) != len(set(event_ids))
            or any(event_id not in allowed_event_ids for event_id in event_ids)
        ):
            raise MemoryProtocolError("memory episode cites missing or out-of-snapshot evidence")
        raw_keys = item["keys"]
        if (
            not isinstance(raw_keys, list)
            or len(raw_keys) > 8
            or any(not isinstance(value, str) or len(value) > 80 for value in raw_keys)
        ):
            raise MemoryProtocolError("memory episode keys are invalid")
        keys = []
        for value in raw_keys:
            key = value.strip()
            if key and key not in keys:
                keys.append(key)
        importance = item["importance"]
        confidence = item["confidence"]
        if (
            isinstance(importance, bool)
            or not isinstance(importance, int)
            or not 0 <= importance <= 100
        ):
            raise MemoryProtocolError("memory episode importance is invalid")
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not 0.0 <= float(confidence) <= 1.0
        ):
            raise MemoryProtocolError("memory episode confidence is invalid")
        durability = item["durability"]
        if durability not in {"temporary", "stable"}:
            raise MemoryProtocolError("memory episode durability is invalid")
        target_id = _optional_positive_int(item.get("target_id"), "target_id")
        location_id = _optional_positive_int(item.get("location_id"), "location_id")
        normalized.append(
            {
                "summary": summary,
                "kind": kind,
                "importance": importance,
                "confidence": float(confidence),
                "evidence_event_ids": event_ids,
                "target_id": target_id,
                "location_id": location_id,
                "keys": keys,
                "durability": durability,
            }
        )
    return {"version": MEMORY_SCHEMA_VERSION, "episodes": normalized}


def _optional_positive_int(value, field_name: str) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise MemoryProtocolError(f"{field_name} must be a positive integer or null")
    try:
        normalized = int(value)
    except (TypeError, ValueError):
        raise MemoryProtocolError(f"{field_name} must be a positive integer or null") from None
    if normalized < 1:
        raise MemoryProtocolError(f"{field_name} must be a positive integer or null")
    return normalized
