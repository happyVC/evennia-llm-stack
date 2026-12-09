"""Game-extensible policy hooks for conversation eligibility and scoring."""

from __future__ import annotations

from dataclasses import dataclass, replace
from importlib import import_module

from django.conf import settings

from llmagent.models import ConversationParticipant, LLMAgentProfile


@dataclass(frozen=True, slots=True)
class ConversationCandidate:
    obj: object
    score: float = 0.5
    reason: str = "same room"


@dataclass(frozen=True, slots=True)
class ConversationPolicyDecision:
    allowed: bool
    reason_code: str = ""
    decision: str | None = None


class DefaultConversationPolicy:
    """Safe default policy with no host-game semantics."""

    immobile_statuses = {"eating", "lying down", "working", "unconscious"}

    def candidates(self, initiator, location):
        if not location:
            return []
        results = []
        for obj in list(getattr(location, "contents", ()) or ()):
            if obj == initiator or getattr(obj, "destination", None) is not None:
                continue
            decision = self.preflight_invite(initiator, obj, {"location": location})
            if decision.allowed:
                results.append(ConversationCandidate(obj=obj))
        return results

    def preflight_invite(self, initiator, invitee, context):
        if not initiator or not invitee or initiator == invitee:
            return ConversationPolicyDecision(False, "invalid_target")
        location = context.get("location") or getattr(initiator, "location", None)
        if not location or getattr(invitee, "location", None) != location:
            return ConversationPolicyDecision(False, "not_same_location")
        if ConversationParticipant.objects.filter(
            object_id__in=[initiator.id, invitee.id],
            active=True,
        ).exists():
            return ConversationPolicyDecision(False, "already_in_conversation")
        if self._is_busy(initiator) or self._is_busy(invitee):
            return ConversationPolicyDecision(False, "busy")
        if not self._is_addressable(invitee):
            return ConversationPolicyDecision(False, "unavailable")
        return ConversationPolicyDecision(True)

    def score_candidate(self, initiator, candidate, context):
        return candidate

    def deterministic_response(self, session, responder, context):
        if self._is_busy(responder):
            return ConversationPolicyDecision(False, "busy", "decline")
        return ConversationPolicyDecision(True)

    def should_interrupt(self, session, event, context):
        participants = [row.object for row in session.participants.all() if row.active]
        if len(participants) != 2:
            return ConversationPolicyDecision(False, "participant_missing", "interrupt")
        if any(getattr(obj, "location", None) != session.location for obj in participants):
            return ConversationPolicyDecision(False, "location_changed", "interrupt")
        if any(self._is_busy(obj) for obj in participants):
            return ConversationPolicyDecision(False, "busy", "interrupt")
        return ConversationPolicyDecision(True)

    def should_continue(self, session, context):
        return self.should_interrupt(session, None, context)

    def _is_busy(self, obj) -> bool:
        if bool(getattr(obj, "in_combat", False)):
            return True
        try:
            statuses = set(obj.tags.get(category="status", return_list=True) or [])
        except Exception:
            statuses = set()
        return bool(statuses.intersection(self.immobile_statuses))

    @staticmethod
    def _is_addressable(obj) -> bool:
        if LLMAgentProfile.objects.filter(npc=obj, active=True).exists():
            return True
        if bool(getattr(obj, "has_account", False)):
            return True
        db = getattr(obj, "db", None)
        return bool(db and getattr(db, "is_player", False))


def get_policy():
    dotted_path = str(
        getattr(
            settings,
            "LLMAGENT_CONVERSATION_POLICY_CLASS",
            "llmagent.conversation.policy.DefaultConversationPolicy",
        )
    )
    module_name, attribute = dotted_path.rsplit(".", 1)
    policy = getattr(import_module(module_name), attribute)
    return policy() if isinstance(policy, type) else policy


def score_candidates(initiator, candidates, context):
    policy = get_policy()
    scored = []
    for candidate in candidates:
        value = policy.score_candidate(initiator, candidate, context)
        if value is not None:
            scored.append(value if isinstance(value, ConversationCandidate) else replace(candidate, score=float(value)))
    return sorted(scored, key=lambda item: (-float(item.score), int(getattr(item.obj, "id", 0) or 0)))
