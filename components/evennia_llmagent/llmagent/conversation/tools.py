"""Transactional facade for persistent conversation lifecycle operations."""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from activity.tools import tools as activity_tools
from llmagent.models import (
    ConversationParticipant,
    ConversationSession,
    ConversationTurn,
    ConversationTurnRequest,
    LLMAgentProfile,
)

from .policy import get_policy, score_candidates


class ConversationToolError(ValueError):
    """Stable public error raised for invalid conversation operations."""


TERMINAL_STATUSES = {
    ConversationSession.Status.CLOSED,
    ConversationSession.Status.DECLINED,
    ConversationSession.Status.EXPIRED,
    ConversationSession.Status.INTERRUPTED,
    ConversationSession.Status.FAILED,
}


class ConversationTools:
    """Stable game-facing facade; callers must not mutate conversation rows directly."""

    def candidates(self, initiator, *, location=None, limit=None):
        self._require_enabled()
        location = location or getattr(initiator, "location", None)
        policy = get_policy()
        values = policy.candidates(initiator, location)
        values = score_candidates(initiator, values, {"location": location})
        maximum = _bounded_int(
            "LLMAGENT_CONVERSATION_CANDIDATE_LIMIT",
            5 if limit is None else int(limit),
            1,
            50,
        )
        return values[:maximum]

    def propose(
        self,
        *,
        initiator,
        invitee,
        topic="",
        goal="",
        source="api",
        metadata=None,
        visible_text="",
    ) -> ConversationSession:
        self._require_enabled()
        location = getattr(initiator, "location", None)
        decision = get_policy().preflight_invite(
            initiator,
            invitee,
            {"location": location, "source": source},
        )
        if not decision.allowed:
            raise ConversationToolError(decision.reason_code or "conversation invitation is not allowed")
        now = timezone.now()
        game_second = _now_second()
        try:
            with transaction.atomic():
                if self.active_for(initiator) or self.active_for(invitee):
                    raise ConversationToolError("a participant is already in another conversation")
                session = ConversationSession.objects.create(
                    initiator=initiator,
                    location=location,
                    topic=_text(topic, 320),
                    goal=_text(goal, 480),
                    max_turns=_bounded_int("LLMAGENT_CONVERSATION_MAX_TURNS", 8, 1, 50),
                    closing_turns_remaining=_bounded_int(
                        "LLMAGENT_CONVERSATION_CLOSING_TURNS", 1, 0, 3
                    ),
                    started_game_second=game_second,
                    last_turn_game_second=game_second,
                    deadline_game_second=game_second
                    + _bounded_int("LLMAGENT_CONVERSATION_MAX_GAME_SECONDS", 900, 1, 86400),
                    invite_expires_at=now
                    + timedelta(
                        seconds=_bounded_int(
                            "LLMAGENT_CONVERSATION_INVITE_EXPIRES_REAL_SECONDS",
                            30,
                            1,
                            3600,
                        )
                    ),
                    idle_expires_at=now
                    + timedelta(
                        seconds=_bounded_int(
                            "LLMAGENT_CONVERSATION_IDLE_EXPIRES_REAL_SECONDS",
                            90,
                            1,
                            3600,
                        )
                    ),
                    source=_text(source, 32) or "api",
                    metadata=dict(metadata or {}),
                )
                ConversationParticipant.objects.bulk_create(
                    [
                        ConversationParticipant(
                            session=session,
                            object=initiator,
                            role=ConversationParticipant.Role.INITIATOR,
                            state=ConversationParticipant.State.ACCEPTED,
                            joined_at=now,
                        ),
                        ConversationParticipant(
                            session=session,
                            object=invitee,
                            role=ConversationParticipant.Role.INVITEE,
                            state=ConversationParticipant.State.INVITED,
                        ),
                    ]
                )
                if source in {"crawler", "event"} and _has_profile(initiator):
                    self._queue_request_locked(
                        session,
                        initiator,
                        ConversationTurnRequest.Kind.INVITATION,
                        turn_index=0,
                    )
                else:
                    self._record_invitation_locked(
                        session,
                        visible_text=_text(visible_text, _visible_char_limit())
                        or _text(topic, _visible_char_limit())
                        or "Would you like to talk?",
                    )
                return session
        except IntegrityError as err:
            raise ConversationToolError("a participant is already reserved by another conversation") from err

    def start_accepted(
        self,
        *,
        initiator,
        invitee,
        topic="",
        goal="",
        source="api",
        metadata=None,
        authority_mode="free",
        schedule_turns=True,
        lifecycle_policy="default",
    ) -> ConversationSession:
        """Create an already-consented two-person session through the facade."""

        self._require_enabled()
        location = getattr(initiator, "location", None)
        if location is None or location != getattr(invitee, "location", None):
            raise ConversationToolError("accepted participants must share a location")
        if authority_mode not in {"free", "actions_only", "full_beat"}:
            raise ConversationToolError("unsupported authority mode")
        if lifecycle_policy not in {"default", "host_managed"}:
            raise ConversationToolError("unsupported lifecycle policy")
        now = timezone.now()
        game_second = _now_second()
        session_metadata = dict(metadata or {})
        session_metadata["lifecycle_policy"] = lifecycle_policy
        try:
            with transaction.atomic():
                if self.active_for(initiator) or self.active_for(invitee):
                    raise ConversationToolError("a participant is already in another conversation")
                session = ConversationSession.objects.create(
                    status=ConversationSession.Status.ACTIVE,
                    authority_mode=authority_mode,
                    initiator=initiator,
                    location=location,
                    current_speaker=initiator if schedule_turns else None,
                    topic=_text(topic, 320),
                    goal=_text(goal, 480),
                    max_turns=_bounded_int("LLMAGENT_CONVERSATION_MAX_TURNS", 8, 1, 50),
                    closing_turns_remaining=_bounded_int(
                        "LLMAGENT_CONVERSATION_CLOSING_TURNS", 1, 0, 3
                    ),
                    started_game_second=game_second,
                    last_turn_game_second=game_second,
                    deadline_game_second=(
                        None
                        if lifecycle_policy == "host_managed"
                        else game_second
                        + _bounded_int(
                            "LLMAGENT_CONVERSATION_MAX_GAME_SECONDS",
                            900,
                            1,
                            86400,
                        )
                    ),
                    idle_expires_at=(
                        None
                        if lifecycle_policy == "host_managed"
                        else _idle_deadline()
                    ),
                    source=_text(source, 32) or "api",
                    metadata=session_metadata,
                )
                ConversationParticipant.objects.bulk_create(
                    [
                        ConversationParticipant(
                            session=session,
                            object=initiator,
                            role=ConversationParticipant.Role.INITIATOR,
                            state=ConversationParticipant.State.ACCEPTED,
                            joined_at=now,
                        ),
                        ConversationParticipant(
                            session=session,
                            object=invitee,
                            role=ConversationParticipant.Role.INVITEE,
                            state=ConversationParticipant.State.ACCEPTED,
                            joined_at=now,
                        ),
                    ]
                )
                self._event(
                    session,
                    "conversation_started",
                    body=f"{initiator.key} and {invitee.key} begin a conversation.",
                    actor=initiator,
                    target=invitee,
                    broadcast=False,
                )
                if schedule_turns:
                    self._schedule_current_locked(session, reason="accepted")
                return session
        except IntegrityError as err:
            raise ConversationToolError("a participant is already reserved by another conversation") from err

    def respond(self, *, session_id, responder, decision, visible_text="") -> ConversationSession:
        self._require_enabled()
        normalized = str(decision or "").strip().lower()
        if normalized not in {"accept", "decline", "defer"}:
            raise ConversationToolError("decision must be accept, decline, or defer")
        with transaction.atomic():
            session = self._locked_session(session_id)
            self._require_participant(session, responder, role=ConversationParticipant.Role.INVITEE)
            if session.status != ConversationSession.Status.PROPOSED:
                raise ConversationToolError("conversation invitation is no longer pending")
            if normalized == "accept":
                self._accept_locked(session, responder, _text(visible_text, _visible_char_limit()))
            elif normalized == "defer":
                self._finish_locked(
                    session,
                    ConversationSession.Status.EXPIRED,
                    "deferred",
                    actor=responder,
                    visible_text=_text(visible_text, _visible_char_limit()),
                )
            else:
                self._decline_locked(
                    session,
                    responder,
                    "uninterested",
                    _text(visible_text, _visible_char_limit()),
                )
            return session

    def accept(self, *, session_id, responder, visible_text="") -> ConversationSession:
        return self.respond(
            session_id=session_id,
            responder=responder,
            decision="accept",
            visible_text=visible_text,
        )

    def decline(
        self,
        *,
        session_id,
        responder,
        reason_code="uninterested",
        visible_text="",
    ) -> ConversationSession:
        self._require_enabled()
        with transaction.atomic():
            session = self._locked_session(session_id)
            self._require_participant(session, responder, role=ConversationParticipant.Role.INVITEE)
            if session.status != ConversationSession.Status.PROPOSED:
                raise ConversationToolError("conversation invitation is no longer pending")
            self._decline_locked(
                session,
                responder,
                _text(reason_code, 64) or "uninterested",
                _text(visible_text, _visible_char_limit()),
            )
            return session

    def append_player_turn(self, *, session_id, speaker, text, receiver=None) -> ConversationTurn:
        self._require_enabled()
        with transaction.atomic():
            session = self._locked_session(session_id)
            if session.status not in {
                ConversationSession.Status.ACTIVE,
                ConversationSession.Status.CLOSING,
            }:
                raise ConversationToolError("conversation is not active")
            self._require_participant(session, speaker)
            if session.current_speaker_id != getattr(speaker, "id", None):
                raise ConversationToolError("it is not this participant's turn")
            other = self.other_participant(session, speaker)
            if receiver is not None and getattr(receiver, "id", None) != getattr(other, "id", None):
                raise ConversationToolError("receiver is not the other conversation participant")
            return self._apply_turn_locked(
                session,
                speaker=speaker,
                receiver=other,
                action=ConversationTurn.Action.SPEAK,
                text=_text(text, _turn_char_limit()),
                source=ConversationTurn.Source.PLAYER,
                end_reason="",
            )

    def schedule_next(self, *, session_id, reason="turn"):
        self._require_enabled()
        with transaction.atomic():
            session = self._locked_session(session_id)
            return self._schedule_current_locked(session, reason=reason)

    def close(self, *, session_id, actor=None, reason_code, visible_text="") -> ConversationSession:
        self._require_enabled()
        with transaction.atomic():
            session = self._locked_session(session_id)
            if actor is not None:
                self._require_participant(session, actor)
            self._finish_locked(
                session,
                ConversationSession.Status.CLOSED,
                _text(reason_code, 64) or "closed",
                actor=actor,
                visible_text=_text(visible_text, _visible_char_limit()),
            )
            return session

    def interrupt_for(self, *, obj, reason_code) -> int:
        participant_ids = list(
            ConversationParticipant.objects.filter(object=obj, active=True).values_list("session_id", flat=True)
        )
        count = 0
        for session_id in participant_ids:
            with transaction.atomic():
                session = self._locked_session(session_id)
                if session.status in TERMINAL_STATUSES:
                    continue
                self._finish_locked(
                    session,
                    ConversationSession.Status.INTERRUPTED,
                    _text(reason_code, 64) or "interrupted",
                    actor=obj,
                )
                count += 1
        return count

    def active_for(self, obj):
        participant = (
            ConversationParticipant.objects.select_related("session")
            .filter(object=obj, active=True)
            .order_by("-session__created_at")
            .first()
        )
        return participant.session if participant else None

    def pending_invites_for(self, obj):
        return list(
            ConversationParticipant.objects.select_related("session", "session__initiator")
            .filter(
                object=obj,
                active=True,
                role=ConversationParticipant.Role.INVITEE,
                state=ConversationParticipant.State.INVITED,
                session__status=ConversationSession.Status.PROPOSED,
            )
            .order_by("session__created_at")
        )

    def get(self, session_id) -> ConversationSession:
        try:
            return (
                ConversationSession.objects.prefetch_related("participants__object", "turns__speaker")
                .get(id=int(session_id))
            )
        except (TypeError, ValueError, ConversationSession.DoesNotExist):
            raise ConversationToolError(f"no conversation #{session_id}") from None

    def expire_due(self):
        now = timezone.now()
        game_second = _now_second()
        counts = {"expired": 0, "closed": 0, "interrupted": 0}
        session_ids = list(
            ConversationSession.objects.filter(
                status__in=[
                    ConversationSession.Status.PROPOSED,
                    ConversationSession.Status.ACTIVE,
                    ConversationSession.Status.CLOSING,
                ]
            ).values_list("id", flat=True)
        )
        for session_id in session_ids:
            with transaction.atomic():
                session = self._locked_session(session_id)
                if session.status == ConversationSession.Status.PROPOSED and session.invite_expires_at:
                    if session.invite_expires_at <= now:
                        self._finish_locked(session, ConversationSession.Status.EXPIRED, "invite_timeout")
                        counts["expired"] += 1
                        continue
                if session.status in {ConversationSession.Status.ACTIVE, ConversationSession.Status.CLOSING}:
                    if (
                        (session.metadata or {}).get("lifecycle_policy")
                        == "host_managed"
                    ):
                        continue
                    if session.idle_expires_at and session.idle_expires_at <= now:
                        self._finish_locked(session, ConversationSession.Status.CLOSED, "idle_timeout")
                        counts["closed"] += 1
                        continue
                    if session.deadline_game_second is not None and game_second >= session.deadline_game_second:
                        self._finish_locked(session, ConversationSession.Status.CLOSED, "game_deadline")
                        counts["closed"] += 1
                        continue
                    decision = get_policy().should_continue(session, {"game_second": game_second})
                    if not decision.allowed:
                        self._finish_locked(
                            session,
                            ConversationSession.Status.INTERRUPTED,
                            decision.reason_code or "policy_interrupt",
                        )
                        counts["interrupted"] += 1
        return counts

    def apply_invitation_result(self, request_id, decision):
        with transaction.atomic():
            request, session = self._locked_request_and_session(request_id)
            if not self._validate_running_request(request, session):
                return session
            invitee = self.other_participant(session, request.speaker)
            if decision.target_id != invitee.id:
                raise ConversationToolError("invitation target no longer matches the reserved invitee")
            self._succeed_request_locked(request)
            if decision.action == "none":
                self._finish_locked(session, ConversationSession.Status.DECLINED, "initiator_withdrew")
            else:
                if decision.topic:
                    session.topic = _text(decision.topic, 320)
                self._record_invitation_locked(session, visible_text=decision.visible_text)
            return session

    def apply_response_result(self, request_id, decision):
        with transaction.atomic():
            request, session = self._locked_request_and_session(request_id)
            if not self._validate_running_request(request, session):
                return session
            self._succeed_request_locked(request)
            if decision.decision == "accept":
                self._accept_locked(session, request.speaker, decision.visible_text)
            elif decision.decision == "defer":
                self._finish_locked(
                    session,
                    ConversationSession.Status.EXPIRED,
                    decision.reason_code or "deferred",
                    actor=request.speaker,
                    visible_text=decision.visible_text,
                )
            else:
                self._decline_locked(
                    session,
                    request.speaker,
                    decision.reason_code or "uninterested",
                    decision.visible_text,
                )
            return session

    def apply_turn_result(self, request_id, decision):
        with transaction.atomic():
            request, session = self._locked_request_and_session(request_id)
            if not self._validate_running_request(request, session):
                return None
            receiver = self.other_participant(session, request.speaker)
            if decision.target_id != receiver.id:
                raise ConversationToolError("turn target no longer matches the other participant")
            self._succeed_request_locked(request)
            return self._apply_turn_locked(
                session,
                speaker=request.speaker,
                receiver=receiver,
                action=decision.action,
                text=decision.text,
                source=ConversationTurn.Source.LLM,
                end_reason=decision.end_reason,
            )

    def mark_request_failure(self, request_id, error):
        with transaction.atomic():
            request, session = self._locked_request_and_session(request_id)
            if request.status not in {
                ConversationTurnRequest.Status.RUNNING,
                ConversationTurnRequest.Status.PENDING,
            }:
                return request
            maximum = _bounded_int("LLMAGENT_CONVERSATION_MAX_FAILURES", 2, 1, 10)
            request.error = _text(error, 2000)
            if session.status in TERMINAL_STATUSES or request.expected_revision != session.revision:
                request.status = ConversationTurnRequest.Status.EXPIRED
                request.finished_at = timezone.now()
            elif request.attempts < maximum:
                request.status = ConversationTurnRequest.Status.PENDING
                request.due_at = timezone.now() + timedelta(seconds=min(30, 2 ** request.attempts))
                request.started_at = None
            else:
                request.status = ConversationTurnRequest.Status.FAILED
                request.finished_at = timezone.now()
                self._finish_locked(session, ConversationSession.Status.FAILED, "model_failure")
            request.save(
                update_fields=[
                    "status",
                    "error",
                    "due_at",
                    "started_at",
                    "finished_at",
                    "updated_at",
                ]
            )
            return request

    def recover_running(self) -> int:
        return ConversationTurnRequest.objects.filter(
            status=ConversationTurnRequest.Status.RUNNING
        ).update(
            status=ConversationTurnRequest.Status.PENDING,
            due_at=timezone.now(),
            started_at=None,
            error="recovered after server restart",
        )

    def other_participant(self, session, obj):
        participant = (
            session.participants.select_related("object")
            .exclude(object_id=getattr(obj, "id", None))
            .order_by("id")
            .first()
        )
        if not participant:
            raise ConversationToolError("conversation does not have exactly two participants")
        return participant.object

    def _record_invitation_locked(self, session, *, visible_text):
        invitee = self.other_participant(session, session.initiator)
        self._event(
            session,
            "conversation_invited",
            body=f'{session.initiator.key} invites {invitee.key}: "{visible_text}"',
            actor=session.initiator,
            target=invitee,
            visible_text=visible_text,
        )
        session.revision += 1
        session.save(update_fields=["topic", "revision", "updated_at"])
        self._route_response_locked(session, invitee)

    def _route_response_locked(self, session, invitee):
        decision = get_policy().deterministic_response(
            session,
            invitee,
            {"initiator": session.initiator, "location": session.location},
        )
        if decision.decision == "accept":
            self._accept_locked(session, invitee, "")
        elif decision.decision in {"decline", "defer"} or not decision.allowed:
            if decision.decision == "defer":
                self._finish_locked(
                    session,
                    ConversationSession.Status.EXPIRED,
                    decision.reason_code or "deferred",
                    actor=invitee,
                )
            else:
                self._decline_locked(
                    session,
                    invitee,
                    decision.reason_code or "unavailable",
                    "",
                )
        elif _has_profile(invitee):
            self._queue_request_locked(
                session,
                invitee,
                ConversationTurnRequest.Kind.INVITATION_RESPONSE,
                turn_index=0,
            )

    def _accept_locked(self, session, responder, visible_text):
        now = timezone.now()
        participant = self._require_participant(
            session,
            responder,
            role=ConversationParticipant.Role.INVITEE,
        )
        participant.state = ConversationParticipant.State.ACCEPTED
        participant.joined_at = now
        participant.save(update_fields=["state", "joined_at"])
        session.status = ConversationSession.Status.ACTIVE
        session.current_speaker = (
            responder if not _has_profile(session.initiator) and _has_profile(responder) else session.initiator
        )
        session.revision += 1
        session.idle_expires_at = _idle_deadline()
        session.save(
            update_fields=[
                "status",
                "current_speaker",
                "revision",
                "idle_expires_at",
                "updated_at",
            ]
        )
        self._event(
            session,
            "conversation_accepted",
            body=visible_text or f"{responder.key} accepts the conversation invitation.",
            actor=responder,
            target=session.initiator,
            visible_text=visible_text,
        )
        self._event(
            session,
            "conversation_started",
            body=f"{session.initiator.key} and {responder.key} begin a conversation.",
            actor=session.initiator,
            target=responder,
            broadcast=False,
        )
        self._schedule_current_locked(session, reason="accepted")

    def _decline_locked(self, session, responder, reason_code, visible_text):
        participant = self._require_participant(
            session,
            responder,
            role=ConversationParticipant.Role.INVITEE,
        )
        participant.state = ConversationParticipant.State.DECLINED
        participant.save(update_fields=["state"])
        self._finish_locked(
            session,
            ConversationSession.Status.DECLINED,
            reason_code,
            actor=responder,
            visible_text=visible_text,
        )

    def _apply_turn_locked(self, session, *, speaker, receiver, action, text, source, end_reason):
        was_closing = session.status == ConversationSession.Status.CLOSING
        if not text and action == ConversationTurn.Action.YIELD:
            body = f"{speaker.key} yields the conversation to {receiver.key}."
        elif text:
            body = f'{speaker.key} says to {receiver.key}, "{text}"'
        else:
            body = f"{speaker.key} signals that the conversation should end."
        event = self._event(
            session,
            "conversation_turn",
            body=body,
            actor=speaker,
            target=receiver,
            visible_text=text,
            turn_index=session.turn_count + 1,
            action=action,
        )
        turn = ConversationTurn.objects.create(
            session=session,
            turn_index=session.turn_count + 1,
            speaker=speaker,
            receiver=receiver,
            action=action,
            text=_text(text, _turn_char_limit()),
            source=source,
            activity_event=event,
            end_reason=_text(end_reason, 64),
        )
        now = timezone.now()
        ConversationParticipant.objects.filter(session=session, object=speaker).update(last_turn_at=now)
        session.turn_count += 1
        session.last_turn_game_second = _now_second()
        session.revision += 1
        session.idle_expires_at = _idle_deadline()

        if was_closing:
            session.save(
                update_fields=[
                    "turn_count",
                    "last_turn_game_second",
                    "revision",
                    "idle_expires_at",
                    "updated_at",
                ]
            )
            self._finish_locked(session, ConversationSession.Status.CLOSED, end_reason or "closing_complete")
            return turn
        if session.turn_count >= session.max_turns:
            session.save(
                update_fields=[
                    "turn_count",
                    "last_turn_game_second",
                    "revision",
                    "idle_expires_at",
                    "updated_at",
                ]
            )
            self._finish_locked(session, ConversationSession.Status.CLOSED, "max_turns")
            return turn
        if action == ConversationTurn.Action.END:
            if session.closing_turns_remaining > 0:
                session.status = ConversationSession.Status.CLOSING
                session.current_speaker = receiver
                session.closing_turns_remaining -= 1
                session.save(
                    update_fields=[
                        "status",
                        "current_speaker",
                        "closing_turns_remaining",
                        "turn_count",
                        "last_turn_game_second",
                        "revision",
                        "idle_expires_at",
                        "updated_at",
                    ]
                )
                self._event(
                    session,
                    "conversation_closing",
                    body=f"Conversation #{session.id} is closing.",
                    actor=speaker,
                    target=receiver,
                    broadcast=False,
                )
                self._schedule_current_locked(session, reason="closing")
            else:
                session.save(
                    update_fields=[
                        "turn_count",
                        "last_turn_game_second",
                        "revision",
                        "idle_expires_at",
                        "updated_at",
                    ]
                )
                self._finish_locked(session, ConversationSession.Status.CLOSED, end_reason or "natural_end")
            return turn

        session.current_speaker = receiver
        session.save(
            update_fields=[
                "current_speaker",
                "turn_count",
                "last_turn_game_second",
                "revision",
                "idle_expires_at",
                "updated_at",
            ]
        )
        self._schedule_current_locked(session, reason="turn")
        return turn

    def _schedule_current_locked(self, session, *, reason):
        if session.status not in {
            ConversationSession.Status.ACTIVE,
            ConversationSession.Status.CLOSING,
        }:
            return None
        speaker = session.current_speaker
        if not speaker or not _has_profile(speaker):
            return None
        kind = (
            ConversationTurnRequest.Kind.CLOSING
            if session.status == ConversationSession.Status.CLOSING
            else ConversationTurnRequest.Kind.NORMAL
        )
        return self._queue_request_locked(
            session,
            speaker,
            kind,
            turn_index=session.turn_count + 1,
            metadata={"reason": _text(reason, 64)},
        )

    def _queue_request_locked(self, session, speaker, kind, *, turn_index, metadata=None):
        key = f"conversation:{session.id}:{session.revision}:{kind}:{speaker.id}:{turn_index}"
        request, _created = ConversationTurnRequest.objects.get_or_create(
            idempotency_key=key,
            defaults={
                "session": session,
                "speaker": speaker,
                "expected_revision": session.revision,
                "turn_index": int(turn_index),
                "kind": kind,
                "status": ConversationTurnRequest.Status.PENDING,
                "due_at": timezone.now(),
                "expires_at": _idle_deadline(),
                "metadata": dict(metadata or {}),
            },
        )
        return request

    def _finish_locked(self, session, status, reason_code, *, actor=None, visible_text="", **_kwargs):
        if session.status in TERMINAL_STATUSES:
            return session
        now = timezone.now()
        session.status = status
        session.end_reason = _text(reason_code, 64)
        session.current_speaker = None
        session.closed_at = now
        session.revision += 1
        session.save(
            update_fields=[
                "status",
                "end_reason",
                "current_speaker",
                "closed_at",
                "revision",
                "updated_at",
            ]
        )
        ConversationParticipant.objects.filter(session=session, active=True).update(active=False, left_at=now)
        ConversationTurnRequest.objects.filter(
            session=session,
            status__in=[
                ConversationTurnRequest.Status.PENDING,
                ConversationTurnRequest.Status.RUNNING,
            ],
        ).update(
            status=ConversationTurnRequest.Status.EXPIRED,
            finished_at=now,
            error=f"session ended: {session.end_reason}",
        )
        event_type = {
            ConversationSession.Status.DECLINED: "conversation_declined",
            ConversationSession.Status.INTERRUPTED: "conversation_interrupted",
        }.get(status, "conversation_ended")
        self._event(
            session,
            event_type,
            body=visible_text
            or f"Conversation #{session.id} ended ({session.end_reason or status}).",
            actor=actor,
            target=self.other_participant(session, actor) if actor else None,
            visible_text=visible_text,
            reason_code=session.end_reason,
            broadcast=bool(visible_text),
        )
        return session

    def _event(
        self,
        session,
        event_type,
        *,
        body,
        actor=None,
        target=None,
        visible_text="",
        reason_code="",
        turn_index=0,
        action="",
        broadcast=True,
    ):
        return activity_tools.create_event(
            event_type=event_type,
            body=_text(body, 4000),
            receiver=target if not broadcast else None,
            actor=actor,
            target=target,
            location=session.location,
            metadata={
                "schema": "llmagent.conversation.event.v1",
                "conversation_session_id": session.id,
                "session_id": session.id,
                "revision": session.revision,
                "turn_index": int(turn_index or 0),
                "actor_id": getattr(actor, "id", None),
                "target_id": getattr(target, "id", None),
                "source": session.source,
                "reason_code": _text(reason_code, 64),
                "action": _text(action, 16),
                "speaker": getattr(actor, "key", ""),
                "visible_text": _text(visible_text, _turn_char_limit()),
                "llm_generated": bool(actor and _has_profile(actor)),
            },
            broadcast=broadcast,
        )

    @staticmethod
    def _require_participant(session, obj, *, role=None):
        queryset = ConversationParticipant.objects.filter(session=session, object=obj, active=True)
        if role:
            queryset = queryset.filter(role=role)
        participant = queryset.first()
        if not participant:
            raise ConversationToolError("object is not an active participant in this conversation")
        return participant

    @staticmethod
    def _locked_session(session_id):
        try:
            return (
                ConversationSession.objects.select_for_update()
                .select_related("initiator", "location", "current_speaker")
                .get(id=int(session_id))
            )
        except (TypeError, ValueError, ConversationSession.DoesNotExist):
            raise ConversationToolError(f"no conversation #{session_id}") from None

    def _locked_request_and_session(self, request_id):
        try:
            request = (
                ConversationTurnRequest.objects.select_for_update()
                .select_related("speaker")
                .get(id=int(request_id))
            )
        except (TypeError, ValueError, ConversationTurnRequest.DoesNotExist):
            raise ConversationToolError(f"no conversation request #{request_id}") from None
        session = self._locked_session(request.session_id)
        return request, session

    @staticmethod
    def _validate_running_request(request, session):
        if request.status != ConversationTurnRequest.Status.RUNNING:
            raise ConversationToolError("conversation request is not running")
        if session.status in TERMINAL_STATUSES:
            raise ConversationToolError("conversation has already ended")
        if request.expected_revision != session.revision:
            request.status = ConversationTurnRequest.Status.EXPIRED
            request.finished_at = timezone.now()
            request.error = "stale session revision"
            request.save(update_fields=["status", "finished_at", "error", "updated_at"])
            return False
        return True

    @staticmethod
    def _succeed_request_locked(request):
        request.status = ConversationTurnRequest.Status.SUCCEEDED
        request.finished_at = timezone.now()
        request.error = ""
        request.save(update_fields=["status", "finished_at", "error", "updated_at"])

    @staticmethod
    def _require_enabled():
        if not bool(getattr(settings, "LLMAGENT_CONVERSATION_ENABLED", False)):
            raise ConversationToolError("LLM conversation support is disabled")


def _has_profile(obj) -> bool:
    return bool(obj) and LLMAgentProfile.objects.filter(npc=obj, active=True).exists()


def _now_second() -> int:
    try:
        return int(activity_tools.now_second())
    except Exception:
        return 0


def _idle_deadline():
    return timezone.now() + timedelta(
        seconds=_bounded_int("LLMAGENT_CONVERSATION_IDLE_EXPIRES_REAL_SECONDS", 90, 1, 3600)
    )


def _visible_char_limit() -> int:
    return _bounded_int("LLMAGENT_CONVERSATION_VISIBLE_CHAR_LIMIT", 480, 40, 4000)


def _turn_char_limit() -> int:
    return _bounded_int("LLMAGENT_CONVERSATION_TURN_CHAR_LIMIT", 1200, 40, 8000)


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _text(value, maximum: int) -> str:
    return " ".join(str(value or "").split())[: int(maximum)]


tools = ConversationTools()
