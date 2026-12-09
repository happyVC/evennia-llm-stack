from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any


_FACT_KEYS = {
    "fact_id",
    "kind",
    "actor_id",
    "target_ids",
    "scope_id",
    "origin_input_seq",
    "signals",
    "payload",
    "occurred_at",
}


@dataclass(frozen=True, slots=True)
class SceneMemberSpec:
    object: Any
    role: str = "actor"
    presence: str = "local"
    can_submit: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CanonicalFact:
    fact_id: str
    kind: str
    actor_id: int | None
    target_ids: tuple[int, ...]
    scope_id: int
    origin_input_seq: int
    signals: dict[str, Any] = field(default_factory=dict)
    payload: dict[str, Any] = field(default_factory=dict)
    occurred_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "fact_id": self.fact_id,
            "kind": self.kind,
            "actor_id": self.actor_id,
            "target_ids": list(self.target_ids),
            "scope_id": self.scope_id,
            "origin_input_seq": self.origin_input_seq,
            "signals": dict(self.signals),
            "payload": dict(self.payload),
            "occurred_at": self.occurred_at,
        }

    @classmethod
    def from_value(cls, value: CanonicalFact | dict[str, Any]) -> CanonicalFact:
        if isinstance(value, cls):
            return value
        if not isinstance(value, dict):
            raise ValueError("Canonical facts must be CanonicalFact or object values.")
        unknown = set(value) - _FACT_KEYS
        missing = _FACT_KEYS - set(value)
        if unknown or missing:
            raise ValueError(
                "Invalid canonical fact fields: "
                f"missing={sorted(missing)} unknown={sorted(unknown)}"
            )
        fact_id = _bounded_text(value["fact_id"], "fact_id", 160)
        kind = _bounded_text(value["kind"], "kind", 96)
        actor_id = value["actor_id"]
        if actor_id is not None:
            actor_id = _positive_int(actor_id, "actor_id")
        target_ids = _id_tuple(value["target_ids"], "target_ids")
        scope_id = _positive_int(value["scope_id"], "scope_id")
        origin_input_seq = _nonnegative_int(
            value["origin_input_seq"],
            "origin_input_seq",
        )
        signals = _bounded_object(value["signals"], "signals")
        payload = _bounded_object(value["payload"], "payload")
        occurred_at = _bounded_text(
            value["occurred_at"],
            "occurred_at",
            64,
            allow_empty=True,
        )
        return cls(
            fact_id=fact_id,
            kind=kind,
            actor_id=actor_id,
            target_ids=target_ids,
            scope_id=scope_id,
            origin_input_seq=origin_input_seq,
            signals=signals,
            payload=payload,
            occurred_at=occurred_at,
        )


@dataclass(frozen=True, slots=True)
class ObservationFact:
    fact_id: str
    kind: str
    modalities: tuple[str, ...]
    actor_id: int | None = None
    target_ids: tuple[int, ...] = ()
    located: bool = False
    understood: bool = False
    payload: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "fact_id": self.fact_id,
            "kind": self.kind,
            "modalities": list(self.modalities),
            "actor_id": self.actor_id,
            "target_ids": list(self.target_ids),
            "located": bool(self.located),
            "understood": bool(self.understood),
            "payload": dict(self.payload),
        }


@dataclass(frozen=True, slots=True)
class ObservationView:
    observer_id: int
    beat_id: int
    facts: tuple[ObservationFact, ...] = ()
    modalities: tuple[str, ...] = ()
    identified_entities: tuple[int, ...] = ()
    redactions: tuple[str, ...] = ()
    context: dict[str, Any] = field(default_factory=dict)

    def hash_payload(self) -> dict[str, Any]:
        """Return the audience-equivalence payload without observer identity."""

        return {
            "version": "rp.observation.v1",
            "beat_id": self.beat_id,
            "facts": [fact.as_dict() for fact in self.facts],
            "modalities": list(self.modalities),
            "identified_entities": list(self.identified_entities),
            "redactions": list(self.redactions),
            "context": dict(self.context),
        }

    def as_dict(self) -> dict[str, Any]:
        value = self.hash_payload()
        value["observer_id"] = self.observer_id
        return value

    @property
    def view_hash(self) -> str:
        encoded = json.dumps(
            self.hash_payload(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


def validate_observation_view(
    value: ObservationView,
    *,
    observer_id: int,
    beat_id: int,
    allowed_fact_ids: set[str],
) -> ObservationView:
    if not isinstance(value, ObservationView):
        raise ValueError("PerceptionPolicy must return ObservationView.")
    if value.observer_id != observer_id or value.beat_id != beat_id:
        raise ValueError("ObservationView observer or beat does not match projection request.")
    seen = set()
    for fact in value.facts:
        if not isinstance(fact, ObservationFact):
            raise ValueError("ObservationView facts must be ObservationFact values.")
        if fact.fact_id not in allowed_fact_ids:
            raise ValueError(f"ObservationView references unauthorized fact {fact.fact_id}.")
        if fact.fact_id in seen:
            raise ValueError(f"ObservationView duplicates fact {fact.fact_id}.")
        seen.add(fact.fact_id)
    return value


def _bounded_text(value, field_name, maximum, *, allow_empty=False):
    text = str(value or "").strip()
    if (not text and not allow_empty) or len(text) > maximum or "\ufffd" in text:
        raise ValueError(f"Invalid {field_name}.")
    return text


def _positive_int(value, field_name):
    try:
        parsed = int(value)
    except (TypeError, ValueError) as err:
        raise ValueError(f"{field_name} must be an integer.") from err
    if parsed < 1:
        raise ValueError(f"{field_name} must be positive.")
    return parsed


def _nonnegative_int(value, field_name):
    try:
        parsed = int(value)
    except (TypeError, ValueError) as err:
        raise ValueError(f"{field_name} must be an integer.") from err
    if parsed < 0:
        raise ValueError(f"{field_name} must be nonnegative.")
    return parsed


def _id_tuple(value, field_name):
    if not isinstance(value, (list, tuple)) or len(value) > 32:
        raise ValueError(f"{field_name} must be a bounded list.")
    parsed = tuple(_positive_int(item, field_name) for item in value)
    if len(parsed) != len(set(parsed)):
        raise ValueError(f"{field_name} contains duplicates.")
    return parsed


def _bounded_object(value, field_name):
    if not isinstance(value, dict) or len(value) > 32:
        raise ValueError(f"{field_name} must be a bounded object.")
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
    if len(encoded) > 12000 or "\ufffd" in encoded:
        raise ValueError(f"{field_name} exceeds its safe bound.")
    return dict(value)
