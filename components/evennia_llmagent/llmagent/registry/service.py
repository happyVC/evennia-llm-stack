"""Database-backed model registry Facade."""

from __future__ import annotations

import logging
from dataclasses import asdict
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils.module_loading import import_string

from .types import (
    EndpointDefinition,
    LLMRequestSafety,
    LLMPurpose,
    PresetDefinition,
    ProfileOverrideDefinition,
    RegistryDefaults,
    ResolvedLLMConfig,
    ResolvedPurposePolicy,
    RouteDefinition,
)
from .validation import (
    RegistryValidationError,
    normalize_parameters,
    normalize_purpose_policy,
    validate_capabilities,
    validate_fallbacks,
    validate_key,
    validate_provider_options,
)


logger = logging.getLogger("llmagent.registry")


class LLMRegistryError(RuntimeError):
    pass


class LLMRegistryResolutionError(LLMRegistryError):
    pass


class LLMRegistryConflictError(LLMRegistryError):
    pass


class LLMModelRegistry:
    """Stable Facade for model resolution and registry mutations."""

    def has_route(self, purpose: str) -> bool:
        from llmagent.models import LLMTaskRoute

        return LLMTaskRoute.objects.filter(purpose=validate_key(purpose, label="purpose")).exists()

    def resolve(
        self,
        purpose: str,
        profile=None,
        safety: LLMRequestSafety | None = None,
    ) -> ResolvedLLMConfig:
        from llmagent.models import LLMPurposePolicy, LLMProfileRouteOverride, LLMTaskRoute

        purpose = validate_key(purpose, label="purpose")
        policy = LLMPurposePolicy.objects.filter(purpose=purpose).first()
        if policy is None:
            raise LLMRegistryResolutionError(
                f"No purpose policy is registered for {purpose}."
            )
        if not policy.enabled:
            raise LLMRegistryResolutionError(f"Purpose policy {purpose} is disabled.")
        policy_parameters = self._policy_parameters(policy)
        policy_revision = int(policy.revision)
        route = LLMTaskRoute.objects.select_related("preset__endpoint").filter(
            purpose=purpose
        ).first()
        if route is None:
            raise LLMRegistryResolutionError(
                f"No task route is registered for {purpose}."
            )
        if not route.enabled:
            raise LLMRegistryResolutionError(f"Task route {purpose} is disabled.")
        override = None
        profile_id = getattr(profile, "pk", None) if profile is not None else None
        if profile_id is not None:
            override = (
                LLMProfileRouteOverride.objects.select_related("preset__endpoint")
                .filter(profile_id=profile_id, purpose=purpose)
                .first()
            )
        if override is not None:
            if not override.enabled:
                raise LLMRegistryResolutionError(
                    f"Profile route override {profile_id}:{purpose} is disabled."
                )
            preset = override.preset
            parameters = dict(route.parameters or {})
            parameters.update(dict(override.parameters or {}))
            parameters.update(policy_parameters)
            fallback_keys = tuple(
                key
                for key in (route.fallback_preset_keys or ())
                if key != preset.key
            )
            revision = max(
                int(override.revision),
                int(route.revision),
                int(preset.revision),
                int(preset.endpoint.revision),
                policy_revision,
            )
        else:
            preset = route.preset
            parameters = dict(route.parameters or {})
            parameters.update(policy_parameters)
            fallback_keys = tuple(route.fallback_preset_keys or ())
            revision = max(
                int(route.revision),
                int(preset.revision),
                int(preset.endpoint.revision),
                policy_revision,
            )
        if not preset.enabled:
            raise LLMRegistryResolutionError(f"Model preset {preset.key} is disabled.")
        if not preset.endpoint.enabled:
            raise LLMRegistryResolutionError(
                f"Provider endpoint {preset.endpoint.key} is disabled."
            )
        return self._resolved_from_preset(
            purpose,
            preset,
            parameters=parameters,
            fallback_keys=fallback_keys,
            revision=revision,
            policy_revision=policy_revision,
            safety=safety,
            source="registry",
        )

    def resolve_policy(
        self,
        purpose: str,
    ) -> ResolvedPurposePolicy:
        """Resolve the required editable dispatch policy for one purpose."""

        from llmagent.models import LLMPurposePolicy

        purpose = validate_key(purpose, label="purpose")
        row = LLMPurposePolicy.objects.filter(purpose=purpose).first()
        if row is None:
            raise LLMRegistryResolutionError(
                f"No purpose policy is registered for {purpose}."
            )
        if not row.enabled:
            raise LLMRegistryResolutionError(f"Purpose policy {purpose} is disabled.")
        if not str(row.work_class or "").strip() and not str(row.parallel_group or "").strip():
            raise LLMRegistryResolutionError(
                f"Purpose policy {purpose} must declare work_class or parallel_group."
            )
        if row.priority is None:
            raise LLMRegistryResolutionError(
                f"Purpose policy {purpose} must declare priority."
            )
        if row.total_deadline_seconds is None:
            raise LLMRegistryResolutionError(
                f"Purpose policy {purpose} must declare total_deadline_seconds."
            )
        return ResolvedPurposePolicy(
            purpose=row.purpose,
            temperature=row.temperature,
            max_tokens=row.max_tokens,
            work_class=str(row.work_class or ""),
            parallel_group=str(row.parallel_group or ""),
            priority=row.priority,
            queue_deadline_seconds=row.queue_deadline_seconds,
            total_deadline_seconds=row.total_deadline_seconds,
            enabled=True,
            revision=int(row.revision),
            source="registry",
        )

    def resolve_optional(
        self,
        purpose: str,
        profile=None,
        safety: LLMRequestSafety | None = None,
    ) -> ResolvedLLMConfig | None:
        return self.resolve(purpose, profile=profile, safety=safety)

    def get_adapter(self, config: ResolvedLLMConfig):
        adapters = {
            "openai_compatible": "llmagent.registry.adapters.OpenAICompatibleAdapter",
        }
        adapters.update(dict(getattr(settings, "LLMAGENT_PROVIDER_ADAPTERS", {}) or {}))
        path = adapters.get(config.adapter_key)
        if not path:
            raise LLMRegistryResolutionError(
                f"No provider adapter is registered for {config.adapter_key}."
            )
        adapter_class = import_string(path) if isinstance(path, str) else path
        return adapter_class()

    def probe(self, preset_key: str):
        from llmagent.models import LLMModelPreset

        preset_key = validate_key(preset_key, label="preset key")
        preset = LLMModelPreset.objects.select_related("endpoint").filter(
            key=preset_key
        ).first()
        if not preset:
            raise LLMRegistryError(f"Unknown model preset: {preset_key}")
        config = self._resolved_from_preset(
            "registry.probe",
            preset,
            parameters={},
            fallback_keys=(),
            revision=max(int(preset.revision), int(preset.endpoint.revision)),
            safety=None,
            source="registry",
        )
        return self.get_adapter(config).probe(config)

    def default_provider(self):
        provider = getattr(settings, "LLMAGENT_REGISTRY_DEFAULTS_PROVIDER", "")
        if not provider:
            raise LLMRegistryError(
                "LLMAGENT_REGISTRY_DEFAULTS_PROVIDER must name a host RegistryDefaults provider."
            )
        provider_class = import_string(provider) if isinstance(provider, str) else provider
        return provider_class()

    def bootstrap(self, provider=None, *, apply: bool = False) -> dict[str, Any]:
        provider = provider or self.default_provider()
        definitions = provider.build()
        if not isinstance(definitions, RegistryDefaults):
            raise LLMRegistryError("Registry defaults provider must return RegistryDefaults.")
        plan = self._bootstrap_plan(definitions)
        plan["provider"] = provider.__class__.__name__
        if not apply:
            return plan
        blockers = [row for row in plan["actions"] if row["action"] == "conflict"]
        if blockers:
            raise LLMRegistryConflictError(
                "Bootstrap has conflicts; inspect the plan before applying."
            )
        with transaction.atomic():
            self._apply_bootstrap(definitions)
        result = self._bootstrap_plan(definitions)
        result["provider"] = provider.__class__.__name__
        result["applied"] = True
        return result

    def plan_route_change(self, purpose: str, preset_key: str, profile=None) -> dict[str, Any]:
        from llmagent.models import LLMModelPreset, LLMTaskRoute

        purpose = validate_key(purpose, label="purpose")
        preset_key = validate_key(preset_key, label="preset key")
        preset = LLMModelPreset.objects.filter(key=preset_key).first()
        if not preset:
            raise LLMRegistryError(f"Unknown model preset: {preset_key}")
        if profile is not None:
            current = profile.route_overrides.filter(purpose=purpose).first()
            object_key = f"{profile.pk}:{purpose}"
        else:
            current = LLMTaskRoute.objects.filter(purpose=purpose).first()
            object_key = purpose
        return {
            "object_key": object_key,
            "purpose": purpose,
            "before": self._snapshot(current) if current else {},
            "after_preset": preset.key,
            "profile_id": getattr(profile, "pk", None),
        }

    def set_route(
        self,
        purpose: str,
        preset_key: str,
        *,
        actor_ref: str,
        reason: str,
        profile=None,
    ):
        from llmagent.models import (
            LLMModelPreset,
            LLMPurposePolicy,
            LLMProfileRouteOverride,
            LLMRegistryChange,
            LLMTaskRoute,
        )

        purpose = validate_key(purpose, label="purpose")
        preset_key = validate_key(preset_key, label="preset key")
        with transaction.atomic():
            preset = LLMModelPreset.objects.select_for_update().filter(
                key=preset_key, enabled=True
            ).first()
            if not preset:
                raise LLMRegistryError(f"Unknown or disabled model preset: {preset_key}")
            if profile is None:
                obj, _ = LLMTaskRoute.objects.select_for_update().get_or_create(
                    purpose=purpose,
                    defaults={"preset": preset},
                )
                object_type = "route"
                object_key = purpose
            else:
                obj, _ = LLMProfileRouteOverride.objects.select_for_update().get_or_create(
                    profile=profile,
                    purpose=purpose,
                    defaults={"preset": preset},
                )
                object_type = "profile_route"
                object_key = f"{profile.pk}:{purpose}"
            before = self._snapshot(obj)
            obj.preset = preset
            obj.enabled = True
            if hasattr(obj, "fallback_preset_keys"):
                obj.fallback_preset_keys = [
                    key
                    for key in (obj.fallback_preset_keys or [])
                    if key != preset.key
                ]
            after = self._snapshot(obj)
            change = LLMRegistryChange.objects.create(
                object_type=object_type,
                object_key=object_key,
                before=before,
                after=after,
                actor_ref=str(actor_ref or ""),
                source="admin",
                reason=str(reason or "")[:320],
            )
            obj.revision = change.id
            update_fields = ["preset", "enabled", "revision", "updated_at"]
            if hasattr(obj, "fallback_preset_keys"):
                update_fields.append("fallback_preset_keys")
            obj.save(update_fields=update_fields)
            return obj

    def set_preset(
        self,
        preset_key: str,
        *,
        actor_ref: str,
        reason: str,
        **changes,
    ):
        """Update canonical preset fields and append a redacted revision."""

        from llmagent.models import LLMModelPreset, LLMRegistryChange

        preset_key = validate_key(preset_key, label="preset key")
        allowed = {
            "model",
            "temperature",
            "max_tokens",
            "top_p",
            "response_format",
            "prompt_suffix",
            "provider_options",
            "capabilities",
            "enabled",
        }
        unknown = set(changes).difference(allowed)
        if unknown:
            raise LLMRegistryError(
                "Unsupported preset fields: " + ", ".join(sorted(unknown))
            )
        canonical = normalize_parameters(
            {
                key: value
                for key, value in changes.items()
                if key
                in {
                    "temperature",
                    "max_tokens",
                    "top_p",
                    "response_format",
                    "prompt_suffix",
                }
            }
        )
        if "provider_options" in changes:
            canonical["provider_options"] = validate_provider_options(
                changes["provider_options"]
            )
        if "capabilities" in changes:
            canonical["capabilities"] = list(
                validate_capabilities(changes["capabilities"])
            )
        if "model" in changes:
            model = str(changes["model"]).strip()
            if not model:
                raise LLMRegistryError("Preset model cannot be empty.")
            canonical["model"] = model
        if "enabled" in changes:
            canonical["enabled"] = bool(changes["enabled"])
        if not canonical:
            raise LLMRegistryError("No preset changes were supplied.")
        with transaction.atomic():
            preset = (
                LLMModelPreset.objects.select_for_update()
                .select_related("endpoint")
                .filter(key=preset_key)
                .first()
            )
            if not preset:
                raise LLMRegistryError(f"Unknown model preset: {preset_key}")
            before = self._snapshot(preset)
            for key, value in canonical.items():
                setattr(preset, key, value)
            after = self._snapshot(preset)
            change = LLMRegistryChange.objects.create(
                object_type="preset",
                object_key=preset.key,
                before=before,
                after=after,
                actor_ref=str(actor_ref or ""),
                source="admin",
                reason=str(reason or "")[:320],
            )
            preset.revision = change.id
            preset.save(update_fields=[*canonical.keys(), "revision", "updated_at"])
            return preset

    def set_policy(
        self,
        purpose: str,
        *,
        actor_ref: str,
        reason: str,
        **changes,
    ):
        """Create or update one editable purpose execution policy."""

        from llmagent.models import LLMPurposePolicy, LLMRegistryChange

        purpose = validate_key(purpose, label="purpose")
        canonical = normalize_purpose_policy(changes)
        if not canonical:
            raise LLMRegistryError("No purpose policy changes were supplied.")
        with transaction.atomic():
            policy, created = LLMPurposePolicy.objects.select_for_update().get_or_create(
                purpose=purpose
            )
            before = {} if created else self._snapshot(policy)
            for key, value in canonical.items():
                setattr(policy, key, value)
            policy.full_clean()
            after = self._snapshot(policy)
            change = LLMRegistryChange.objects.create(
                object_type="purpose_policy",
                object_key=purpose,
                before=before,
                after=after,
                actor_ref=str(actor_ref or ""),
                source="admin",
                reason=str(reason or "")[:320],
            )
            policy.revision = change.id
            policy.save(update_fields=[*canonical.keys(), "revision", "updated_at"])
            return policy

    def rollback(self, change_id: int, *, actor_ref: str, reason: str):
        from llmagent.models import (
            LLMModelPreset,
            LLMPurposePolicy,
            LLMProfileRouteOverride,
            LLMRegistryChange,
            LLMTaskRoute,
        )

        with transaction.atomic():
            change = LLMRegistryChange.objects.select_for_update().filter(id=change_id).first()
            if not change:
                raise LLMRegistryError(f"Unknown registry change #{change_id}.")
            if change.object_type == "route":
                obj = LLMTaskRoute.objects.select_for_update().filter(
                    purpose=change.object_key
                ).first()
            elif change.object_type == "profile_route":
                profile_id, purpose = change.object_key.split(":", 1)
                obj = LLMProfileRouteOverride.objects.select_for_update().filter(
                    profile_id=int(profile_id), purpose=purpose
                ).first()
            elif change.object_type == "preset":
                obj = (
                    LLMModelPreset.objects.select_for_update()
                    .select_related("endpoint")
                    .filter(key=change.object_key)
                    .first()
                )
            elif change.object_type == "purpose_policy":
                obj = LLMPurposePolicy.objects.select_for_update().filter(
                    purpose=change.object_key
                ).first()
            else:
                raise LLMRegistryError(
                    "Rollback supports route, profile route, preset, and purpose policy changes."
                )
            if not obj or obj.revision != change.id:
                raise LLMRegistryConflictError(
                    "The registry object changed after this revision; create a new plan."
                )
            before = self._snapshot(obj)
            target = dict(change.before or {})
            if change.object_type == "preset":
                fields = [
                    "model",
                    "temperature",
                    "max_tokens",
                    "top_p",
                    "response_format",
                    "prompt_suffix",
                    "provider_options",
                    "capabilities",
                    "enabled",
                ]
                for field in fields:
                    setattr(obj, field, target[field])
                after = self._snapshot(obj)
                rollback_change = LLMRegistryChange.objects.create(
                    object_type=change.object_type,
                    object_key=change.object_key,
                    before=before,
                    after=after,
                    actor_ref=str(actor_ref or ""),
                    source="rollback",
                    reason=str(reason or f"rollback #{change.id}")[:320],
                )
                obj.revision = rollback_change.id
                obj.save(update_fields=[*fields, "revision", "updated_at"])
                return obj
            if change.object_type == "purpose_policy":
                if not target:
                    raise LLMRegistryError(
                        "The initial creation of a purpose policy cannot be rolled back; disable it instead."
                    )
                fields = [
                    "temperature",
                    "max_tokens",
                    "work_class",
                    "parallel_group",
                    "priority",
                    "queue_deadline_seconds",
                    "total_deadline_seconds",
                    "enabled",
                ]
                for field in fields:
                    setattr(obj, field, target.get(field))
                obj.full_clean()
                after = self._snapshot(obj)
                rollback_change = LLMRegistryChange.objects.create(
                    object_type=change.object_type,
                    object_key=change.object_key,
                    before=before,
                    after=after,
                    actor_ref=str(actor_ref or ""),
                    source="rollback",
                    reason=str(reason or f"rollback #{change.id}")[:320],
                )
                obj.revision = rollback_change.id
                obj.save(update_fields=[*fields, "revision", "updated_at"])
                return obj
            preset_key = target.get("preset_key")
            if not preset_key:
                raise LLMRegistryError("The target revision has no restorable preset.")
            preset = LLMModelPreset.objects.filter(key=preset_key, enabled=True).first()
            if not preset:
                raise LLMRegistryError(f"Rollback preset is unavailable: {preset_key}")
            obj.preset = preset
            obj.parameters = dict(target.get("parameters") or {})
            obj.enabled = bool(target.get("enabled", True))
            if hasattr(obj, "fallback_preset_keys"):
                obj.fallback_preset_keys = list(
                    target.get("fallback_preset_keys") or []
                )
            after = self._snapshot(obj)
            rollback_change = LLMRegistryChange.objects.create(
                object_type=change.object_type,
                object_key=change.object_key,
                before=before,
                after=after,
                actor_ref=str(actor_ref or ""),
                source="rollback",
                reason=str(reason or f"rollback #{change.id}")[:320],
            )
            obj.revision = rollback_change.id
            update_fields = [
                "preset",
                "parameters",
                "enabled",
                "revision",
                "updated_at",
            ]
            if hasattr(obj, "fallback_preset_keys"):
                update_fields.append("fallback_preset_keys")
            obj.save(update_fields=update_fields)
            return obj

    def _resolved_from_preset(
        self,
        purpose,
        preset,
        *,
        parameters,
        fallback_keys,
        revision,
        policy_revision=0,
        safety,
        source,
    ) -> ResolvedLLMConfig:
        provider_options = validate_provider_options(preset.endpoint.options)
        provider_options.update(validate_provider_options(preset.provider_options))
        capabilities = validate_capabilities(preset.capabilities)
        values = {
            "temperature": float(preset.temperature),
            "max_tokens": int(preset.max_tokens),
            "top_p": preset.top_p,
            "response_format": str(preset.response_format),
            "prompt_suffix": str(preset.prompt_suffix or ""),
            "timeout": float(preset.endpoint.timeout),
        }
        values.update(normalize_parameters(parameters))
        values = self._apply_safety(values, capabilities, safety)
        fallback_keys = validate_fallbacks(
            fallback_keys,
            primary=preset.key,
        )
        self._validate_fallback_availability(fallback_keys)
        return ResolvedLLMConfig(
            purpose=purpose,
            endpoint_key=preset.endpoint.key,
            preset_key=preset.key,
            adapter_key=preset.endpoint.adapter_key,
            base_url=str(preset.endpoint.base_url).rstrip("/"),
            model=str(preset.model),
            api_key=self._credential(preset.endpoint.credential_ref),
            provider_options=provider_options,
            capabilities=frozenset(capabilities),
            registry_revision=int(revision),
            policy_revision=int(policy_revision),
            fallback_preset_keys=fallback_keys,
            source=source,
            **values,
        )

    @staticmethod
    def _policy_parameters(policy) -> dict[str, Any]:
        if policy is None:
            return {}
        values = {}
        if policy.temperature is not None:
            values["temperature"] = float(policy.temperature)
        if policy.max_tokens is not None:
            values["max_tokens"] = int(policy.max_tokens)
        return values

    @staticmethod
    def _apply_safety(values, capabilities, safety):
        values = dict(values)
        if safety is None:
            return values
        missing = set(safety.required_capabilities).difference(capabilities)
        if missing:
            raise LLMRegistryResolutionError(
                "Resolved preset lacks required capabilities: "
                + ", ".join(sorted(missing))
            )
        return values

    @staticmethod
    def _credential(credential_ref):
        credential_ref = str(credential_ref or "")
        if not credential_ref:
            return ""
        credentials = dict(getattr(settings, "LLMAGENT_CREDENTIALS", {}) or {})
        value = credentials.get(credential_ref)
        if isinstance(value, dict):
            value = value.get("api_key", "")
        if value in (None, ""):
            raise LLMRegistryResolutionError(
                f"No local credential is configured for alias {credential_ref}."
            )
        return str(value)

    def _bootstrap_plan(self, definitions):
        from llmagent.models import (
            LLMModelPreset,
            LLMPurposePolicy,
            LLMProfileRouteOverride,
            LLMProviderEndpoint,
            LLMTaskRoute,
        )

        actions = []
        endpoint_defs = {row.key: row for row in definitions.endpoints}
        preset_defs = {row.key: row for row in definitions.presets}
        for row in definitions.endpoints:
            self._validate_endpoint_definition(row)
            current = LLMProviderEndpoint.objects.filter(key=row.key).first()
            planned = self._plan_row(
                "endpoint", row.key, current, self._definition_snapshot(row)
            )
            if row.credential_ref and not self._credential_available(row.credential_ref):
                planned["action"] = "conflict"
                planned["error"] = (
                    f"credential alias {row.credential_ref} has no local mapping"
                )
            actions.append(planned)
        for row in definitions.presets:
            self._validate_preset_definition(row)
            if row.endpoint_key not in endpoint_defs and not LLMProviderEndpoint.objects.filter(
                key=row.endpoint_key
            ).exists():
                raise LLMRegistryError(f"Preset {row.key} references unknown endpoint {row.endpoint_key}.")
            current = LLMModelPreset.objects.select_related("endpoint").filter(key=row.key).first()
            actions.append(self._plan_row("preset", row.key, current, self._definition_snapshot(row)))
        for row in definitions.routes:
            self._validate_route_definition(row)
            if row.preset_key not in preset_defs and not LLMModelPreset.objects.filter(
                key=row.preset_key
            ).exists():
                raise LLMRegistryError(f"Route {row.purpose} references unknown preset {row.preset_key}.")
            for fallback_key in row.fallback_preset_keys:
                if fallback_key not in preset_defs and not LLMModelPreset.objects.filter(
                    key=fallback_key
                ).exists():
                    raise LLMRegistryError(
                        f"Route {row.purpose} references unknown fallback preset "
                        f"{fallback_key}."
                    )
            current = LLMTaskRoute.objects.select_related("preset").filter(purpose=row.purpose).first()
            actions.append(self._plan_row("route", row.purpose, current, self._definition_snapshot(row)))
        for row in definitions.profile_overrides:
            self._validate_override_definition(row)
            current = LLMProfileRouteOverride.objects.select_related("preset").filter(
                profile_id=row.profile_id,
                purpose=row.purpose,
            ).first()
            key = f"{row.profile_id}:{row.purpose}"
            actions.append(self._plan_row("profile_route", key, current, self._definition_snapshot(row)))
        for row in definitions.policies:
            self._validate_policy_definition(row)
            current = LLMPurposePolicy.objects.filter(purpose=row.purpose).first()
            actions.append(
                self._plan_row(
                    "purpose_policy",
                    row.purpose,
                    current,
                    self._definition_snapshot(row),
                )
            )
        return {
            "provider": definitions.__class__.__name__,
            "apply_required": any(row["action"] != "unchanged" for row in actions),
            "actions": actions,
            "applied": False,
        }

    def _apply_bootstrap(self, definitions):
        from llmagent.models import (
            LLMAgentProfile,
            LLMModelPreset,
            LLMPurposePolicy,
            LLMProfileRouteOverride,
            LLMProviderEndpoint,
            LLMTaskRoute,
        )

        for row in definitions.endpoints:
            if not LLMProviderEndpoint.objects.filter(key=row.key).exists():
                obj = LLMProviderEndpoint.objects.create(
                    key=row.key,
                    adapter_key=row.adapter_key,
                    base_url=row.base_url.rstrip("/"),
                    credential_ref=row.credential_ref,
                    timeout=row.timeout,
                    options=dict(row.options),
                    enabled=row.enabled,
                )
                self._record_bootstrap(obj, "endpoint", row.key)
        for row in definitions.presets:
            if not LLMModelPreset.objects.filter(key=row.key).exists():
                obj = LLMModelPreset.objects.create(
                    key=row.key,
                    endpoint=LLMProviderEndpoint.objects.get(key=row.endpoint_key),
                    model=row.model,
                    temperature=row.temperature,
                    max_tokens=row.max_tokens,
                    top_p=row.top_p,
                    response_format=row.response_format,
                    prompt_suffix=row.prompt_suffix,
                    provider_options=dict(row.provider_options),
                    capabilities=list(row.capabilities),
                    enabled=row.enabled,
                )
                self._record_bootstrap(obj, "preset", row.key)
        for row in definitions.routes:
            if not LLMTaskRoute.objects.filter(purpose=row.purpose).exists():
                obj = LLMTaskRoute.objects.create(
                    purpose=row.purpose,
                    preset=LLMModelPreset.objects.get(key=row.preset_key),
                    parameters=dict(row.parameters),
                    fallback_preset_keys=list(row.fallback_preset_keys),
                    enabled=row.enabled,
                )
                self._record_bootstrap(obj, "route", row.purpose)
        for row in definitions.profile_overrides:
            if not LLMProfileRouteOverride.objects.filter(
                profile_id=row.profile_id,
                purpose=row.purpose,
            ).exists():
                if not LLMAgentProfile.objects.filter(id=row.profile_id).exists():
                    raise LLMRegistryError(f"Unknown LLM profile #{row.profile_id}.")
                obj = LLMProfileRouteOverride.objects.create(
                    profile_id=row.profile_id,
                    purpose=row.purpose,
                    preset=LLMModelPreset.objects.get(key=row.preset_key),
                    parameters=dict(row.parameters),
                    enabled=row.enabled,
                )
                self._record_bootstrap(
                    obj,
                    "profile_route",
                    f"{row.profile_id}:{row.purpose}",
                )
        for row in definitions.policies:
            if not LLMPurposePolicy.objects.filter(purpose=row.purpose).exists():
                obj = LLMPurposePolicy.objects.create(
                    purpose=row.purpose,
                    temperature=row.temperature,
                    max_tokens=row.max_tokens,
                    work_class=row.work_class,
                    parallel_group=row.parallel_group,
                    priority=row.priority,
                    queue_deadline_seconds=row.queue_deadline_seconds,
                    total_deadline_seconds=row.total_deadline_seconds,
                    enabled=row.enabled,
                )
                self._record_bootstrap(obj, "purpose_policy", row.purpose)

    def _record_bootstrap(self, obj, object_type, object_key):
        from llmagent.models import LLMRegistryChange

        change = LLMRegistryChange.objects.create(
            object_type=object_type,
            object_key=object_key,
            before={},
            after=self._snapshot(obj),
            actor_ref="system",
            source="bootstrap",
            reason="v0.4.4 registry bootstrap",
        )
        obj.revision = change.id
        obj.save(update_fields=["revision", "updated_at"])

    def _plan_row(self, object_type, object_key, current, desired):
        if current is None:
            action = "create"
            before = {}
        else:
            before = self._snapshot(current)
            action = "unchanged" if self._equivalent(before, desired) else "conflict"
        return {
            "object_type": object_type,
            "object_key": object_key,
            "action": action,
            "before": before,
            "desired": desired,
        }

    @staticmethod
    def _equivalent(current, desired):
        ignored = {"revision"}
        left = {key: value for key, value in current.items() if key not in ignored}
        right = {key: value for key, value in desired.items() if key not in ignored}
        return left == right

    def _definition_snapshot(self, row):
        data = asdict(row)
        if isinstance(row, EndpointDefinition):
            data["base_url"] = data["base_url"].rstrip("/")
        elif isinstance(row, PresetDefinition):
            data["capabilities"] = list(data["capabilities"])
        elif isinstance(row, RouteDefinition):
            data["fallback_preset_keys"] = list(data["fallback_preset_keys"])
        return data

    @staticmethod
    def _credential_available(credential_ref):
        value = dict(getattr(settings, "LLMAGENT_CREDENTIALS", {}) or {}).get(
            str(credential_ref or "")
        )
        if isinstance(value, dict):
            value = value.get("api_key")
        return value not in (None, "")

    @staticmethod
    def _validate_fallback_availability(fallback_keys):
        if not fallback_keys:
            return
        from llmagent.models import LLMModelPreset

        available = set(
            LLMModelPreset.objects.filter(
                key__in=fallback_keys,
                enabled=True,
                endpoint__enabled=True,
            ).values_list("key", flat=True)
        )
        missing = set(fallback_keys).difference(available)
        if missing:
            raise LLMRegistryResolutionError(
                "Fallback presets are missing or disabled: "
                + ", ".join(sorted(missing))
            )

    @staticmethod
    def _snapshot(obj):
        if obj is None:
            return {}
        from llmagent.models import (
            LLMModelPreset,
            LLMPurposePolicy,
            LLMProfileRouteOverride,
            LLMProviderEndpoint,
            LLMTaskRoute,
        )

        if isinstance(obj, LLMProviderEndpoint):
            return {
                "key": obj.key,
                "adapter_key": obj.adapter_key,
                "base_url": str(obj.base_url).rstrip("/"),
                "credential_ref": obj.credential_ref,
                "timeout": obj.timeout,
                "options": dict(obj.options or {}),
                "enabled": obj.enabled,
                "revision": obj.revision,
            }
        if isinstance(obj, LLMModelPreset):
            return {
                "key": obj.key,
                "endpoint_key": obj.endpoint.key,
                "model": obj.model,
                "temperature": obj.temperature,
                "max_tokens": obj.max_tokens,
                "top_p": obj.top_p,
                "response_format": obj.response_format,
                "prompt_suffix": obj.prompt_suffix,
                "provider_options": dict(obj.provider_options or {}),
                "capabilities": list(obj.capabilities or []),
                "enabled": obj.enabled,
                "revision": obj.revision,
            }
        if isinstance(obj, LLMTaskRoute):
            return {
                "purpose": obj.purpose,
                "preset_key": obj.preset.key,
                "parameters": dict(obj.parameters or {}),
                "fallback_preset_keys": list(obj.fallback_preset_keys or []),
                "enabled": obj.enabled,
                "revision": obj.revision,
            }
        if isinstance(obj, LLMPurposePolicy):
            return {
                "purpose": obj.purpose,
                "temperature": obj.temperature,
                "max_tokens": obj.max_tokens,
                "work_class": obj.work_class,
                "parallel_group": obj.parallel_group,
                "priority": obj.priority,
                "queue_deadline_seconds": obj.queue_deadline_seconds,
                "total_deadline_seconds": obj.total_deadline_seconds,
                "enabled": obj.enabled,
                "revision": obj.revision,
            }
        if isinstance(obj, LLMProfileRouteOverride):
            return {
                "profile_id": obj.profile_id,
                "purpose": obj.purpose,
                "preset_key": obj.preset.key,
                "parameters": dict(obj.parameters or {}),
                "enabled": obj.enabled,
                "revision": obj.revision,
            }
        raise LLMRegistryError(f"Unsupported registry object: {type(obj).__name__}")

    @staticmethod
    def _validate_endpoint_definition(row):
        validate_key(row.key)
        if not str(row.base_url).startswith(("http://", "https://")):
            raise RegistryValidationError("Endpoint base_url must be HTTP or HTTPS.")
        if float(row.timeout) <= 0:
            raise RegistryValidationError("Endpoint timeout must be positive.")
        validate_provider_options(row.options)

    @staticmethod
    def _validate_preset_definition(row):
        validate_key(row.key)
        validate_key(row.endpoint_key, label="endpoint key")
        if not str(row.model).strip():
            raise RegistryValidationError("Preset model cannot be empty.")
        normalize_parameters(
            {
                "temperature": row.temperature,
                "max_tokens": row.max_tokens,
                "top_p": row.top_p,
                "response_format": row.response_format,
                "prompt_suffix": row.prompt_suffix,
            }
        )
        validate_provider_options(row.provider_options)
        validate_capabilities(row.capabilities)

    @staticmethod
    def _validate_route_definition(row):
        validate_key(row.purpose, label="purpose")
        validate_key(row.preset_key, label="preset key")
        normalize_parameters(row.parameters)
        validate_fallbacks(row.fallback_preset_keys, primary=row.preset_key)

    @staticmethod
    def _validate_override_definition(row):
        if int(row.profile_id) <= 0:
            raise RegistryValidationError("profile_id must be positive.")
        validate_key(row.purpose, label="purpose")
        validate_key(row.preset_key, label="preset key")
        normalize_parameters(row.parameters)

    @staticmethod
    def _validate_policy_definition(row):
        validate_key(row.purpose, label="purpose")
        values = asdict(row)
        values.pop("purpose", None)
        normalize_purpose_policy(values)


registry = LLMModelRegistry()
