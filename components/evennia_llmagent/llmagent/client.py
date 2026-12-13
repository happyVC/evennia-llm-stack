from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from twisted.internet import defer, protocol, reactor
from twisted.web.client import Agent, HTTPConnectionPool, readBody
from twisted.web.http_headers import Headers
from twisted.web.iweb import IBodyProducer
from zope.interface import implementer


class LLMAgentClientError(RuntimeError):
    pass


class LLMAgentTransportError(LLMAgentClientError):
    pass


class LLMAgentRequestTimeout(LLMAgentTransportError):
    pass


class LLMAgentResponseError(LLMAgentClientError):
    pass


RESPONSE_FORMAT_MODES = {"auto", "json_schema", "json_object", "none"}


@dataclass(frozen=True, slots=True)
class LLMProviderConfig:
    """Resolved settings for one OpenAI-compatible completion request."""

    base_url: str
    model: str
    api_key: str = ""
    temperature: float = 0.2
    max_tokens: int = 220
    top_p: float | None = None
    response_format: str = "auto"
    request_body: Mapping[str, Any] = field(default_factory=dict)
    timeout: float = 45.0
    prompt_suffix: str = ""
    rp_enabled: bool = False


@implementer(IBodyProducer)
class _BytesProducer:
    def __init__(self, body: bytes):
        self.body = body
        self.length = len(body)

    def startProducing(self, consumer):
        consumer.write(self.body)
        return defer.succeed(None)

    def pauseProducing(self):
        pass

    def stopProducing(self):
        pass


def _close_base_urls() -> frozenset[str]:
    """Match the exact prefix used for chat/completions, including the API path."""
    if not settings.configured:
        return frozenset()
    urls = getattr(settings, "LLMAGENT_HTTP_CLOSE_BASE_URLS", ())
    if not isinstance(urls, (list, tuple, set, frozenset)) or any(
        not isinstance(url, str) or not url.strip().rstrip("/") for url in urls
    ):
        raise ImproperlyConfigured(
            "LLMAGENT_HTTP_CLOSE_BASE_URLS must be a collection of non-empty base URL strings."
        )
    return frozenset(url.strip().rstrip("/") for url in urls)


