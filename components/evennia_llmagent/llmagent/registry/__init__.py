"""Public model registry Facade."""

from .service import (
    LLMModelRegistry,
    LLMRegistryConflictError,
    LLMRegistryError,
    LLMRegistryResolutionError,
    registry,
)
from .types import (
    EndpointDefinition,
    LLMProviderAdapter,
    LLMRequestSafety,
    LLMPurpose,
    PresetDefinition,
    ProfileOverrideDefinition,
    PurposePolicyDefinition,
    RegistryDefaults,
    RegistryDefaultsProvider,
    ResolvedLLMConfig,
    ResolvedPurposePolicy,
    RouteDefinition,
)

__all__ = [
    "EndpointDefinition",
    "LLMModelRegistry",
    "LLMProviderAdapter",
    "LLMRegistryConflictError",
    "LLMRegistryError",
    "LLMRegistryResolutionError",
    "LLMRequestSafety",
    "LLMPurpose",
    "PresetDefinition",
    "ProfileOverrideDefinition",
    "PurposePolicyDefinition",
    "RegistryDefaults",
    "RegistryDefaultsProvider",
    "ResolvedLLMConfig",
    "ResolvedPurposePolicy",
    "RouteDefinition",
    "registry",
]
