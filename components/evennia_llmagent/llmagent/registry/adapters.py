"""Built-in provider adapters."""

from __future__ import annotations

import json
from urllib.parse import urljoin

from twisted.internet import defer, reactor
from twisted.web.client import Agent, readBody
from twisted.web.http_headers import Headers

from .types import ResolvedLLMConfig


class OpenAICompatibleAdapter:
    """Bridge registry configs to the existing non-blocking OpenAI client."""

    def complete(self, config, prompt, *, system=None):
        from llmagent.client import OpenAICompatibleClient

        return OpenAICompatibleClient().complete_resolved(
            config,
            prompt,
            system=system,
        )

    def complete_structured(
        self,
        config,
        prompt,
        *,
        system,
        schema_name,
        schema,
    ):
        from llmagent.client import OpenAICompatibleClient

        return OpenAICompatibleClient().complete_structured_resolved(
            config,
            prompt,
            system=system,
            schema_name=schema_name,
            schema=schema,
        )

    @defer.inlineCallbacks
    def list_models(self, config: ResolvedLLMConfig):
        url = urljoin(config.base_url.rstrip("/") + "/", "models")
        headers = {b"Accept": [b"application/json"]}
        if config.api_key:
            headers[b"Authorization"] = [
                f"Bearer {config.api_key}".encode("utf-8")
            ]
        response = yield Agent(reactor).request(
            b"GET",
            url.encode("utf-8"),
            Headers(headers),
        )
        body = yield readBody(response)
        if response.code < 200 or response.code >= 300:
            raise RuntimeError(f"Provider model listing failed with HTTP {response.code}.")
        payload = json.loads(body.decode("utf-8"))
        rows = payload.get("data", []) if isinstance(payload, dict) else []
        return [str(row.get("id")) for row in rows if isinstance(row, dict) and row.get("id")]

    @defer.inlineCallbacks
    def probe(self, config: ResolvedLLMConfig):
        models = yield self.list_models(config)
        return {
            "endpoint_key": config.endpoint_key,
            "preset_key": config.preset_key,
            "model": config.model,
            "available": config.model in models,
            "model_count": len(models),
        }