class OpenAICompatibleClient:
    """Non-blocking OpenAI-compatible chat client for LLMNPC intent selection."""

    def __init__(self, *, agent=None, clock=None):
        self.reactor = clock or reactor
        self._conn_pool = HTTPConnectionPool(self.reactor)
        self.agent = agent if agent is not None else Agent(self.reactor, pool=self._conn_pool)
        # An injected agent owns transport policy. Never bypass it for a matching URL.
        self._close_urls = _close_base_urls() if agent is None else frozenset()
        if self._close_urls:
            self._close_agent = Agent(
                self.reactor, pool=HTTPConnectionPool(self.reactor, persistent=False)
            )

    def complete_resolved(self, config, prompt: str, *, system: str | None = None):
        """Run one request from an immutable registry resolution snapshot."""

        return self.complete_with_config(
            _resolved_provider_config(config),
            prompt,
            system=system,
        )

    def complete_with_config(
        self,
        config: LLMProviderConfig,
        prompt: str,
        *,
        system: str | None = None,
    ) -> defer.Deferred:
        payload = dict(config.request_body or {})
        payload.update({
            "model": config.model,
            "messages": [
                {
                    "role": "system",
                    "content": system
                    or getattr(
                        settings,
                        "LLMAGENT_SYSTEM_PROMPT",
                        "Choose one legal LLM NPC intent. Return compact JSON only.",
                    ),
                },
                {"role": "user", "content": _append_prompt_suffix(prompt, config.prompt_suffix)},
            ],
            "temperature": config.temperature,
            "max_tokens": config.max_tokens,
        })
        if config.top_p is not None:
            payload["top_p"] = config.top_p
        return self._post_with_response_format(config, payload)

    def complete_structured_resolved(
        self,
        config,
        prompt: str,
        *,
        system: str,
        schema_name: str,
        schema: dict[str, Any],
    ) -> defer.Deferred:
        """Run a strict structured request from one resolved registry snapshot."""

        provider = _resolved_provider_config(config)
        payload = dict(provider.request_body or {})
        payload.update(
            {
                "model": provider.model,
                "messages": [
                    {"role": "system", "content": system},
                    {
                        "role": "user",
                        "content": _append_prompt_suffix(prompt, provider.prompt_suffix),
                    },
                ],
                "temperature": provider.temperature,
                "max_tokens": provider.max_tokens,
            }
        )
        if provider.top_p is not None:
            payload["top_p"] = provider.top_p
        response_format = {
            "type": "json_schema",
            "json_schema": {
                "name": str(schema_name or "structured_response")[:64],
                "strict": True,
                "schema": schema,
            },
        }
        return self._post_with_custom_schema(provider, payload, response_format)

    @defer.inlineCallbacks
    def _post_with_custom_schema(
        self,
        config: LLMProviderConfig,
        payload: dict[str, Any],
        response_format: dict[str, Any],
    ):
        rejected: list[str] = []
        for candidate in (response_format, _json_object_response_format(), None):
            request_payload = dict(payload)
            request_payload.pop("response_format", None)
            if candidate:
                request_payload["response_format"] = candidate
            try:
                return (yield self._post(config, request_payload))
            except _ResponseFormatRejected as err:
                rejected.append(str(err))
        detail = "; ".join(rejected) if rejected else "no compatible structured response mode succeeded"
        raise LLMAgentClientError(f"structured LLM request failed: {detail}")

    @defer.inlineCallbacks
    def _post_with_response_format(self, config: LLMProviderConfig, payload: dict[str, Any]):
        rejected: list[str] = []
        for response_format in _response_format_attempts(
            config.response_format,
            rp_enabled=config.rp_enabled,
        ):
            request_payload = dict(payload)
            request_payload.pop("response_format", None)
            if response_format:
                request_payload["response_format"] = response_format
            try:
                return (yield self._post(config, request_payload))
            except _ResponseFormatRejected as err:
                rejected.append(str(err))
        detail = "; ".join(rejected) if rejected else "no compatible response_format mode succeeded"
        raise LLMAgentClientError(f"LLM request failed after response_format fallbacks: {detail}")

    def _post(self, config: LLMProviderConfig, payload: dict[str, Any]) -> defer.Deferred:
        body = json.dumps(payload).encode("utf-8")
        headers = {b"Content-Type": [b"application/json"]}
        if config.api_key:
            headers[b"Authorization"] = [f"Bearer {config.api_key}".encode("utf-8")]
        base_url = config.base_url.rstrip("/")
        agent = self._close_agent if base_url in self._close_urls else self.agent
        request = agent.request(
            b"POST",
            (base_url + "/chat/completions").encode("utf-8"),
            Headers(headers),
            _BytesProducer(body),
        )
        request.addCallback(
            lambda response: readBody(response).addCallback(
                self._decode_response,
                response.code,
                "response_format" in payload,
            )
        )
        request.addTimeout(max(0.1, float(config.timeout)), self.reactor)
        request.addErrback(self._translate_failure)
        return request

    def _decode_response(self, body: bytes, status_code: int, requested_response_format: bool) -> str:
        text = body.decode("utf-8", errors="replace")
        if status_code < 200 or status_code >= 300:
            if requested_response_format and status_code in {400, 422}:
                raise _ResponseFormatRejected(status_code, text)
            raise LLMAgentTransportError(f"LLM request failed: HTTP {status_code} {text}")
        try:
            data = json.loads(text)
            choice = data["choices"][0]
            message = choice["message"]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as err:
            raise LLMAgentResponseError("LLM response did not contain choices[0].message.") from err
        if not isinstance(choice, Mapping) or not isinstance(message, Mapping):
            raise LLMAgentResponseError("LLM response choices[0].message was not an object.")
        return _message_text(message, finish_reason=choice.get("finish_reason"))

    def _translate_failure(self, failure):
        if failure.check(_ResponseFormatRejected, LLMAgentClientError):
            return failure
        if failure.check(defer.TimeoutError):
            return defer.fail(LLMAgentRequestTimeout("LLM request timed out."))
        if failure.check(defer.CancelledError):
            return failure
        return defer.fail(LLMAgentTransportError(f"LLM request failed: {failure.getErrorMessage()}"))


