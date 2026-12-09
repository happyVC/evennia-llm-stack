"""RP Authority: Action resolver registry and D20 dice.

Stack level. Host registers resolvers; dice use server RNG.
"""

from __future__ import annotations

import hashlib
import json as _json
import random
from abc import ABC, abstractmethod
from typing import Any

from .types import (
    CheckDegree,
    CheckResult,
    CheckSpec,
    ResolutionOutcome,
    RPProposalIntent,
    RuntimeStateSnapshot,
)


class ResolverError(Exception):
    pass


# ---------------------------------------------------------------------------
# Resolver interface
# ---------------------------------------------------------------------------


class RPActionResolver(ABC):
    """Host-provided resolver for one or more action_ids."""

    action_ids: tuple[str, ...] = ()

    @abstractmethod
    def precheck(
        self, action_id: str, parameters: dict[str, Any], snapshot: RuntimeStateSnapshot
    ) -> list[str]:
        """Return violations. Empty = OK."""

    @abstractmethod
    def build_check(
        self, action_id: str, parameters: dict[str, Any], snapshot: RuntimeStateSnapshot
    ) -> CheckSpec:
        """Build the CheckSpec to be rolled."""

    @abstractmethod
    def resolve(
        self, action_id: str, parameters: dict[str, Any], snapshot: RuntimeStateSnapshot, roll_source: Any
    ) -> ResolutionOutcome:
        """Execute the roll and return outcome including state_patch."""


# ---------------------------------------------------------------------------
# Resolver registry
# ---------------------------------------------------------------------------


class ResolverRegistry:
    """Singleton mapping action_id -> RPActionResolver."""

    def __init__(self):
        self._resolvers: dict[str, RPActionResolver] = {}

    def register(self, resolver: RPActionResolver):
        for action_id in resolver.action_ids:
            if action_id in self._resolvers:
                raise ResolverError(f"Duplicate resolver for {action_id}")
            self._resolvers[action_id] = resolver

    def unregister(self, action_id: str):
        self._resolvers.pop(action_id, None)

    def get(self, action_id: str) -> RPActionResolver | None:
        return self._resolvers.get(action_id)

    def clear(self):
        self._resolvers.clear()


resolver_registry = ResolverRegistry()


# ---------------------------------------------------------------------------
# D20 dice engine
# ---------------------------------------------------------------------------


class D20Engine:
    """Server-authoritative dice roller."""

    def __init__(self, rng: random.Random | None = None):
        self._rng = rng or random.Random()

    def roll(self, advantage: str = "normal", *, rng: random.Random | None = None) -> int:
        rng = rng or self._rng
        if advantage == "advantage":
            return max(self._d20(rng), self._d20(rng))
        elif advantage == "disadvantage":
            return min(self._d20(rng), self._d20(rng))
        return self._d20(rng)

    @staticmethod
    def _d20(rng: random.Random) -> int:
        return rng.randint(1, 20)

    def degree(self, natural_roll: int, total: int, dc: int) -> tuple[CheckDegree, str]:
        if natural_roll == 20:
            return CheckDegree.CRITICAL_SUCCESS, "natural_20"
        if natural_roll == 1:
            return CheckDegree.CRITICAL_FAILURE, "natural_1"
        if total >= dc:
            return CheckDegree.SUCCESS, f"passed ({total} >= {dc})"
        if total >= dc - 3:
            return CheckDegree.PARTIAL, f"partial ({total} vs {dc})"
        return CheckDegree.FAILURE, f"failed ({total} < {dc})"

    def execute(self, spec: CheckSpec, seed: int | None = None) -> CheckResult:
        rng = random.Random(seed) if seed is not None else self._rng
        nat = self.roll(spec.advantage, rng=rng)
        total = nat + spec.modifier
        deg, detail = self.degree(nat, total, spec.dc)
        return CheckResult(
            check_id=spec.check_id,
            natural_roll=nat,
            modifier=spec.modifier,
            total=total,
            dc=spec.dc,
            degree=deg,
            system=spec.system,
        )


d20_engine = D20Engine()


# ---------------------------------------------------------------------------
# Generic proposal resolver (pass-through)
# ---------------------------------------------------------------------------


class SpeechSayResolver(RPActionResolver):
    """Speech proposals pass through without a check."""

    action_ids = ("speech.say",)

    def precheck(self, action_id, parameters, snapshot):
        if snapshot.mobility == "immobilized" and "gagged" in snapshot.conditions:
            return ["gagged"]
        return []

    def build_check(self, action_id, parameters, snapshot):
        return CheckSpec(check_id="speech_auto", dc=0)

    def resolve(self, action_id, parameters, snapshot, roll_source):
        return ResolutionOutcome(
            canonical_actions=[{"action_id": action_id, "parameters": parameters, "allowed": True}],
            accepted_claims=[{"actor_id": snapshot.actor_id, "action_id": action_id, "allowed": True}],
            checks=[],
            resolver_id="speech.say",
        )


resolver_registry.register(SpeechSayResolver())


