"""RP Authority: State adapter interface.

Stack-level interface. Host projects implement concrete adapters.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from .types import (
    AuthorityProfile,
    CheckResult,
    CheckSpec,
    ParticipantProfile,
    ResolutionOutcome,
    RuntimeStateSnapshot,
)


class RPStateAuthorityAdapter(ABC):
    """Host-provided bridge between authoritative server state and the RP pipeline.

    The adapter owns:
      - Reading current state per actor
      - Computing available affordances (legal actions) per actor
      - Validating actions against constraints
      - Validating and atomically applying state patches
      - Producing visibility-filtered public/private views
    """

    @abstractmethod
    def snapshot(self, scene_id: int, participant_ids: list[int], profile: AuthorityProfile) -> dict[int, RuntimeStateSnapshot]:
        """Return RuntimeStateSnapshot for each participant at current revision."""

    @abstractmethod
    def affordances(self, snapshot: RuntimeStateSnapshot) -> list[str]:
        """Return the list of legal action_ids for this actor given current state."""

    @abstractmethod
    def validate_action(self, snapshot: RuntimeStateSnapshot, action_id: str, parameters: dict[str, Any]) -> list[str]:
        """Return list of violations (empty = valid)."""

    @abstractmethod
    def validate_patch(self, snapshot_revision: int, patch: dict[str, Any]) -> bool:
        """Check that a state_patch is legal and consistent."""

    @abstractmethod
    def apply_patch(self, snapshot_revision: int, patch: dict[str, Any], idempotency_key: str) -> int:
        """Atomically apply a validated patch. Returns new revision."""

    @abstractmethod
    def public_view(self, snapshot: RuntimeStateSnapshot, viewer_id: int) -> dict[str, Any]:
        """Return the subset of state visible to viewer."""

    @abstractmethod
    def private_view(self, snapshot: RuntimeStateSnapshot) -> dict[str, Any]:
        """Return private-side state (for the actor only)."""

    def detailed_state(self, actor_id: int) -> dict[str, Any]:
        """Return optional host-specific state for renderer context."""
        return {"actor_id": actor_id}


class StubStateAdapter(RPStateAuthorityAdapter):
    """No-op adapter for scenes without custom state."""

    def snapshot(self, scene_id, participant_ids, profile):
        return {pid: RuntimeStateSnapshot(revision=0, actor_id=pid, affordances=["speech.say"]) for pid in participant_ids}

    def affordances(self, snapshot):
        return snapshot.affordances

    def validate_action(self, snapshot, action_id, parameters):
        if action_id == "speech.say":
            return []
        return ["action_unavailable"]

    def validate_patch(self, snapshot_revision, patch):
        return not patch

    def apply_patch(self, snapshot_revision, patch, idempotency_key):
        return snapshot_revision

    def public_view(self, snapshot, viewer_id):
        return {"position": snapshot.posture}

    def private_view(self, snapshot):
        return {"stamina": snapshot.stamina}
