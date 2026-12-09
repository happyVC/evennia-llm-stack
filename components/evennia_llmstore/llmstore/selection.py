from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from django.conf import settings

from .models import LLMStore
from .services import MEMORY_ENTRY_TYPES, active_entries, normalize_terms
from .token_budget import estimate_tokens


_ASCII_TOKEN_RE = re.compile(r"^[a-z0-9_]+$")
_SHORT_ASCII_TOKEN_LENGTH = 2


@dataclass(frozen=True, slots=True)
class SelectedEntry:
    entry: LLMStore
    reason: str
    score: int
    token_cost: int
    provider: str = "llmstore"
    slot: str = ""


class ContextSelector:
    """Select LLMStore entries for a context request."""

    def select(self, request: Any, trace: Any) -> list[SelectedEntry]:
        candidates: list[SelectedEntry] = []
        entries = active_entries().filter(include_in_context=True)

        for entry in entries:
            accepted, reason, score = self._score(entry, request)
            token_cost = estimate_entry_tokens(entry)
            slot = entry.insertion_mode or ""
            if not accepted:
                trace.reject(
                    entry,
                    reason,
                    score=score,
                    token_cost=token_cost,
                    provider="llmstore",
                    slot=slot,
                )
                continue
            candidates.append(
                SelectedEntry(
                    entry=entry,
                    reason=reason,
                    score=score,
                    token_cost=token_cost,
                    slot=slot,
                )
            )

        candidates.sort(
            key=lambda item: (
                -item.score,
                -item.entry.priority,
                -item.entry.importance,
                -getattr(item.entry, "id", 0),
            )
        )

        selected: list[SelectedEntry] = []
        budget = request.token_budget
        defer_budget = bool(getattr(request, "defer_llmstore_budget", False))
        memory_top_k = _bounded_setting_int("LLMSTORE_MEMORY_TOP_K", 6, 0, 100)
        memory_token_budget = _bounded_setting_int("LLMSTORE_MEMORY_TOKEN_LIMIT", 3000, 0, 100000)
        summary_token_budget = _bounded_setting_int(
            "LLMSTORE_MEMORY_SUMMARY_TOKEN_LIMIT", 800, 0, 100000
        )
        memory_count = 0
        memory_tokens = 0
        summary_tokens = 0
        for item in candidates:
            is_memory_event = item.entry.entry_type == LLMStore.EntryType.MEMORY_EVENT
            is_memory_summary = item.entry.entry_type == LLMStore.EntryType.MEMORY_SUMMARY
            if is_memory_event:
                if memory_count >= memory_top_k:
                    trace.reject(
                        item.entry,
                        "memory top-k exhausted",
                        score=item.score,
                        token_cost=item.token_cost,
                        provider=item.provider,
                        slot=item.slot,
                    )
                    continue
            if is_memory_event or is_memory_summary:
                if memory_tokens + item.token_cost > memory_token_budget:
                    trace.reject(
                        item.entry,
                        "memory token budget exhausted",
                        score=item.score,
                        token_cost=item.token_cost,
                        provider=item.provider,
                        slot=item.slot,
                    )
                    continue
            if is_memory_summary and summary_tokens + item.token_cost > summary_token_budget:
                trace.reject(
                    item.entry,
                    "memory summary token budget exhausted",
                    score=item.score,
                    token_cost=item.token_cost,
                    provider=item.provider,
                    slot=item.slot,
                )
                continue
            if not defer_budget and item.token_cost > budget:
                trace.reject(
                    item.entry,
                    "token budget exhausted",
                    score=item.score,
                    token_cost=item.token_cost,
                    provider=item.provider,
                    slot=item.slot,
                )
                continue
            selected.append(item)
            trace.select(
                item.entry,
                item.reason,
                score=item.score,
                token_cost=item.token_cost,
                provider=item.provider,
                slot=item.slot,
            )
            if not defer_budget:
                budget -= item.token_cost
            if is_memory_event:
                memory_count += 1
            if is_memory_event or is_memory_summary:
                memory_tokens += item.token_cost
            if is_memory_summary:
                summary_tokens += item.token_cost
        return selected

    def _score(self, entry: LLMStore, request: Any) -> tuple[bool, str, int]:
        blocked = self._blocked_reason(entry, request)
        if blocked:
            return False, blocked, 0

        score = entry.priority * 10 + entry.importance
        reasons: list[str] = []

        if entry.always_on:
            return True, "always_on", score + 1000

        character_id = getattr(request.character, "id", None)
        target_id = getattr(request.target, "id", None) if request.target else None
        location_id = getattr(request.location, "id", None) if request.location else None

        is_memory_event = entry.entry_type == LLMStore.EntryType.MEMORY_EVENT
        if entry.scope == LLMStore.Scope.CHARACTER and entry.character_id == character_id:
            score += 220
            if not is_memory_event:
                reasons.append("same character")
        if request.target and entry.target_id == target_id:
            score += 200
            reasons.append("same target")
        if request.location and entry.location_id == location_id:
            score += 180
            reasons.append("same location")
        if entry.entry_type in MEMORY_ENTRY_TYPES and entry.actor_id == character_id:
            score += 120
            if not is_memory_event:
                reasons.append("actor memory")

        if is_memory_event and entry.importance >= 80:
            score += entry.importance
            reasons.append("high salience")

        keyword_reason, keyword_score = self._keyword_score(entry, request)
        if keyword_score:
            score += keyword_score
            reasons.append(keyword_reason)

        if entry.scope == LLMStore.Scope.GLOBAL and keyword_score:
            score += 20
        if entry.memory_state == LLMStore.MemoryState.PINNED:
            score += 200
            reasons.append("pinned")

        if not reasons:
            return False, "not relevant to request", score
        return True, ", ".join(reasons), score

    def _blocked_reason(self, entry: LLMStore, request: Any) -> str | None:
        character_id = getattr(request.character, "id", None)
        if entry.visibility == LLMStore.Visibility.STAFF:
            return "staff-only"
        if entry.visibility == LLMStore.Visibility.PRIVATE and entry.character_id != character_id:
            return "private to another character"
        if (
            entry.scope in {LLMStore.Scope.CHARACTER, LLMStore.Scope.NPC}
            and entry.character_id is not None
            and entry.character_id != character_id
        ):
            return "scoped to another character"
        if entry.memory_state == LLMStore.MemoryState.FORGOTTEN:
            return "memory forgotten"
        if entry.memory_state == LLMStore.MemoryState.SUPERSEDED:
            return "memory superseded"
        return None

    def _keyword_score(self, entry: LLMStore, request: Any) -> tuple[str, int]:
        haystack = build_request_haystack(request)
        terms = [term for term in normalize_terms(haystack) if len(term) >= 3]
        keys = [str(key).strip().lower() for key in entry.keys or [] if str(key).strip()]
        secondary = [str(key).strip().lower() for key in entry.secondary_keys or [] if str(key).strip()]
        all_keys = keys + secondary

        if not all_keys:
            text = f"{entry.title} {entry.body} {entry.summary}".lower()
            if any(term in text for term in terms):
                return "text term match", 20
            return "", 0

        if entry.match_mode == LLMStore.MatchMode.ALL:
            matched = all(_key_matches(key, haystack, terms) for key in all_keys)
            return ("all keys match", 110) if matched else ("", 0)

        if entry.match_mode == LLMStore.MatchMode.REGEX:
            matched = any(_regex_matches(pattern, haystack) for pattern in all_keys)
            return ("regex key match", 100) if matched else ("", 0)

        primary_hits = sum(1 for key in keys if _key_matches(key, haystack, terms))
        secondary_hits = sum(1 for key in secondary if _key_matches(key, haystack, terms))
        score = primary_hits * 70 + secondary_hits * 35
        if score:
            reason = "primary key match" if primary_hits else "secondary key match"
            if primary_hits and secondary_hits:
                reason = "primary and secondary key match"
            return reason, score
        return "", 0