class PassResolver(RPActionResolver):
    """An explicit no-action proposal is a valid, state-neutral choice."""

    action_ids = ("pass",)

    def precheck(self, action_id, parameters, snapshot):
        return []

    def build_check(self, action_id, parameters, snapshot):
        return CheckSpec(check_id="pass_auto", dc=0)

    def resolve(self, action_id, parameters, snapshot, roll_source):
        return ResolutionOutcome(
            canonical_actions=[{"action_id": "pass", "parameters": parameters, "allowed": True}],
            accepted_claims=[{
                "actor_id": snapshot.actor_id,
                "action_id": "pass",
                "allowed": True,
            }],
            checks=[],
            state_patch=[],
            resolver_id="pass",
        )


resolver_registry.register(PassResolver())


# ---------------------------------------------------------------------------
# Fallback: unknown action
# ---------------------------------------------------------------------------


class FallbackResolver(RPActionResolver):
    """Rejects unknown actions."""

    action_ids = ("__fallback__",)

    def precheck(self, action_id, parameters, snapshot):
        return ["action_unavailable"]

    def build_check(self, action_id, parameters, snapshot):
        return CheckSpec(check_id="fallback", dc=99)

    def resolve(self, action_id, parameters, snapshot, roll_source):
        return ResolutionOutcome(
            canonical_actions=[],
            rejected_claims=[{"action_id": action_id, "reason": "action_unavailable"}],
            resolver_id="fallback",
        )


fallback_resolver = FallbackResolver()


# ---------------------------------------------------------------------------
# Beat resolver pipeline
# ---------------------------------------------------------------------------


def resolve_beat(
    proposals: list[tuple[int, RPProposalIntent]],
    snapshots: dict[int, RuntimeStateSnapshot],
    engine: D20Engine | None = None,
    seed: int | None = None,
) -> ResolutionOutcome:
    """Run all proposals for a beat through the resolver pipeline.

    Returns aggregated ResolutionOutcome.
    """
    engine = D20Engine(random.Random(seed)) if seed is not None else (engine or d20_engine)
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    checks: list[CheckSpec] = []
    results: list[CheckResult] = []
    canonical: list[dict[str, Any]] = []
    state_patch: list[dict[str, Any]] = []
    resolver_id_parts: list[str] = []

    for actor_id, intent in proposals:
        snapshot = snapshots.get(actor_id)
        if snapshot is None:
            rejected.append({"actor_id": actor_id, "action_id": intent.action_id, "reason": "no_snapshot"})
            continue

        resolver = resolver_registry.get(intent.action_id) or fallback_resolver

        violations = resolver.precheck(intent.action_id, intent.parameters, snapshot)
        if violations:
            rejected.append({"actor_id": actor_id, "action_id": intent.action_id, "reason": violations})
            continue

        outcome = resolver.resolve(intent.action_id, intent.parameters, snapshot, engine)
        canonical.extend(outcome.canonical_actions)
        accepted.extend(_with_actor_id(outcome.accepted_claims, actor_id))
        rejected.extend(_with_actor_id(outcome.rejected_claims, actor_id))
        checks.extend(outcome.checks)
        results.extend(outcome.results)
        state_patch.extend(normalize_state_patch(outcome.state_patch, actor_id=actor_id))

        resolver_id_parts.append(outcome.resolver_id)

    return ResolutionOutcome(
        canonical_actions=canonical,
        checks=checks,
        results=results,
        accepted_claims=accepted,
        rejected_claims=rejected,
        state_patch=state_patch,
        resolver_id="+".join(sorted(set(resolver_id_parts))),
    )


def normalize_state_patch(
    patch: dict[str, Any] | list[dict[str, Any]] | None,
    *,
    actor_id: int | None = None,
) -> list[dict[str, Any]]:
    """Normalize host patches to ``actor_id + changes`` operations."""

    if not patch:
        return []
    values = patch if isinstance(patch, list) else [patch]
    normalized: list[dict[str, Any]] = []
    for value in values:
        if not isinstance(value, dict):
            continue
        current_actor_id = value.get("actor_id", actor_id)
        try:
            current_actor_id = int(current_actor_id)
        except (TypeError, ValueError):
            continue
        if current_actor_id <= 0:
            continue
        if isinstance(value.get("changes"), dict):
            changes = dict(value["changes"])
        elif value.get("path"):
            changes = {str(value["path"]): value.get("value")}
        else:
            changes = {key: item for key, item in value.items() if key != "actor_id"}
        if changes:
            normalized.append({"actor_id": current_actor_id, "changes": changes})
    return normalized


def _with_actor_id(claims: list[dict[str, Any]], actor_id: int) -> list[dict[str, Any]]:
    values = []
    for claim in claims:
        normalized = dict(claim)
        normalized.setdefault("actor_id", actor_id)
        values.append(normalized)
    return values


def compute_result_hash(outcome: ResolutionOutcome) -> str:
    payload = _json.dumps(
        {
            "canonical": outcome.canonical_actions,
            "results": [
                {"check_id": r.check_id, "roll": r.natural_roll, "modifier": r.modifier, "dc": r.dc, "degree": r.degree.value}
                for r in outcome.results
            ],
            "accepted": outcome.accepted_claims,
            "rejected": outcome.rejected_claims,
            "patch": outcome.state_patch,
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]