class _ResponseFormatRejected(RuntimeError):
    def __init__(self, code: int, body: str):
        super().__init__(f"HTTP {code} rejected response_format: {body}")


def normalize_response_format_mode(value: Any) -> str:
    mode = str(value or "auto").strip().lower().replace("-", "_")
    if mode in {"off", "false", "disabled", "no", "omit"}:
        return "none"
    if mode == "schema":
        return "json_schema"
    if mode == "json":
        return "json_object"
    if mode not in RESPONSE_FORMAT_MODES:
        raise LLMAgentClientError(
            f"Unsupported response_format preset value: {value!r}. "
            "Use auto, json_schema, json_object, or none."
        )
    return mode


def _resolved_provider_config(config) -> LLMProviderConfig:
    """Translate the public immutable contract into the transport contract."""

    return LLMProviderConfig(
        base_url=str(config.base_url),
        model=str(config.model),
        api_key=str(config.api_key or ""),
        temperature=float(config.temperature),
        max_tokens=int(config.max_tokens),
        top_p=config.top_p,
        response_format=normalize_response_format_mode(config.response_format),
        request_body=dict(config.provider_options or {}),
        timeout=float(config.timeout),
        prompt_suffix=str(config.prompt_suffix or ""),
        rp_enabled=bool(getattr(settings, "RP_ORCHESTRATION_ENABLED", False)),
    )


def _response_format_attempts(mode: Any, *, rp_enabled: bool = False) -> list[dict[str, Any] | None]:
    mode = normalize_response_format_mode(mode)
    if mode == "none":
        return [None]
    if mode == "json_object":
        return [_json_object_response_format(), None]
    if mode == "json_schema":
        return [_decision_response_format(rp_enabled=rp_enabled), None]
    return [_decision_response_format(rp_enabled=rp_enabled), _json_object_response_format(), None]


def _append_prompt_suffix(prompt: str, suffix: str) -> str:
    prompt = str(prompt or "").rstrip()
    suffix = str(suffix or "").strip()
    return f"{prompt}\n\n{suffix}" if suffix else prompt


def _message_text(message: Mapping[str, Any], *, finish_reason: Any = None) -> str:
    content = message.get("content")
    if isinstance(content, str) and content.strip():
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, Mapping):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        joined = "\n".join(parts)
        if joined.strip():
            return joined
    reasoning_present = any(
        isinstance(message.get(key), str) and bool(message.get(key).strip())
        for key in ("reasoning_content", "reasoning")
    )
    finish = str(finish_reason or "unknown")
    if reasoning_present:
        raise LLMAgentResponseError(
            "LLM response contained reasoning but no final content "
            f"(finish_reason={finish}). Increase the token budget or disable thinking output."
        )
    raise LLMAgentResponseError(f"LLM response contained no final content (finish_reason={finish}).")


def _float_value(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int_value(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _decision_response_format(*, rp_enabled: bool = False) -> dict:
    schema = _rp_decision_schema() if rp_enabled else _legacy_decision_schema()
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "llmagent_rp_decision" if rp_enabled else "llmagent_decision",
            "strict": True,
            "schema": schema,
        },
    }


