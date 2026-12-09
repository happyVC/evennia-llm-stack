from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from twisted.internet import reactor
from twisted.internet.defer import TimeoutError as DeferredTimeoutError

from llmagent.client import OpenAICompatibleClient
from llmagent.dispatcher import get_dispatcher
from llmagent.models import LLMAgentProfile
from llmagent.registry import LLMPurpose, registry
from llmstore.tools import tools as llmstore_tools

from .actions import action_candidates
from .facade import facade
from .goals import get_goal_registry
from .models import AgencyDecisionLog
from .prompt import SYSTEM_PROMPT, build_prompt
from .protocol import decision_schema, parse_decision


class AgencyScheduler:
    def recover_running(self):
        return facade.recover_running()

    def pump(self):
        if not bool(getattr(settings, "AGENCY_ENABLED", False)):
            return 0
        for profile in facade.due_profiles(
            limit=_bounded("AGENCY_DUE_PROFILE_SCAN_LIMIT", 50, 1, 500)
        ):
            try:
                facade.request_review(npc=profile.npc, reason="review_due")
            except Exception:
                continue
        maximum = _bounded("AGENCY_MAX_STARTS_PER_PUMP", 2, 1, 20)
        started = 0
        for _index in range(maximum):
            request = self._claim_next()
            if request is None:
                break
            self.process_request(request.id)
            started += 1
        return started

    def _claim_next(self):
        now = timezone.now()
        with transaction.atomic():
            request = (
                AgencyDecisionLog.objects.select_for_update()
                .select_related("profile", "profile__npc", "motive")
                .filter(status=AgencyDecisionLog.Status.PENDING, due_at__lte=now)
                .order_by("-priority", "due_at", "id")
                .first()
            )
            if request is None:
                return None
            profile = request.profile
            if (
                not profile.active
                or request.expected_revision != profile.goal_revision
                or request.motive_id != profile.current_motive_id
            ):
                request.status = AgencyDecisionLog.Status.STALE
                request.error = "profile or goal revision changed before dispatch"
                request.finished_at = now
                request.save()
                return None
            dispatcher = get_dispatcher()
            if dispatcher.is_npc_busy(profile.npc_id):
                request.due_at = now + timedelta(
                    seconds=_bounded("AGENCY_BUSY_BACKOFF_REAL_SECONDS", 5, 1, 300)
                )
                request.save(update_fields=["due_at", "updated_at"])
                return None
            request.status = AgencyDecisionLog.Status.RUNNING
            request.attempts += 1
            request.started_at = now
            request.error = ""
            request.save()
            return request

    def process_request(self, request_id, *, client=None):
        request = (
            AgencyDecisionLog.objects.select_related(
                "profile",
                "profile__npc",
                "motive",
            )
            .filter(id=int(request_id), status=AgencyDecisionLog.Status.RUNNING)
            .first()
        )
        if request is None:
            return None
        profile = request.profile
        llm_profile = LLMAgentProfile.objects.filter(
            npc_id=profile.npc_id,
            active=True,
        ).first()
        if llm_profile is None:
            return facade.mark_failure(request.id, "LLMNPC profile is inactive or missing")
        try:
            truth, evidence, facts = facade.check_goal(profile)
            actions = action_candidates()
            if not actions:
                raise ValueError("No ActionSpec tagged 'agency' is available.")
            targets = self._targets(profile.npc)
            goals = get_goal_registry().all(motive=profile.current_motive)
            recent_attempts = list(
                profile.decisions.exclude(action_id="")
                .order_by("-id")
                .values(
                    "id",
                    "action_id",
                    "outcome_status",
                    "outcome",
                )[:5]
            )
            context = llmstore_tools.assemble_context(
                character=profile.npc,
                location=getattr(profile.npc, "location", None),
                input_text=profile.goal_text,
                command_name="agency",
                token_budget=_bounded("AGENCY_CONTEXT_TOKEN_BUDGET", 6000, 400, 50000),
                mode="npc_reaction",
            )
            memory_context = ""
            memory_trace_id = None
            if bool(getattr(settings, "LLMAGENT_EDGE_MEMORY_ENABLED", False)):
                from llmagent.edge_memory.facade import facade as memory_facade

                memory_context, memory_trace_id = memory_facade.agency_context(profile)
            prompt = build_prompt(
                profile=profile,
                check_truth=str(truth),
                check_evidence=evidence,
                actions=actions,
                targets=targets,
                goals=goals,
                recent_attempts=recent_attempts,
                context_text=context.text,
                memory_context=memory_context,
            )
            purpose = LLMPurpose.AGENCY_DECISION
            purpose_policy = registry.resolve_policy(purpose)
            resolved = registry.resolve(purpose, profile=llm_profile)
            request.model_metadata = resolved.audit_snapshot()
            request.parsed = {
                "candidate_snapshot": {
                    "action_ids": [spec.id for spec in actions],
                    "target_ids": [obj.id for obj in targets],
                    "goal_candidate_keys": [goal.key for goal in goals],
                    "checker_truth": str(truth),
                    "checker_facts": facts,
                    "memory_recall_trace_id": memory_trace_id,
                    "memory_context_injected": bool(memory_context),
                }
            }
            request.save(update_fields=["model_metadata", "parsed", "updated_at"])
            llm_client = client or OpenAICompatibleClient()

            def run_completion():
                return llm_client.complete_structured_resolved(
                    resolved,
                    prompt,
                    system=str(getattr(settings, "AGENCY_SYSTEM_PROMPT", SYSTEM_PROMPT)),
                    schema_name="agency_decision",
                    schema=decision_schema([goal.key for goal in goals]),
                )

            deferred = get_dispatcher().submit(
                npc_id=profile.npc_id,
                priority=purpose_policy.priority,
                kind="agency",
                purpose=purpose,
                work_class=purpose_policy.work_class,
                parallel_group=purpose_policy.parallel_group,
                provider_key=resolved.endpoint_key,
                deadline_seconds=purpose_policy.queue_deadline_seconds,
                factory=run_completion,
            )
        except Exception as err:
            return facade.mark_failure(request.id, str(err))
        deferred.addTimeout(
            purpose_policy.total_deadline_seconds,
            reactor,
        )
        deferred.addCallback(lambda content: self._apply_content(request.id, content))
        deferred.addErrback(
            lambda failure: facade.mark_failure(
                request.id,
                failure.getErrorMessage(),
                timed_out=failure.check(DeferredTimeoutError) is not None,
            )
        )
        return deferred

    def _apply_content(self, request_id, content):
        request = AgencyDecisionLog.objects.select_related(
            "profile",
            "profile__npc",
        ).get(id=int(request_id))
        if request.status != AgencyDecisionLog.Status.RUNNING:
            return request
        snapshot = dict((request.parsed or {}).get("candidate_snapshot") or {})
        try:
            decision = parse_decision(
                content,
                motive_id=request.motive_id,
                allowed_action_ids=snapshot.get("action_ids") or (),
                allowed_target_ids=snapshot.get("target_ids") or (),
                allowed_goal_candidate_keys=snapshot.get("goal_candidate_keys") or (),
            )
        except Exception as err:
            request.raw_response = str(content or "")[:12000]
            request.save(update_fields=["raw_response", "updated_at"])
            return facade.mark_failure(request.id, str(err))
        request.raw_response = str(content or "")[:12000]
        request.save(update_fields=["raw_response", "updated_at"])
        target = None
        if decision.target_id is not None:
            from evennia.objects.models import ObjectDB

            target = ObjectDB.objects.filter(id=decision.target_id).first()
            if target is None:
                return facade.mark_failure(request.id, "Selected target no longer exists.")
        return facade.apply_decision(
            decision_id=request.id,
            decision=decision,
            target=target,
        )

    @staticmethod
    def _targets(npc):
        location = getattr(npc, "location", None)
        if location is None:
            return []
        return [
            obj
            for obj in location.contents
            if obj != npc and getattr(obj, "destination", None) is None
        ][:_bounded("AGENCY_TARGET_LIMIT", 12, 1, 50)]


def _bounded(name, default, minimum, maximum):
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


scheduler = AgencyScheduler()
