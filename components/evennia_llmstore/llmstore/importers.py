from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import LLMStore
from .schemas import LLMStorePackValidationError, normalize_pack
from .services import LLMStoreValidationError, create_entry, make_content_hash


@dataclass(slots=True)
class PackImportReport:
    created: int = 0
    updated: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def import_pack(data_or_path: dict[str, Any] | str | Path) -> PackImportReport:
    data = _load_pack_data(data_or_path)
    pack = normalize_pack(data)
    report = PackImportReport()

    for entry_data in pack["entries"]:
        try:
            _upsert_entry(entry_data, report)
        except (LLMStorePackValidationError, LLMStoreValidationError, ValueError, TypeError) as err:
            report.skipped += 1
            source_id = entry_data.get("source_id", "<unknown>") if isinstance(entry_data, dict) else "<unknown>"
            report.errors.append(f"{source_id}: {err}")
    return report


def _load_pack_data(data_or_path: dict[str, Any] | str | Path) -> dict[str, Any]:
    if isinstance(data_or_path, dict):
        return data_or_path
    path = Path(data_or_path)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as err:
        raise LLMStorePackValidationError(f"Could not read pack file: {err}") from err
    except json.JSONDecodeError as err:
        raise LLMStorePackValidationError(f"Pack JSON could not be parsed: {err}") from err


def _upsert_entry(data: dict[str, Any], report: PackImportReport) -> LLMStore:
    source_id = data["source_id"]
    existing = LLMStore.objects.filter(metadata__source_id=source_id).first()
    fields = _model_fields(data)
    if existing:
        _update_entry(existing, fields)
        report.updated += 1
        return existing

    fields["content_hash"] = make_content_hash(
        entry_type=fields["entry_type"],
        body=fields["body"],
        scope=fields["scope"],
    )
    entry = create_entry(**fields)
    changed = _update_entry(entry, fields)
    if changed:
        report.updated += 1
    else:
        report.created += 1
    return entry


def _update_entry(entry: LLMStore, fields: dict[str, Any]) -> bool:
    changed_fields = []
    for key, value in fields.items():
        if getattr(entry, key) != value:
            setattr(entry, key, value)
            changed_fields.append(key)
    if changed_fields:
        changed_fields.append("updated_at")
        entry.save(update_fields=changed_fields)
    return bool(changed_fields)


def _model_fields(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "entry_type": data["entry_type"],
        "source_type": data["source_type"],
        "status": data["status"],
        "visibility": data["visibility"],
        "scope": data["scope"],
        "title": data["title"],
        "body": data["body"],
        "summary": data["summary"],
        "metadata": data["metadata"],
        "keys": data["keys"],
        "secondary_keys": data["secondary_keys"],
        "match_mode": data["match_mode"],
        "always_on": data["always_on"],
        "condition": data["condition"],
        "priority": data["priority"],
        "importance": data["importance"],
        "confidence": data["confidence"],
        "include_in_context": data["include_in_context"],
        "insertion_mode": data["insertion_mode"],
        "insertion_depth": data["insertion_depth"],
        "conversation_id": data["conversation_id"],
        "turn_index": data["turn_index"],
        "memory_state": data["memory_state"],
    }
