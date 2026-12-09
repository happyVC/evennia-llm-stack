"""Public, host-extensible model registry contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping, Protocol, runtime_checkable


class LLMPurpose:
    """Built-in semantic routing keys."""

    NPC_DECISION = "npc.decision"
    NPC_DIRECT = "npc.direct"
    NPC_EVENT = "npc.event"
    NPC_REFLECTION = "npc.reflection"
    AGENCY_DECISION = "agency.decision"
    NPC_CONVERSATION = "npc.conversation"
    MEMORY_GENERATE = "memory.generate"
    MIND_REFLECTION = "mind.reflection"
    COMBAT_DECISION = "combat.decision"
    RP_PROPOSAL = "rp.proposal"
    RP_RENDER = "rp.render"
    SCENE_PROPOSAL = "scene.proposal"
    SCENE_RENDER = "scene.render"
    DECISION_REPAIR = "decision.repair"

    BUILT_INS = frozenset(
        {
            NPC_DECISION,
            NPC_DIRECT,
            NPC_EVENT,
            NPC_REFLECTION,
            AGENCY_DECISION,
            NPC_CONVERSATION,
            MEMORY_GENERATE,
            MIND_REFLECTION,
            COMBAT_DECISION,
            RP_PROPOSAL,
            RP_RENDER,
            SCENE_PROPOSAL,
            SCENE_RENDER,
            DECISION_REPAIR,
        }
    )


@dataclass(frozen=True, slots=True)
class LLMRequestSafety:
    """Non-tunable capability requirements for one request."""

    required_capabilities: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True, slots=True)
class ResolvedLLMConfig:
    """Immutable, fully resolved configuration for one request."""

    purpose: str
    endpoint_key: str
    preset_key: str
    adapter_key: str
    base_url: str
    model: str
    api_key: str = field(default="", repr=False, compare=False)
    temperature: float = 0.2
    max_tokens: int = 1024
    top_p: float | None = None
    response_format: str = "auto"
    timeout: float = 45.0
    prompt_suffix: str = ""
    provider_options: Mapping[str, Any] = field(default_factory=dict)
    capabilities: frozenset[str] = field(default_factory=frozenset)
    registry_revision: int = 0
    policy_revision: int = 0
    fallback_preset_keys: tuple[str, ...] = ()
    source: str = "registry"

    def __post_init__(self):
        object.__setattr__(
            self,
            "provider_options",
            MappingProxyType(dict(self.provider_options or {})),
        )
        object.__setattr__(self, "capabilities", frozenset(self.capabilities or ()))
        object.__setattr__(
            self,
            "fallback_preset_keys",
            tuple(self.fallback_preset_keys or ()),
        )

    def audit_snapshot(self) -> dict[str, Any]:
        """Return the stable, credential-free request provenance."""

        return {
            "version": "llmagent.model_resolution.v1",
            "purpose": self.purpose,
            "endpoint_key": self.endpoint_key,
            "preset_key": self.preset_key,
            "adapter_key": self.adapter_key,
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "top_p": self.top_p,
            "response_format": self.response_format,
            "timeout": self.timeout,
            "prompt_suffix": self.prompt_suffix,
            "provider_options": dict(self.provider_options),
            "capabilities": sorted(self.capabilities),
            "registry_revision": self.registry_revision,
            "policy_revision": self.policy_revision,
            "fallback_preset_keys": list(self.fallback_preset_keys),
            "source": self.source,
        }


@dataclass(frozen=True, slots=True)
class EndpointDefinition:
    key: str
    base_url: str
    adapter_key: str = "openai_compatible"
    credential_ref: str = ""
    timeout: float = 45.0
    options: Mapping[str, Any] = field(default_factory=dict)
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class PresetDefinition:
    key: str
    endpoint_key: str
    model: str
    temperature: float = 0.2
    max_tokens: int = 1024
    top_p: float | None = None
    response_format: str = "auto"
    prompt_suffix: str = ""
    provider_options: Mapping[str, Any] = field(default_factory=dict)
    capabilities: tuple[str, ...] = ()
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class RouteDefinition:
    purpose: str
    preset_key: str
    parameters: Mapping[str, Any] = field(default_factory=dict)
    fallback_preset_keys: tuple[str, ...] = ()
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class ProfileOverrideDefinition:
    profile_id: int
    purpose: str
    preset_key: str
    parameters: Mapping[str, Any] = field(default_factory=dict)
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class PurposePolicyDefinition:
    purpose: str
    temperature: float | None = None
    max_tokens: int | None = None
    work_class: str = ""
    parallel_group: str = ""
    priority: int | None = None
    queue_deadline_seconds: float | None = None
    total_deadline_seconds: float | None = None
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class ResolvedPurposePolicy:
    purpose: str
    temperature: float | None = None
    max_tokens: int | None = None
    work_class: str = ""
    parallel_group: str = ""
    priority: int | None = None
    queue_deadline_seconds: float | None = None
    total_deadline_seconds: float | None = None
    enabled: bool = True
    revision: int = 0
    source: str = "registry"

    def dispatch_kwargs(self) -> dict[str, Any]:
        return {
            "purpose": self.purpose,
            "work_class": self.work_class,
            "parallel_group": self.parallel_group,
            "priority": self.priority,
            "deadline_seconds": self.queue_deadline_seconds,
        }


@dataclass(frozen=True, slots=True)
class RegistryDefaults:
    endpoints: tuple[EndpointDefinition, ...] = ()
    presets: tuple[PresetDefinition, ...] = ()
    routes: tuple[RouteDefinition, ...] = ()
    profile_overrides: tuple[ProfileOverrideDefinition, ...] = ()
    policies: tuple[PurposePolicyDefinition, ...] = ()


@runtime_checkable
class RegistryDefaultsProvider(Protocol):
    """A host supplies neutral, idempotent bootstrap definitions."""

    def build(self) -> RegistryDefaults:
        ...


@runtime_checkable
class LLMProviderAdapter(Protocol):
    """Transport extension point keyed by endpoint.adapter_key."""

    def complete(self, config: ResolvedLLMConfig, prompt: str, *, system: str | None = None):
        ...

    def complete_structured(
        self,
        config: ResolvedLLMConfig,
        prompt: str,
        *,
        system: str,
        schema_name: str,
        schema: dict[str, Any],
    ):
        ...

    def list_models(self, config: ResolvedLLMConfig):
        ...

    def probe(self, config: ResolvedLLMConfig):
        ...
