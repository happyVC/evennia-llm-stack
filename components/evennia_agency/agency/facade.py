from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from activity.tools import tools as activity_tools

from .actions import AgencyActionError, execute_action
from .checkers import get_checker_registry
from .goals import get_goal_registry
from .models import AgencyDecisionLog, AgencyProfile, Motive
from .types import GoalTruth


class AgencyError(ValueError):
    pass


TERMINAL_DECISION_STATUSES = {
    AgencyDecisionLog.Status.SUCCEEDED,
    AgencyDecisionLog.Status.FAILED,
    AgencyDecisionLog.Status.INTERRUPTED,
    AgencyDecisionLog.Status.TIMED_OUT,
    AgencyDecisionLog.Status.STALE,
}


class AgencyFacade:
    """Stable host-facing lifecycle API; games should not mutate rows directly."""

    def activate(
        self,
        *,
        npc,
        motive_key,
        motive_text,
        goal_candidate_key,
        priority=50,
        source="builder",
        metadata=None,
    ):
        candidate = get_goal_registry().get(goal_candidate_key)
        with transaction.atomic():
            motive, _ = Motive.objects.select_for_update().update_or_create(
                npc=npc,
                key=_text(motive_key, 96),
                defaults={
                    "text": _text(motive_text, 4000),
                    "priority": max(0, min(100, int(priority))),
                    "status": Motive.Status.ACTIVE,
                    "source": _text(source, 32) or "builder",
                    "metadata": dict(metadata or {}),
                },
            )
            profile, _ = AgencyProfile.objects.select_for_update().get_or_create(npc=npc)
            profile.active = True
            profile.current_motive = motive
            self._assign_candidate(profile, candidate)
            profile.last_outcome = {}
            profile.consecutive_failures = 0
            profile.next_review_game_second = _now_second()
            profile.save()
            self._prefetch_memory_after_commit(profile.id)
        return profile

    def assign_goal(self, *, npc, goal_candidate_key):
        candidate = get_goal_registry().get(goal_candidate_key)
        with transaction.atomic():
            profile = AgencyProfile.objects.select_for_update().get(npc=npc)
            self._assign_candidate(profile, candidate)
            profile.next_review_game_second = _now_second()
            profile.save()
            self._prefetch_memory_after_commit(profile.id)
        return profile

    def check_goal(self, profile, *, persist=True):
        if not profile.checker_key:
            truth = GoalTruth.UNKNOWN
            evidence = "Current goal has no deterministic checker."
            facts = {}
        else:
            result = get_checker_registry().check(
                key=profile.checker_key,
                npc=profile.npc,
                args=profile.checker_args,
            )
            truth = result.truth
            evidence = _text(result.evidence, 1000)
            facts = dict(result.facts or {})
        if persist:
            profile.last_check_truth = str(truth)
            profile.last_check_evidence = evidence
            profile.save(
                update_fields=[
                    "last_check_truth",
                    "last_check_evidence",
                    "updated_at",
                ]
            )
        return truth, evidence, facts

    def request_review(
        self,
        *,
        npc,
        reason="scheduler",
        priority=60,
        due_at=None,
    ):
        self._require_enabled()
        due_at = due_at or timezone.now()
        with transaction.atomic():
            profile = (
                AgencyProfile.objects.select_for_update()
                .select_related("current_motive", "npc")
                .get(npc=npc)
            )
            if (
                not profile.active
                or profile.goal_status != AgencyProfile.GoalStatus.ACTIVE
                or profile.current_motive_id is None
            ):
                raise AgencyError("NPC has no active Agency goal.")
            existing = (
                profile.decisions.select_for_update()
                .filter(
                    status__in=[
                        AgencyDecisionLog.Status.PENDING,
                        AgencyDecisionLog.Status.RUNNING,
                    ]
                )
                .first()
            )
            if existing is not None:
                if existing.status == AgencyDecisionLog.Status.PENDING:
                    existing.priority = max(existing.priority, int(priority))
                    existing.due_at = min(existing.due_at, due_at)
                    existing.reason = _text(reason, 160)
                    existing.save(
                        update_fields=["priority", "due_at", "reason", "updated_at"]
                    )
                return existing
            return AgencyDecisionLog.objects.create(
                profile=profile,
                motive=profile.current_motive,
                expected_revision=profile.goal_revision,
                status=AgencyDecisionLog.Status.PENDING,
                priority=max(1, min(100, int(priority))),
                reason=_text(reason, 160),
                idempotency_key=f"agency:{profile.id}:{profile.goal_revision}:{uuid4().hex}",
                due_at=due_at,
            )

    def interrupt(self, *, npc, reason_code, detail=""):
        now = timezone.now()
        game_second = _now_second()
        with transaction.atomic():
            profile = AgencyProfile.objects.select_for_update().get(npc=npc)
            rows = list(
                profile.decisions.select_for_update().filter(
                    status__in=[
                        AgencyDecisionLog.Status.PENDING,
                        AgencyDecisionLog.Status.RUNNING,
                    ]
                )
            )
            for decision in rows:
                decision.status = AgencyDecisionLog.Status.INTERRUPTED
                decision.outcome_status = AgencyDecisionLog.OutcomeStatus.INTERRUPTED
                decision.outcome = {
                    "reason_code": _text(reason_code, 64),
                    "detail": _text(detail, 1000),
                    "game_second": game_second,
                }
                decision.error = _text(detail or reason_code, 1000)
                decision.finished_at = now
                decision.save()
            profile.goal_revision += 1
            profile.last_outcome = {
                "status": "interrupted",
                "reason_code": _text(reason_code, 64),
                "detail": _text(detail, 1000),
                "game_second": game_second,
            }
            profile.next_review_game_second = game_second + _bounded_setting(
                "AGENCY_INTERRUPT_BACKOFF_GAME_SECONDS", 30, 1, 86400
            )
            profile.save()
        activity_tools.create_event(
            event_type="agency_interrupted",
            receiver=npc,
            actor=npc,
            location=getattr(npc, "location", None),
            body=f"{npc.key}'s current attempt was interrupted: {reason_code}.",
            metadata={
                "reason_code": _text(reason_code, 64),
                "agency_decision_ids": [row.id for row in rows],
                "goal_revision": profile.goal_revision,
            },
            broadcast=False,
        )
        return rows

    def recover_running(self):
        count = 0
        with transaction.atomic():
            for decision in AgencyDecisionLog.objects.select_for_update().filter(
                status=AgencyDecisionLog.Status.RUNNING
            ):
                decision.status = AgencyDecisionLog.Status.PENDING
                decision.due_at = timezone.now()
                decision.started_at = None
                decision.error = "recovered after process restart"
                decision.save()
                count += 1
        return count

    def record_outcome(
        self,
        *,
        decision_id,
        status,
        reason_code="",
        detail="",
        activity_event_id=None,
    ):
        status = str(status or "").strip().lower()
        if status not in {"succeeded", "failed", "interrupted"}:
            raise AgencyError("Outcome status must be succeeded, failed, or interrupted.")
        now = timezone.now()
        game_second = _now_second()
        with transaction.atomic():
            decision = (
                AgencyDecisionLog.objects.select_for_update()
                .select_related("profile", "profile__npc")
                .get(id=int(decision_id))
            )
            profile = AgencyProfile.objects.select_for_update().get(id=decision.profile_id)
            if decision.expected_revision != profile.goal_revision:
                decision.status = AgencyDecisionLog.Status.STALE
                decision.outcome_status = AgencyDecisionLog.OutcomeStatus.STALE
                decision.error = "outcome revision is stale"
                decision.finished_at = now
                decision.save()
                return decision
            outcome_status = getattr(AgencyDecisionLog.OutcomeStatus, status.upper())
            decision.outcome_status = outcome_status
            decision.outcome = {
                "status": status,
                "reason_code": _text(reason_code, 64),
                "detail": _text(detail, 1000),
                "game_second": game_second,
            }
            if activity_event_id and int(activity_event_id) not in decision.activity_event_ids:
                decision.activity_event_ids = [
                    *decision.activity_event_ids,
                    int(activity_event_id),
                ]
            decision.status = (
                AgencyDecisionLog.Status.INTERRUPTED
                if status == "interrupted"
                else AgencyDecisionLog.Status.SUCCEEDED
            )
            decision.finished_at = now
            decision.save()
            self._write_profile_outcome(profile, decision.outcome)
            profile.save()
            self._prefetch_memory_after_commit(profile.id)
            return decision

    def record_external_outcome(
        self,
        *,
        npc,
        idempotency_key,
        status,
        reason_code,
        detail="",
        source="external",
        action_id="",
        target=None,
        speech="",
        metadata=None,
    ):
        """Attach a host-authoritative non-Agency action result to the current Goal."""

        status = str(status or "").strip().lower()
        if status not in {"succeeded", "failed", "interrupted"}:
            raise AgencyError("External outcome status must be succeeded, failed, or interrupted.")
        key = _text(idempotency_key, 160)
        if not key:
            raise AgencyError("External outcomes require an idempotency_key.")
        now = timezone.now()
        game_second = _now_second()
        with transaction.atomic():
            profile = (
                AgencyProfile.objects.select_for_update()
                .select_related("current_motive")
                .filter(npc=npc, active=True)
                .first()
            )
            if profile is None:
                return None
            existing = AgencyDecisionLog.objects.filter(idempotency_key=key).first()
            if existing is not None:
                return existing
            outcome = {
                "status": status,
                "reason_code": _text(reason_code, 64),
                "detail": _text(detail, 1000),
                "source": _text(source, 64),
                "action_id": _text(action_id, 96),
                "target_id": getattr(target, "id", None),
                "game_second": game_second,
                "metadata": dict(metadata or {}),
            }
            row = AgencyDecisionLog.objects.create(
                profile=profile,
                motive=profile.current_motive,
                expected_revision=profile.goal_revision,
                status=(
                    AgencyDecisionLog.Status.INTERRUPTED
                    if status == "interrupted"
                    else AgencyDecisionLog.Status.SUCCEEDED
                ),
                priority=60,
                reason=_text(f"{source}_outcome", 160),
                idempotency_key=key,
                action_id=_text(action_id, 96),
                target=target,
                speech=_text(speech, 1200),
                outcome_status=getattr(
                    AgencyDecisionLog.OutcomeStatus,
                    status.upper(),
                ),
                outcome=outcome,
                parsed={"external": True, "source": _text(source, 64)},
                finished_at=now,
            )
            self._write_profile_outcome(profile, outcome)
            if status == "interrupted":
                profile.next_review_game_second = game_second + _bounded_setting(
                    "AGENCY_INTERRUPT_BACKOFF_GAME_SECONDS",
                    30,
                    1,
                    86400,
                )
            profile.save()
            self._prefetch_memory_after_commit(profile.id)
            return row

    def apply_decision(self, *, decision_id, decision, target):
        now = timezone.now()
        game_second = _now_second()
        with transaction.atomic():
            row = (
                AgencyDecisionLog.objects.select_for_update()
                .select_related("profile", "profile__npc")
                .get(id=int(decision_id))
            )
            profile = AgencyProfile.objects.select_for_update().get(id=row.profile_id)
            if row.status != AgencyDecisionLog.Status.RUNNING:
                return self._mark_stale_locked(row, "decision was interrupted or already settled")
            if row.expected_revision != profile.goal_revision:
                return self._mark_stale_locked(row, "goal revision changed before callback")
            if profile.current_motive_id != decision.motive_id:
                return self._mark_stale_locked(row, "current motive changed before callback")

            row.parsed = {
                **dict(row.parsed or {}),
                "decision": decision.as_dict(),
            }
            row.action_id = decision.action_id
            row.target = target
            row.speech = decision.speech
            row.goal_op = decision.goal_op
            row.new_goal_candidate_key = decision.new_goal_candidate_key

            if decision.goal_op == "complete":
                truth, evidence, _facts = self.check_goal(profile, persist=False)
                if truth != GoalTruth.TRUE:
                    return self._fail_locked(
                        row,
                        profile,
                        f"Goal completion rejected; checker returned {truth}: {evidence}",
                    )
                profile.goal_status = AgencyProfile.GoalStatus.COMPLETED
                profile.last_check_truth = str(truth)
                profile.last_check_evidence = evidence
                profile.goal_revision += 1
                outcome = {
                    "status": "succeeded",
                    "reason_code": "goal_completed",
                    "detail": evidence,
                    "game_second": game_second,
                }
                row.outcome_status = AgencyDecisionLog.OutcomeStatus.SUCCEEDED
            elif decision.goal_op == "abandon":
                profile.goal_status = AgencyProfile.GoalStatus.ABANDONED
                profile.goal_revision += 1
                outcome = {
                    "status": "succeeded",
                    "reason_code": "goal_abandoned",
                    "detail": "The model abandoned the current goal.",
                    "game_second": game_second,
                }
                row.outcome_status = AgencyDecisionLog.OutcomeStatus.SUCCEEDED
            else:
                if decision.goal_op == "replace":
                    candidate = get_goal_registry().get(decision.new_goal_candidate_key)
                    self._assign_candidate(profile, candidate)
                    # Any asynchronous action outcome belongs to the newly assigned
                    # goal revision, not the revision that requested this decision.
                    row.expected_revision = profile.goal_revision
                if target is not None and getattr(target, "location", None) != getattr(
                    profile.npc, "location", None
                ):
                    return self._fail_locked(
                        row,
                        profile,
                        "Selected target is no longer available to the NPC.",
                    )
                try:
                    result = execute_action(
                        npc=profile.npc,
                        action_id=decision.action_id,
                        target=target,
                        params=decision.params,
                        decision_id=row.id,
                    )
                except AgencyActionError as err:
                    return self._fail_locked(row, profile, str(err))
                outcome = {
                    "status": "succeeded" if result.ok else "failed",
                    "reason_code": "action_executed" if result.ok else "action_failed",
                    "action_id": decision.action_id,
                    "target_id": getattr(target, "id", None),
                    "detail": result.message,
                    "command": result.command,
                    "activity_id": result.activity_id,
                    "game_second": game_second,
                }
                if result.activity_id and result.ok:
                    row.outcome_status = AgencyDecisionLog.OutcomeStatus.STARTED
                else:
                    row.outcome_status = (
                        AgencyDecisionLog.OutcomeStatus.SUCCEEDED
                        if result.ok
                        else AgencyDecisionLog.OutcomeStatus.FAILED
                    )

            row.outcome = outcome
            row.status = AgencyDecisionLog.Status.SUCCEEDED
            row.finished_at = now
            row.save()
            self._write_profile_outcome(profile, outcome)
            minimum_review = _bounded_setting(
                "AGENCY_MIN_REVIEW_GAME_SECONDS", 1, 1, 86400
            )
            profile.next_review_game_second = game_second + max(
                minimum_review, int(decision.review_after_seconds)
            )
            profile.save()
            self._prefetch_memory_after_commit(profile.id)
            return row

    def mark_failure(self, decision_id, error, *, timed_out=False):
        with transaction.atomic():
            row = AgencyDecisionLog.objects.select_for_update().get(id=int(decision_id))
            if row.status != AgencyDecisionLog.Status.RUNNING:
                return row
            profile = AgencyProfile.objects.select_for_update().get(id=row.profile_id)
            if row.expected_revision != profile.goal_revision:
                return self._mark_stale_locked(row, "failed callback belongs to an old revision")
            return self._fail_locked(row, profile, error, timed_out=timed_out)

    def due_profiles(self, now_second=None, limit=50):
        now_second = _now_second() if now_second is None else int(now_second)
        return list(
            AgencyProfile.objects.select_related("npc", "current_motive")
            .filter(
                active=True,
                goal_status=AgencyProfile.GoalStatus.ACTIVE,
                next_review_game_second__lte=now_second,
            )
            .exclude(
                decisions__status__in=[
                    AgencyDecisionLog.Status.PENDING,
                    AgencyDecisionLog.Status.RUNNING,
                ]
            )
            .order_by("next_review_game_second", "id")[: max(1, int(limit))]
        )

    @staticmethod
    def _assign_candidate(profile, candidate):
        profile.goal_candidate_key = candidate.key
        profile.goal_text = candidate.text
        profile.goal_status = AgencyProfile.GoalStatus.ACTIVE
        profile.checker_key = candidate.checker_key
        profile.checker_args = dict(candidate.checker_args or {})
        profile.goal_revision += 1
        profile.last_check_truth = "unknown"
        profile.last_check_evidence = ""

    @staticmethod
    def _write_profile_outcome(profile, outcome):
        profile.last_outcome = dict(outcome)
        if outcome.get("status") == "failed":
            profile.consecutive_failures += 1
            base = _bounded_setting("AGENCY_FAILURE_BACKOFF_GAME_SECONDS", 60, 1, 86400)
            maximum = _bounded_setting(
                "AGENCY_FAILURE_BACKOFF_MAX_GAME_SECONDS", 1800, base, 604800
            )
            delay = min(maximum, base * (2 ** min(profile.consecutive_failures - 1, 8)))
            profile.next_review_game_second = _now_second() + delay
        else:
            profile.consecutive_failures = 0

    def _fail_locked(self, row, profile, error, *, timed_out=False):
        error = _text(error, 2000)
        row.status = (
            AgencyDecisionLog.Status.TIMED_OUT
            if timed_out
            else AgencyDecisionLog.Status.FAILED
        )
        row.outcome_status = AgencyDecisionLog.OutcomeStatus.FAILED
        row.outcome = {
            "status": "failed",
            "reason_code": "timeout" if timed_out else "decision_failed",
            "detail": error,
            "game_second": _now_second(),
        }
        row.error = error
        row.finished_at = timezone.now()
        row.save()
        self._write_profile_outcome(profile, row.outcome)
        profile.save()
        self._prefetch_memory_after_commit(profile.id)
        return row

    @staticmethod
    def _prefetch_memory_after_commit(profile_id):
        if not bool(getattr(settings, "LLMAGENT_EDGE_MEMORY_ENABLED", False)):
            return

        def queue():
            try:
                from llmagent.edge_memory.facade import facade as memory_facade

                profile = (
                    AgencyProfile.objects.select_related("npc")
                    .filter(id=int(profile_id), active=True)
                    .first()
                )
                if profile is not None:
                    memory_facade.request_agency_recall(profile)
                    failure_threshold = _bounded_setting(
                        "AGENCY_MEMORY_RETAIN_FAILURE_THRESHOLD",
                        3,
                        1,
                        100,
                    )
                    terminal = profile.goal_status in {
                        AgencyProfile.GoalStatus.COMPLETED,
                        AgencyProfile.GoalStatus.ABANDONED,
                    }
                    if terminal or profile.consecutive_failures >= failure_threshold:
                        memory_facade.queue_unclaimed(
                            npc=profile.npc,
                            trigger="goal",
                            source_ref=(
                                f"agency-goal-{profile.id}-revision-"
                                f"{profile.goal_revision}"
                            ),
                        )
            except Exception:
                # Memory is an optional edge system. A sidecar/configuration
                # failure must never roll back an authoritative Agency result.
                return

        transaction.on_commit(queue)

    @staticmethod
    def _mark_stale_locked(row, error):
        row.status = AgencyDecisionLog.Status.STALE
        row.outcome_status = AgencyDecisionLog.OutcomeStatus.STALE
        row.outcome = {"status": "stale", "detail": _text(error, 1000)}
        row.error = _text(error, 1000)
        row.finished_at = timezone.now()
        row.save()
        return row

    @staticmethod
    def _require_enabled():
        if not bool(getattr(settings, "AGENCY_ENABLED", False)):
            raise AgencyError("Agency is disabled.")


def _now_second():
    try:
        return int(activity_tools.now_second())
    except Exception:
        return 0


def _bounded_setting(name, default, minimum, maximum):
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _text(value, maximum):
    return str(value or "").strip()[:maximum]


facade = AgencyFacade()
