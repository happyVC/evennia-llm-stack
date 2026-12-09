"""Purpose-aware Context Blueprint validation, resolution, and audit service."""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings
from django.db import transaction

from .models import ContextBlueprint, ContextBlueprintChange


class ContextBlueprintError(ValueError):
    """Raised when a Blueprint is missing, disabled, or invalid."""


@dataclass(frozen=True, slots=True)
class ProviderPlan:
    key: str
    enabled: bool = True
    order: int = 0
    token_limit: int = 0
    options: dict | None = None


@dataclass(frozen=True, slots=True)
class ResolvedContextBlueprint:
    purpose: str
    enabled: bool
    token_budget: int
    providers: tuple[ProviderPlan, ...]
    system_prompt: str = ""
    prompt_prefix: str = ""
    revision: int = 0
    source: str = "settings"

    def snapshot(self) -> dict:
        return {
            "purpose": self.purpose,
            "enabled": self.enabled,
            "token_budget": self.token_budget,
            "providers": [
                {
                    "key": row.key,
                    "enabled": row.enabled,
                    "order": row.order,
                    "token_limit": row.token_limit,
                    "options": dict(row.options or {}),
                }
                for row in self.providers
            ],
            "system_prompt": self.system_prompt,
            "prompt_prefix": self.prompt_prefix,
            "revision": self.revision,
            "source": self.source,
        }


