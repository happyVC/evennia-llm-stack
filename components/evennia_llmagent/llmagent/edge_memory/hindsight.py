from __future__ import annotations

import json
import os
from typing import Any

from django.conf import settings
from twisted.internet import defer, reactor
from twisted.web.client import Agent, readBody
from twisted.web.http_headers import Headers
from twisted.web.iweb import IBodyProducer
from zope.interface import implementer

from .backend import MemoryBackendError
from .types import (
    HealthResult,
    MemoryEpisode,
    MemoryHit,
    MemoryQuery,
    MemoryReceipt,
    RecallResult,
)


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


class HindsightBackend:
    """Non-blocking adapter for the self-hosted Hindsight HTTP API."""

    key = "hindsight"

    def __init__(self, *, agent=None, clock=None, base_url=None, api_key=None):
        self.reactor = clock or reactor
        self.agent = agent or Agent(self.reactor)
        self.base_url = str(
            base_url
            or getattr(
                settings,
                "LLMAGENT_HINDSIGHT_BASE_URL",
                "http://127.0.0.1:8888",
            )
        ).rstrip("/")
        self.api_key = str(
            api_key
            if api_key is not None
            else (
                os.environ.get("LLMAGENT_HINDSIGHT_API_KEY")
                or getattr(settings, "LLMAGENT_HINDSIGHT_API_KEY", "")
            )
        ).strip()

    def health(self):
        deferred = self._request("GET", "/health")

        def parsed(payload):
            status = str(
                payload.get("status")
                or payload.get("state")
                or "ok"
            ).lower()
            healthy = status in {"ok", "healthy", "ready", "up"}
            return HealthResult(
                backend=self.key,
                healthy=healthy,
                status=status,
                detail=str(payload.get("detail") or payload.get("message") or "")[:1000],
                trace=_safe_trace(payload),
            )

        return deferred.addCallback(parsed)

    def retain(self, space, episode: MemoryEpisode, *, operation_id: str):
        metadata = {
            str(key): _metadata_value(value)
            for key, value in dict(episode.metadata or {}).items()
        }
        metadata["evidence_refs"] = json.dumps(
            list(episode.evidence_refs),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        body = {
            "items": [
                {
                    "content": episode.text,
                    "context": "Evennia NPC private experience",
                    "timestamp": episode.occurred_at.isoformat(),
                    "metadata": metadata,
                    "document_id": episode.document_id,
                    "tags": list(episode.tags),
                }
            ],
            "async": bool(
                getattr(settings, "LLMAGENT_HINDSIGHT_RETAIN_ASYNC", True)
            ),
            "operation_id": str(operation_id),
        }
        deferred = self._request(
            "POST",
            f"/v1/default/banks/{space.external_bank_id}/memories",
            body,
        )

        def parsed(payload):
            external_operation_id = str(
                payload.get("operation_id")
                or payload.get("id")
                or operation_id
            )
            status = str(payload.get("status") or "accepted").lower()
            return MemoryReceipt(
                backend=self.key,
                external_document_id=episode.document_id,
                external_operation_id=external_operation_id,
                status=status,
                trace=_safe_trace(payload),
            )

        return deferred.addCallback(parsed)

    def operation(self, space, operation_id: str):
        return self._request(
            "GET",
            (
                f"/v1/default/banks/{space.external_bank_id}/operations/"
                f"{operation_id}"
            ),
        )

    def recall(self, space, query: MemoryQuery):
        body = {
            "query": query.text,
            "types": list(query.memory_types),
            "budget": query.budget,
            "max_tokens": int(query.max_tokens),
            "query_timestamp": query.query_timestamp.isoformat(),
            "tags": list(query.tags),
            "trace": True,
        }
        deferred = self._request(
            "POST",
            f"/v1/default/banks/{space.external_bank_id}/memories/recall",
            body,
        )

        def parsed(payload):
            raw_hits = (
                payload.get("results")
                or payload.get("memories")
                or payload.get("hits")
                or []
            )
            hits = []
            for index, item in enumerate(raw_hits):
                if not isinstance(item, dict):
                    continue
                text = str(
                    item.get("text")
                    or item.get("content")
                    or item.get("memory")
                    or ""
                ).strip()
                if not text:
                    continue
                metadata = dict(item.get("metadata") or {})
                refs = _evidence_refs(metadata, item)
                score = item.get("score")
                nested_scores = item.get("scores")
                if score is None and isinstance(nested_scores, dict):
                    for key in ("final", "combined", "reranker"):
                        if nested_scores.get(key) is not None:
                            score = nested_scores[key]
                            break
                try:
                    score = float(score) if score is not None else None
                except (TypeError, ValueError):
                    score = None
                hits.append(
                    MemoryHit(
                        backend=self.key,
                        external_memory_id=str(
                            item.get("id")
                            or item.get("memory_id")
                            or f"result-{index + 1}"
                        ),
                        text=text[:12000],
                        memory_type=str(
                            item.get("type")
                            or item.get("memory_type")
                            or "observation"
                        )[:32],
                        score=score,
                        occurred_at=str(
                            item.get("timestamp")
                            or item.get("occurred_at")
                            or ""
                        )[:64],
                        evidence_refs=tuple(refs),
                        trace=_safe_trace(item),
                    )
                )
            hits = tuple(hits[: int(query.top_k)])
            return RecallResult(
                backend=self.key,
                hits=hits,
                trace=_safe_trace(payload),
            )

        return deferred.addCallback(parsed)

    def seal(self, space):
        # Hindsight banks remain auditable. Query isolation is enforced by the
        # active MemoryEpoch/MemorySpace selected locally, not by deletion.
        return defer.succeed(
            MemoryReceipt(
                backend=self.key,
                external_document_id="",
                external_operation_id="",
                status="sealed_locally",
                trace={"bank_id": space.external_bank_id},
            )
        )

    @defer.inlineCallbacks
    def _request(self, method: str, path: str, body: dict[str, Any] | None = None):
        payload = (
            json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if body is not None
            else b""
        )
        headers = {
            b"accept": [b"application/json"],
            b"content-type": [b"application/json"],
        }
        if self.api_key:
            headers[b"authorization"] = [
                f"Bearer {self.api_key}".encode("utf-8")
            ]
        response = yield self.agent.request(
            method.encode("ascii"),
            f"{self.base_url}{path}".encode("utf-8"),
            Headers(headers),
            _BytesProducer(payload) if body is not None else None,
        )
        raw = yield readBody(response)
        preview = raw.decode("utf-8", errors="replace")[:4000]
        if not 200 <= int(response.code) < 300:
            raise MemoryBackendError(
                f"Hindsight HTTP {response.code}: {preview[:1000]}"
            )
        if not raw:
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            raise MemoryBackendError(
                f"Hindsight returned invalid JSON: {preview[:1000]}"
            ) from err
        if not isinstance(parsed, dict):
            raise MemoryBackendError("Hindsight response must be a JSON object")
        return parsed


def _metadata_value(value: Any) -> str:
    if isinstance(value, str):
        return value[:2000]
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )[:2000]


def _evidence_refs(metadata: dict[str, Any], item: dict[str, Any]) -> list[str]:
    raw = item.get("evidence_refs") or metadata.get("evidence_refs") or []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            raw = [raw]
    if not isinstance(raw, list):
        return []
    return [str(value)[:160] for value in raw[:100]]


def _safe_trace(payload: dict[str, Any]) -> dict[str, Any]:
    trace = payload.get("trace")
    if isinstance(trace, dict):
        return trace
    result = {}
    for key in ("operation_id", "request_id", "status", "duration_ms", "latency_ms"):
        if key in payload:
            result[key] = payload[key]
    return result
