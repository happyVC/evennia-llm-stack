"""Validation shared by registry models, Facade, commands, and bootstrap."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any


KEY_RE = re.compile(r"^[a-z][a-z0-9_.-]{1,95}$")
RESPONSE_FORMATS = {"auto", "json_schema", "json_object", "none"}
STANDARD_PARAMETER_KEYS = {
    "temperature",
    "max_tokens",
    "top_p",
    "response_format",
    "prompt_suffix",
    "timeout",
}
PURPOSE_POLICY_KEYS = {
    "temperature",
    "max_tokens",
    "work_class",
    "parallel_group",
    "priority",
    "queue_deadline_seconds",
    "total_deadline_seconds",
    "enabled",
}
RESERVED_PROVIDER_OPTION_KEYS = STANDARD_PARAMETER_KEYS | {"model"}
SENSITIVE_KEY_PARTS = {
    "api_key",
    "apikey",
    "authorization",
    "credential",
    "credentials",
    "secret",
    "token",
}


class RegistryValidationError(ValueError):
    pass


def validate_key(value: Any, *, label: str = "key") -> str:
    value = str(value or "").strip()
    if not KEY_RE.fullmatch(value):
        raise RegistryValidationError(
            f"{label} must use 2-96 lowercase letters, numbers, dots, underscores, or hyphens."
        )
    return value


def validate_provider_options(value: Any) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, Mapping):
        raise RegistryValidationError("provider_options must be an object.")
    reserved = RESERVED_PROVIDER_OPTION_KEYS.intersection(value)
    if reserved:
        raise RegistryValidationError(
            "provider_options cannot contain canonical fields: "
            + ", ".join(sorted(reserved))
        )
    sensitive = _sensitive_paths(value)
    if sensitive:
        raise RegistryValidationError(
            "provider_options cannot contain credentials: "
            + ", ".join(sorted(sensitive))
        )
    return dict(value)


def _sensitive_paths(value: Any, prefix: str = "") -> list[str]:
    found = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_text = str(key)
            normalized = key_text.lower().replace("-", "_")
            path = f"{prefix}.{key_text}" if prefix else key_text
            if any(part in normalized for part in SENSITIVE_KEY_PARTS):
                found.append(path)
            found.extend(_sensitive_paths(item, path))
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for index, item in enumerate(value):
            found.extend(_sensitive_paths(item, f"{prefix}[{index}]"))
    return found


def normalize_parameters(value: Any) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, Mapping):
        raise RegistryValidationError("parameters must be an object.")
    unknown = set(value).difference(STANDARD_PARAMETER_KEYS)
    if unknown:
        raise RegistryValidationError(
            "Unknown canonical parameters: " + ", ".join(sorted(unknown))
        )
    result = dict(value)
    if "temperature" in result:
        result["temperature"] = float(result["temperature"])
        if result["temperature"] < 0:
            raise RegistryValidationError("temperature must be non-negative.")
    if "max_tokens" in result:
        result["max_tokens"] = int(result["max_tokens"])
        if result["max_tokens"] <= 0:
            raise RegistryValidationError("max_tokens must be positive.")
    if "top_p" in result and result["top_p"] is not None:
        result["top_p"] = float(result["top_p"])
        if not 0 < result["top_p"] <= 1:
            raise RegistryValidationError("top_p must be in (0, 1].")
    if "response_format" in result:
        result["response_format"] = str(result["response_format"]).strip().lower()
        if result["response_format"] not in RESPONSE_FORMATS:
            raise RegistryValidationError(
                "response_format must be auto, json_schema, json_object, or none."
            )
    if "prompt_suffix" in result:
        result["prompt_suffix"] = str(result["prompt_suffix"] or "").strip()
    if "timeout" in result:
        result["timeout"] = float(result["timeout"])
        if result["timeout"] <= 0:
            raise RegistryValidationError("timeout must be positive.")
    return result


def normalize_purpose_policy(value: Any) -> dict[str, Any]:
    """Validate editable per-purpose generation and dispatch policy values."""

    if value in (None, ""):
        return {}
    if not isinstance(value, Mapping):
        raise RegistryValidationError("purpose policy must be an object.")
    unknown = set(value).difference(PURPOSE_POLICY_KEYS)
    if unknown:
        raise RegistryValidationError(
            "Unknown purpose policy fields: " + ", ".join(sorted(unknown))
        )
    result = dict(value)
    if result.get("temperature") is not None:
        result["temperature"] = float(result["temperature"])
        if result["temperature"] < 0:
            raise RegistryValidationError("temperature must be non-negative.")
    if result.get("max_tokens") is not None:
        result["max_tokens"] = int(result["max_tokens"])
        if result["max_tokens"] <= 0:
            raise RegistryValidationError("max_tokens must be positive.")
    for key in ("work_class", "parallel_group"):
        if key in result:
            result[key] = str(result[key] or "").strip()
            if result[key]:
                validate_key(result[key], label=key)
    if result.get("priority") is not None:
        result["priority"] = int(result["priority"])
        if result["priority"] < 0:
            raise RegistryValidationError("priority must be non-negative.")
    for key in ("queue_deadline_seconds", "total_deadline_seconds"):
        if result.get(key) is not None:
            result[key] = float(result[key])
            if result[key] <= 0:
                raise RegistryValidationError(f"{key} must be positive.")
    if "enabled" in result:
        result["enabled"] = bool(result["enabled"])
    return result


def validate_capabilities(value: Any) -> tuple[str, ...]:
    if value in (None, ""):
        return ()
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise RegistryValidationError("capabilities must be a list of strings.")
    result = []
    for item in value:
        item = validate_key(item, label="capability")
        if item not in result:
            result.append(item)
    return tuple(result)


def validate_fallbacks(value: Any, *, primary: str = "") -> tuple[str, ...]:
    if value in (None, ""):
        return ()
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise RegistryValidationError("fallback_preset_keys must be a list.")
    result = []
    for item in value:
        item = validate_key(item, label="fallback preset key")
        if item == primary:
            raise RegistryValidationError("A primary preset cannot also be its fallback.")
        if item not in result:
            result.append(item)
    return tuple(result)
