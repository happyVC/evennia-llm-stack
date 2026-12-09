"""RP Authority types, protocols and enums.

Stack-level definitions only. No host-game semantics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

# ---------------------------------------------------------------------------
# Authority modes
# ---------------------------------------------------------------------------


class AuthorityMode(str, Enum):
    FREE = "free"
    ACTIONS_ONLY = "actions_only"
    FULL_BEAT = "full_beat"


# ---------------------------------------------------------------------------
# Beat status
# ---------------------------------------------------------------------------


class BeatStatus(str, Enum):
    COLLECTING = "collecting"
    LOCKED = "locked"
    RESOLVING = "resolving"
    FACTS_COMMITTED = "facts_committed"
    RENDERING = "rendering"
    COMMITTED = "committed"


# ---------------------------------------------------------------------------
# Scene phase
# ---------------------------------------------------------------------------


class ScenePhase(str, Enum):
    SETUP = "setup"
    RISING = "rising"
    TURN = "turn"
    CLIMAX = "climax"
    AFTERMATH = "aftermath"
    CLOSED = "closed"


# ---------------------------------------------------------------------------
# Proposal enums
# ---------------------------------------------------------------------------


class ProposalSource(str, Enum):
    PLAYER = "player"
    LLM = "llm"
    SCRIPT = "script"


class ProposalType(str, Enum):
    SPEECH = "speech"
    ACTION = "action"
    REACTION = "reaction"
    PASS = "pass"


class ProposalStatus(str, Enum):
    PENDING = "pending"
    CANONICALIZED = "canonicalized"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    STALE = "stale"


# ---------------------------------------------------------------------------
# Check result degree
# ---------------------------------------------------------------------------


class CheckDegree(str, Enum):
    CRITICAL_FAILURE = "critical_failure"
    FAILURE = "failure"
    PARTIAL = "partial"
    SUCCESS = "success"
    CRITICAL_SUCCESS = "critical_success"


# ---------------------------------------------------------------------------
# Structured types
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RPProposalIntent:
    """Structured intent envelope for LLMNPC proposals."""

    action_id: str
    target_ids: list[int] = field(default_factory=list)
    parameters: dict[str, Any] = field(default_factory=dict)
    desired_outcome: str = ""
    speech: str = ""
    performance_notes: str = ""


@dataclass(frozen=True, slots=True)
class CheckSpec:
    """One resolver check request."""

    check_id: str
    system: str = "d20"
    ability: str = ""
    dc: int = 10
    modifier: int = 0
    advantage: str = "normal"
    reason: str = ""
    visibility: str = "public"


@dataclass(frozen=True, slots=True)
class CheckResult:
    """One resolved check."""

    check_id: str
    natural_roll: int
    modifier: int
    total: int
    dc: int
    degree: CheckDegree
    costs: dict[str, Any] = field(default_factory=dict)
    allowed_patch: dict[str, Any] = field(default_factory=dict)
    system: str = "d20"


@dataclass(frozen=True, slots=True)
class ResolutionOutcome:
    """Aggregated outcome of resolving a beat."""

    canonical_actions: list[dict[str, Any]] = field(default_factory=list)
    checks: list[CheckSpec] = field(default_factory=list)
    results: list[CheckResult] = field(default_factory=list)
    accepted_claims: list[dict[str, Any]] = field(default_factory=list)
    rejected_claims: list[dict[str, Any]] = field(default_factory=list)
    state_patch: list[dict[str, Any]] = field(default_factory=list)
    resolver_id: str = ""


@dataclass(frozen=True, slots=True)
class AuthorityProfile:
    """Scene-level authority configuration. Not an NPC profile."""

    authority_mode: AuthorityMode = AuthorityMode.FREE
    ruleset: str = ""
    state_adapter: str = ""
    pacing_model: str = ""
    renderer_model: str = ""
    phase_policy: str = "standard"
    max_beats: int = 30
    max_npc_proposals_per_beat: int = 4
    proposal_deadline_seconds: float = 30.0
    dice_visibility: str = "hidden"  # hidden | visible | debug
    state_hud_visibility: str = "hidden"
    player_speech_policy: str = "pass_through"
    narrative_profile: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ParticipantProfile:
    """Per-participant capability metadata for a scene."""

    actor_id: int
    controller: str = "llm"  # player | llm | script
    persona_ref: str = ""
    voice_ref: str = ""
    capabilities: list[str] = field(default_factory=list)
    resource_limits: dict[str, Any] = field(default_factory=dict)
    spotlight_priority: float = 0.5
    private_scope: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class NarrativeProfile:
    """Controls how the Narrative Renderer expresses text."""

    perspective: str = "third_person_objective"
    tense: str = "present"
    style: str = "standard"
    max_sentences: int = 8
    dialogue_action_ratio: str = "balanced"
    show_dice: bool = False
    show_state_hud: bool = False
    allow_sensory: bool = True
    allow_inner_monologue: bool = False
    inner_monologue_actors: list[int] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class RuntimeStateSnapshot:
    """Full server-authoritative state at one revision."""

    revision: int
    actor_id: int
    posture: str = "standing"
    mobility: str = "free"  # free | restricted | immobilized
    stamina: int = 100
    conditions: list[str] = field(default_factory=list)
    equipment: dict[str, Any] = field(default_factory=dict)
    resources: dict[str, Any] = field(default_factory=dict)
    public: dict[str, Any] = field(default_factory=dict)
    private: dict[str, Any] = field(default_factory=dict)
    visible_actors: list[int] = field(default_factory=list)
    audible_actors: list[int] = field(default_factory=list)
    affordances: list[str] = field(default_factory=list)
    derived: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Player agency boundary
# ---------------------------------------------------------------------------

PLAYER_AUTHORITY_RULES = {
    "player.intent": "preserve",
    "player.speech": "preserve_semantics",
    "player.inner": "deny_generation",
    "player.action_result": "adjudicate",
}

NPC_AUTHORITY_RULES = {
    "npc.intent": "preserve_direction",
    "npc.speech": "may_compress",
    "npc.inner": "may_generate_per_profile",
    "npc.action_result": "adjudicate",
}