class ContextBlueprintService:
    """Resolve settings defaults and persistent Builder overrides."""

    def configured(self) -> dict[str, dict]:
        raw = getattr(settings, "LLMSTORE_CONTEXT_BLUEPRINTS", {}) or {}
        if not isinstance(raw, dict):
            raise ContextBlueprintError("LLMSTORE_CONTEXT_BLUEPRINTS must be a mapping.")
        result = {}
        for purpose, value in raw.items():
            purpose = str(purpose or "").strip()
            if not purpose or not isinstance(value, dict):
                raise ContextBlueprintError("Each Context Blueprint must have a purpose and mapping value.")
            result[purpose] = self._validate_snapshot(purpose, value)
        return result

    def resolve(self, purpose: str) -> ResolvedContextBlueprint | None:
        purpose = str(purpose or "").strip()
        if not purpose:
            return None
        row = ContextBlueprint.objects.filter(purpose=purpose).first()
        if row:
            snapshot = self._model_snapshot(row)
            snapshot["source"] = "database"
            return self._resolved(snapshot)
        configured = self.configured().get(purpose)
        if not configured:
            return None
        configured = {**configured, "source": "settings"}
        return self._resolved(configured)

    def bootstrap(self, *, apply: bool = False, actor_ref: str = "", reason: str = "settings bootstrap") -> list[dict]:
        plan = []
        for purpose, desired in self.configured().items():
            row = ContextBlueprint.objects.filter(purpose=purpose).first()
            current = self._model_snapshot(row) if row else None
            comparable = self._comparable(current) if current else None
            wanted = self._comparable(desired)
            action = "unchanged" if comparable == wanted else ("create" if row is None else "update")
            plan.append({"purpose": purpose, "action": action})
            if apply and action != "unchanged":
                self._write(purpose, desired, actor_ref=actor_ref, reason=reason)
        return plan

    def set_budget(self, purpose: str, token_budget: int, *, actor_ref: str = "") -> ContextBlueprint:
        snapshot = self._editable_snapshot(purpose)
        snapshot["token_budget"] = max(0, min(int(token_budget), 100_000))
        return self._write(purpose, snapshot, actor_ref=actor_ref, reason="set context token budget")

    def set_text(self, purpose: str, field: str, value: str, *, actor_ref: str = "") -> ContextBlueprint:
        if field not in {"system_prompt", "prompt_prefix"}:
            raise ContextBlueprintError(f"Unsupported Blueprint text field: {field}")
        snapshot = self._editable_snapshot(purpose)
        snapshot[field] = str(value or "")[:40_000]
        return self._write(purpose, snapshot, actor_ref=actor_ref, reason=f"set {field}")

    def set_enabled(self, purpose: str, enabled: bool, *, actor_ref: str = "") -> ContextBlueprint:
        snapshot = self._editable_snapshot(purpose)
        snapshot["enabled"] = bool(enabled)
        return self._write(purpose, snapshot, actor_ref=actor_ref, reason="set Blueprint enabled")

    def set_provider(
        self,
        purpose: str,
        provider_key: str,
        *,
        enabled: bool | None = None,
        order: int | None = None,
        token_limit: int | None = None,
        options: dict | None = None,
        actor_ref: str = "",
    ) -> ContextBlueprint:
        snapshot = self._editable_snapshot(purpose)
        provider_key = str(provider_key or "").strip()
        if not provider_key:
            raise ContextBlueprintError("Provider key cannot be empty.")
        providers = [dict(row) for row in snapshot.get("providers", [])]
        target = next((row for row in providers if row.get("key") == provider_key), None)
        if target is None:
            target = {"key": provider_key, "enabled": True, "order": len(providers) * 10, "token_limit": 0, "options": {}}
            providers.append(target)
        if enabled is not None:
            target["enabled"] = bool(enabled)
        if order is not None:
            target["order"] = int(order)
        if token_limit is not None:
            target["token_limit"] = max(0, min(int(token_limit), 100_000))
        if options is not None:
            if not isinstance(options, dict):
                raise ContextBlueprintError("Provider options must be a JSON object.")
            target["options"] = dict(options)
        snapshot["providers"] = providers
        return self._write(purpose, snapshot, actor_ref=actor_ref, reason=f"set provider {provider_key}")

    def rollback(self, change_id: int, *, actor_ref: str = "") -> ContextBlueprint:
        change = ContextBlueprintChange.objects.filter(id=int(change_id)).first()
        if not change:
            raise ContextBlueprintError(f"Unknown Context Blueprint change id: {change_id}")
        if not change.before:
            raise ContextBlueprintError("The creation change has no earlier Blueprint to restore.")
        return self._write(
            change.purpose,
            change.before,
            actor_ref=actor_ref,
            reason=f"rollback change {change.id}",
        )

    def _editable_snapshot(self, purpose: str) -> dict:
        resolved = self.resolve(purpose)
        if resolved is None:
            raise ContextBlueprintError(f"No Context Blueprint is configured for purpose: {purpose}")
        return resolved.snapshot()

    @transaction.atomic
    def _write(self, purpose: str, snapshot: dict, *, actor_ref: str, reason: str) -> ContextBlueprint:
        desired = self._validate_snapshot(purpose, snapshot)
        row = ContextBlueprint.objects.select_for_update().filter(purpose=purpose).first()
        before = self._model_snapshot(row) if row else {}
        next_revision = (row.revision + 1) if row else 1
        defaults = {
            "enabled": desired["enabled"],
            "token_budget": desired["token_budget"],
            "providers": desired["providers"],
            "system_prompt": desired["system_prompt"],
            "prompt_prefix": desired["prompt_prefix"],
            "metadata": desired["metadata"],
            "revision": next_revision,
        }
        row, _ = ContextBlueprint.objects.update_or_create(purpose=purpose, defaults=defaults)
        after = self._model_snapshot(row)
        ContextBlueprintChange.objects.create(
            blueprint=row,
            purpose=purpose,
            revision=row.revision,
            before=before,
            after=after,
            actor_ref=str(actor_ref or "")[:255],
            reason=str(reason or "")[:255],
        )
        return row

    def _validate_snapshot(self, purpose: str, value: dict) -> dict:
        providers = value.get("providers", [])
        if not isinstance(providers, list):
            raise ContextBlueprintError(f"Blueprint {purpose} providers must be a list.")
        normalized = []
        seen = set()
        for index, raw in enumerate(providers):
            if not isinstance(raw, dict):
                raise ContextBlueprintError(f"Blueprint {purpose} provider #{index + 1} must be a mapping.")
            key = str(raw.get("key") or "").strip()
            if not key or key in seen:
                raise ContextBlueprintError(f"Blueprint {purpose} has an empty or duplicate provider key: {key!r}")
            seen.add(key)
            options = raw.get("options", {}) or {}
            if not isinstance(options, dict):
                raise ContextBlueprintError(f"Blueprint {purpose} provider {key} options must be a mapping.")
            normalized.append(
                {
                    "key": key,
                    "enabled": bool(raw.get("enabled", True)),
                    "order": int(raw.get("order", index * 10)),
                    "token_limit": max(0, min(int(raw.get("token_limit", 0) or 0), 100_000)),
                    "options": dict(options),
                }
            )
        metadata = value.get("metadata", {}) or {}
        if not isinstance(metadata, dict):
            raise ContextBlueprintError(f"Blueprint {purpose} metadata must be a mapping.")
        return {
            "purpose": purpose,
            "enabled": bool(value.get("enabled", True)),
            "token_budget": max(0, min(int(value.get("token_budget", 0) or 0), 100_000)),
            "providers": normalized,
            "system_prompt": str(value.get("system_prompt") or "")[:40_000],
            "prompt_prefix": str(value.get("prompt_prefix") or "")[:40_000],
            "metadata": dict(metadata),
            "revision": int(value.get("revision", 0) or 0),
        }

    def _resolved(self, snapshot: dict) -> ResolvedContextBlueprint:
        validated = self._validate_snapshot(snapshot["purpose"], snapshot)
        return ResolvedContextBlueprint(
            purpose=validated["purpose"],
            enabled=validated["enabled"],
            token_budget=validated["token_budget"],
            providers=tuple(ProviderPlan(**row) for row in validated["providers"]),
            system_prompt=validated["system_prompt"],
            prompt_prefix=validated["prompt_prefix"],
            revision=int(snapshot.get("revision", 0) or 0),
            source=str(snapshot.get("source") or "settings"),
        )

    @staticmethod
    def _model_snapshot(row: ContextBlueprint | None) -> dict:
        if row is None:
            return {}
        return {
            "purpose": row.purpose,
            "enabled": row.enabled,
            "token_budget": row.token_budget,
            "providers": list(row.providers or []),
            "system_prompt": row.system_prompt,
            "prompt_prefix": row.prompt_prefix,
            "metadata": dict(row.metadata or {}),
            "revision": row.revision,
        }

    @staticmethod
    def _comparable(snapshot: dict | None) -> dict | None:
        if snapshot is None:
            return None
        return {key: snapshot.get(key) for key in ("enabled", "token_budget", "providers", "system_prompt", "prompt_prefix", "metadata")}


blueprint_service = ContextBlueprintService()