def _legacy_decision_schema() -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "intent": {
                "type": "string",
                "enum": ["say", "sayto", "remember", "start_activity", "pin_easy", "none"],
            },
            "target": {"type": "string", "maxLength": 80},
            "text": {"type": "string", "maxLength": 240},
            "activity_key": {"type": "string", "maxLength": 80},
            "command": {"type": "string", "maxLength": 160},
            "memory": {"type": "string", "maxLength": 240},
            "reason": {"type": "string", "maxLength": 160},
            "metadata": {"type": "object", "additionalProperties": True},
        },
        "required": ["intent", "target", "text", "reason"],
    }


def _rp_decision_schema() -> dict:
    string_list = lambda maximum_items, maximum_length: {
        "type": "array",
        "maxItems": maximum_items,
        "items": {"type": "string", "maxLength": maximum_length},
    }
    plan_item = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "action_id": {"type": "string", "maxLength": 96},
            "earliest_second": {"type": "integer", "minimum": 0, "maximum": 31_536_000},
            "due_second": {"type": "integer", "minimum": 0, "maximum": 31_536_000},
            "priority": {"type": "integer", "minimum": 0, "maximum": 100},
            "hard_anchor": {"type": "boolean", "enum": [False]},
            "anchor_id": {"type": "string", "maxLength": 64},
            "note": {"type": "string", "maxLength": 160},
        },
        "required": ["action_id"],
    }
    commitment_item = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "op": {"type": "string", "enum": ["create"]},
            "action_id": {"type": "string", "maxLength": 96},
            "summary": {"type": "string", "maxLength": 320},
            "target_id": {"type": "integer", "minimum": 1},
            "earliest_second": {"type": "integer", "minimum": 0, "maximum": 31_536_000},
            "due_second": {"type": "integer", "minimum": 0, "maximum": 31_536_000},
            "priority": {"type": "integer", "minimum": 1, "maximum": 100},
            "interruptible": {"type": "boolean"},
        },
        "required": ["op", "action_id", "summary"],
    }
    experience_item = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "summary": {"type": "string", "maxLength": 480},
            "event_ids": {
                "type": "array",
                "minItems": 1,
                "maxItems": 5,
                "items": {"type": "integer", "minimum": 1},
            },
        },
        "required": ["summary", "event_ids"],
    }
    rp_patch = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "scene_goal": {"type": "string", "maxLength": 320},
            "stance": {"type": "string", "maxLength": 80},
            "attention_target_id": {"type": "integer", "minimum": 1},
            "preferred_tags": string_list(8, 48),
            "avoid_tags": string_list(8, 48),
            "open_threads": string_list(6, 160),
            "interrupt_triggers": string_list(6, 48),
            "ttl_game_seconds": {"type": "integer", "minimum": 1, "maximum": 86_400},
            "base_revision": {"type": "integer", "minimum": 0, "maximum": 2_000_000_000},
            "plan_patch": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "action_weight_patch": {
                        "type": "object",
                        "maxProperties": 8,
                        "additionalProperties": {"type": "number", "minimum": 0.1, "maximum": 3.0},
                    },
                    "daily_plan": {"type": "array", "maxItems": 12, "items": plan_item},
                    "notes": {"type": "string", "maxLength": 240},
                },
            },
            "commitment_ops": {"type": "array", "maxItems": 3, "items": commitment_item},
            "experience_candidates": {"type": "array", "maxItems": 3, "items": experience_item},
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "version": {"type": "string", "enum": ["rp.decision.v1"]},
            "visible_action": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "kind": {"type": "string", "enum": ["say", "sayto", "none"]},
                    "text": {"type": "string", "maxLength": 1200},
                    "target": {"type": "string", "maxLength": 80},
                    "target_id": {"type": "integer", "minimum": 1},
                },
                "required": ["kind"],
            },
            "rp_patch": rp_patch,
        },
        "required": ["version", "visible_action"],
    }


def _json_object_response_format() -> dict:
    return {"type": "json_object"}