def estimate_entry_tokens(entry: LLMStore) -> int:
    body = entry.summary or entry.body
    measured = estimate_tokens(f"{entry.title or entry.entry_type}\n{body}")
    return max(16, int(entry.token_estimate or 0), measured)


def build_request_haystack(request: Any) -> str:
    parts = [
        request.input_text,
        getattr(request.character, "key", ""),
        getattr(request.target, "key", "") if request.target else "",
        str(getattr(getattr(request.target, "db", None), "desc", "") or "") if request.target else "",
        getattr(request.location, "key", "") if request.location else "",
        str(getattr(getattr(request.location, "db", None), "desc", "") or "") if request.location else "",
        " ".join(str(getattr(event, "body", "") or "") for event in getattr(request, "recent_events", ()) or ()),
    ]
    return " ".join(str(part) for part in parts if part).lower()


def _key_matches(key: str, haystack: str, terms: list[str]) -> bool:
    if _is_single_cjk_token(key):
        return False
    if _is_short_ascii_token(key):
        return _exact_ascii_token_matches(key, haystack, terms)
    return key in haystack or any(_term_overlaps_key(key, term) for term in terms)


def _term_overlaps_key(key: str, term: str) -> bool:
    if not term:
        return False
    if key in term:
        return True
    if _is_short_ascii_token(term) or _is_single_cjk_token(term):
        return False
    return len(term) >= 3 and term in key


def _exact_ascii_token_matches(key: str, haystack: str, terms: list[str]) -> bool:
    if key in terms:
        return True
    pattern = rf"(?<![a-z0-9_]){re.escape(key)}(?![a-z0-9_])"
    return re.search(pattern, haystack) is not None


def _is_short_ascii_token(value: str) -> bool:
    return len(value) <= _SHORT_ASCII_TOKEN_LENGTH and _ASCII_TOKEN_RE.fullmatch(value) is not None


def _is_single_cjk_token(value: str) -> bool:
    return len(value) == 1 and _is_cjk_char(value)


def _is_cjk_char(value: str) -> bool:
    codepoint = ord(value)
    return (
        0x3400 <= codepoint <= 0x4DBF
        or 0x4E00 <= codepoint <= 0x9FFF
        or 0xF900 <= codepoint <= 0xFAFF
        or 0x20000 <= codepoint <= 0x2A6DF
        or 0x2A700 <= codepoint <= 0x2B73F
        or 0x2B740 <= codepoint <= 0x2B81F
        or 0x2B820 <= codepoint <= 0x2CEAF
    )


def _regex_matches(pattern: str, haystack: str) -> bool:
    try:
        return re.search(pattern, haystack, flags=re.IGNORECASE) is not None
    except re.error:
        return False


def _bounded_setting_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))
