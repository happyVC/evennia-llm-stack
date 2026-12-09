from __future__ import annotations

import hashlib
import json

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from twisted.internet import reactor
from twisted.internet.defer import TimeoutError as DeferredTimeoutError

from evennia.objects.models import ObjectDB

from llmagent.client import OpenAICompatibleClient
from llmagent.dispatcher import get_dispatcher
from llmagent.models import (
    LLMAgentProfile,
    RPAudienceEmission,
    RPBeat,
    RPScene,
    RPSceneMember,
    RPSceneProposalRequest,
)
from llmagent.protocol import sanitize_model_output
from llmagent.registry import LLMPurpose, registry

from .facade import SceneStaleError, deterministic_render, facade
from .policy import get_scene_policy
from .prompt import (
    PROPOSAL_SYSTEM,
    RENDER_SYSTEM,
    build_proposal_prompt,
    build_render_prompt,
)
from .protocol import parse_proposal, proposal_schema


class SceneDirectorScheduler:
    def recover_running(self):
        now = timezone.now()
        proposals = 0
        emissions = 0
        with transaction.atomic():
            for request in RPSceneProposalRequest.objects.select_for_update().filter(
                status=RPSceneProposalRequest.Status.RUNNING
            ):
                scene = request.beat.scene
                if (
                    scene
                    and scene.status == RPScene.Status.ACTIVE
                    and scene.revision == request.expected_scene_revision
                    and request.beat.status == RPBeat.Status.COLLECTING
                ):
                    request.status = RPSceneProposalRequest.Status.PENDING
                    request.due_at = now
                else:
                    request.status = RPSceneProposalRequest.Status.STALE
                    request.finished_at = now
                    request.error = "scene changed during server restart"
                request.save()
                proposals += 1
            for emission in RPAudienceEmission.objects.select_for_update().filter(
                status=RPAudienceEmission.Status.RUNNING
            ):
                if emission.beat.status == RPBeat.Status.RENDERING:
                    emission.status = RPAudienceEmission.Status.PENDING
                    emission.started_at = None
                else:
                    emission.status = RPAudienceEmission.Status.STALE
                    emission.finished_at = now
                    emission.error = "beat no longer rendering after restart"
                emission.save()
                emissions += 1
        return {"proposals": proposals, "emissions": emissions}

    def request_proposal(self, *, beat, actor, priority=80):
        with transaction.atomic():
            row = (
                RPBeat.objects.select_for_update()
                .select_related("scene")
                .get(id=beat.id)
            )
            if row.scene_id is None or row.status != RPBeat.Status.COLLECTING:
                raise ValueError("Scene proposal requires a collecting Scene Beat.")
            scene = RPScene.objects.select_for_update().get(id=row.scene_id)
            if (
                scene.status != RPScene.Status.ACTIVE
                or scene.revision != row.membership_revision
            ):
                raise SceneStaleError("Scene membership changed before proposal request.")
            member = scene.members.filter(
                object=actor,
                active=True,
                role=RPSceneMember.Role.ACTOR,
                can_submit=True,
                eligible_beat_index__lte=row.beat_index,
            ).first()
            if member is None:
                raise ValueError(f"{actor.key} cannot submit in this Beat.")
            observation_view = facade.observation_for_actor(
                scene=scene,
                beat=row,
                actor=actor,
            )
            policy = get_scene_policy(scene.scene_kind)
            action_specs = tuple(
                policy.action_specs(
                    scene=scene,
                    beat=row,
                    actor=actor,
                    observation_view=observation_view,
                )
                or ()
            )
            allowed_targets = tuple(
                int(value)
                for value in policy.allowed_target_ids(
                    scene=scene,
                    beat=row,
                    actor=actor,
                    observation_view=observation_view,
                )
            )
            key = (
                f"scene:{scene.id}:beat:{row.id}:proposal:{actor.id}:"
                f"rev:{scene.revision}"
            )
            request, _created = RPSceneProposalRequest.objects.get_or_create(
                idempotency_key=key,
                defaults={
                    "beat": row,
                    "actor": actor,
                    "expected_scene_revision": scene.revision,
                    "expected_membership_revision": row.membership_revision,
                    "observation_view": observation_view,
                    "view_hash": _view_hash(observation_view),
                    "allowed_action_ids": [spec.id for spec in action_specs],
                    "allowed_target_ids": list(allowed_targets),
                    "metadata": {"priority": int(priority)},
                },
            )
            return request

    def pump(self):
        if not bool(getattr(settings, "LLMAGENT_SCENE_AUTHORITY_ENABLED", False)):
            return {"proposals": 0, "emissions": 0}
        maximum = _bounded("LLMAGENT_SCENE_MAX_STARTS_PER_PUMP", 2, 1, 20)
        started_proposals = 0
        started_emissions = 0
        for _index in range(maximum):
            request = self._claim_proposal()
            if request is None:
                break
            self.process_proposal(request.id)
            started_proposals += 1
        for _index in range(maximum):
            emission = self._claim_emission()
            if emission is None:
                break
            self.process_emission(emission.id)
            started_emissions += 1
        return {
            "proposals": started_proposals,
            "emissions": started_emissions,
        }

    def _claim_proposal(self):
        with transaction.atomic():
            request = (
                RPSceneProposalRequest.objects.select_for_update()
                .select_related("beat", "beat__scene", "actor")
                .filter(
                    status=RPSceneProposalRequest.Status.PENDING,
                    due_at__lte=timezone.now(),
                )
                .order_by("due_at", "id")
                .first()
            )
            if request is None:
                return None
            scene = request.beat.scene
            if (
                scene is None
                or scene.status != RPScene.Status.ACTIVE
                or scene.revision != request.expected_scene_revision
                or request.beat.status != RPBeat.Status.COLLECTING
                or request.beat.membership_revision
                != request.expected_membership_revision
            ):
                request.status = RPSceneProposalRequest.Status.STALE
                request.error = "scene or membership revision changed"
                request.finished_at = timezone.now()
                request.save()
                return None
            if get_dispatcher().is_npc_busy(request.actor_id):
                return None
            request.status = RPSceneProposalRequest.Status.RUNNING
            request.attempts += 1
            request.started_at = timezone.now()
            request.error = ""
            request.save()
            return request

    def process_proposal(self, request_id, *, client=None):
        request = (
            RPSceneProposalRequest.objects.select_related(
                "beat",
                "beat__scene",
                "actor",
            )
            .filter(
                id=int(request_id),
                status=RPSceneProposalRequest.Status.RUNNING,
            )
            .first()
        )
        if request is None:
            return None
        profile = LLMAgentProfile.objects.filter(
            npc=request.actor,
            active=True,
        ).first()
        if profile is None:
            return self._fail_proposal(request.id, "LLMNPC profile is inactive or missing")
        scene = request.beat.scene
        policy = get_scene_policy(scene.scene_kind)
        action_specs = tuple(
            policy.action_specs(
                scene=scene,
                beat=request.beat,
                actor=request.actor,
                observation_view=dict(request.observation_view or {}),
            )
            or ()
        )
        action_specs = tuple(
            spec
            for spec in action_specs
            if spec.id in set(request.allowed_action_ids or [])
        )
        targets = list(
            ObjectDB.objects.filter(id__in=list(request.allowed_target_ids or []))
            .order_by("id")
        )
        prompt = build_proposal_prompt(
            actor=request.actor,
            observation_view=dict(request.observation_view or {}),
            action_specs=action_specs,
            targets=targets,
            policy_context=policy.proposal_context(
                scene=scene,
                beat=request.beat,
                actor=request.actor,
                observation_view=dict(request.observation_view or {}),
            ),
        )
        try:
            purpose = LLMPurpose.SCENE_PROPOSAL
            purpose_policy = registry.resolve_policy(purpose)
            resolved = registry.resolve(purpose, profile=profile)
            request.model_metadata = resolved.audit_snapshot()
            request.save(update_fields=["model_metadata", "updated_at"])
            llm_client = client or OpenAICompatibleClient()

            def run_completion():
                return llm_client.complete_structured_resolved(
                    resolved,
                    prompt,
                    system=str(
                        getattr(
                            settings,
                            "LLMAGENT_SCENE_PROPOSAL_SYSTEM_PROMPT",
                            PROPOSAL_SYSTEM,
                        )
                    ),
                    schema_name="scene_proposal",
                    schema=proposal_schema(
                        request.allowed_action_ids,
                        request.allowed_target_ids,
                    ),
                )

            deferred = get_dispatcher().submit(
                npc_id=request.actor_id,
                priority=purpose_policy.priority,
                kind="scene_proposal",
                purpose=purpose,
                work_class=purpose_policy.work_class,
                parallel_group=purpose_policy.parallel_group,
                provider_key=resolved.endpoint_key,
                deadline_seconds=purpose_policy.queue_deadline_seconds,
                factory=run_completion,
            )
        except Exception as err:
            return self._fail_proposal(request.id, str(err))
        deferred.addTimeout(
            purpose_policy.total_deadline_seconds,
            reactor,
        )
        deferred.addCallback(
            lambda content: self._apply_proposal_content(request.id, content)
        )
        deferred.addErrback(
            lambda failure: self._fail_proposal(
                request.id,
                failure.getErrorMessage(),
                timed_out=failure.check(DeferredTimeoutError) is not None,
            )
        )
        return deferred

    def _apply_proposal_content(self, request_id, content):
        request = RPSceneProposalRequest.objects.select_related(
            "beat",
            "beat__scene",
            "actor",
        ).get(id=int(request_id))
        if request.status != RPSceneProposalRequest.Status.RUNNING:
            return request
        request.raw_response = str(content or "")[:12000]
        request.save(update_fields=["raw_response", "updated_at"])
        try:
            decision = parse_proposal(
                content,
                allowed_action_ids=request.allowed_action_ids,
                allowed_target_ids=request.allowed_target_ids,
            )
            input_row = facade.submit_input(
                beat=request.beat,
                actor=request.actor,
                speech=decision.speech,
                action_id=decision.action_id,
                target_ids=decision.target_ids,
                params=decision.params,
                source="llm",
                expected_membership_revision=request.expected_membership_revision,
                idempotency_key=f"{request.idempotency_key}:input",
                metadata={"proposal_request_id": request.id},
            )
        except SceneStaleError as err:
            request.status = RPSceneProposalRequest.Status.STALE
            request.error = str(err)
            request.finished_at = timezone.now()
            request.save()
            return request
        except Exception as err:
            return self._fail_proposal(request.id, str(err))
        request.status = RPSceneProposalRequest.Status.SUCCEEDED
        request.parsed = {
            "version": "scene.proposal.v1",
            "input_id": input_row.id,
            "speech": decision.speech,
            "action_id": decision.action_id,
            "target_ids": list(decision.target_ids),
            "params": dict(decision.params),
        }
        request.finished_at = timezone.now()
        request.save()
        return request

    def _fail_proposal(self, request_id, error, *, timed_out=False):
        with transaction.atomic():
            request = RPSceneProposalRequest.objects.select_for_update().get(
                id=int(request_id)
            )
            if request.status not in {
                RPSceneProposalRequest.Status.PENDING,
                RPSceneProposalRequest.Status.RUNNING,
            }:
                return request
            request.status = (
                RPSceneProposalRequest.Status.TIMED_OUT
                if timed_out
                else RPSceneProposalRequest.Status.FAILED
            )
            request.error = str(error or "scene proposal failed")[:2000]
            request.finished_at = timezone.now()
            request.save()
            return request

    def _claim_emission(self):
        with transaction.atomic():
            emission = (
                RPAudienceEmission.objects.select_for_update()
                .select_related("beat", "beat__scene")
                .filter(
                    status=RPAudienceEmission.Status.PENDING,
                    beat__status=RPBeat.Status.RENDERING,
                )
                .order_by("created_at", "id")
                .first()
            )
            if emission is None:
                return None
            profile = self._director_profile(emission.beat.scene)
            if profile and get_dispatcher().is_npc_busy(profile.npc_id):
                return None
            emission.status = RPAudienceEmission.Status.RUNNING
            emission.attempts += 1
            emission.started_at = timezone.now()
            emission.error = ""
            emission.save()
            return emission

    def process_emission(self, emission_id, *, client=None):
        emission = (
            RPAudienceEmission.objects.select_related(
                "beat",
                "beat__scene",
            )
            .filter(
                id=int(emission_id),
                status=RPAudienceEmission.Status.RUNNING,
            )
            .first()
        )
        if emission is None:
            return None
        scene = emission.beat.scene
        profile = self._director_profile(scene)
        if profile is None:
            return facade.fail_emission(
                emission_id=emission.id,
                error="No active Director LLM profile; deterministic fallback used.",
            )
        try:
            purpose = LLMPurpose.SCENE_RENDER
            purpose_policy = registry.resolve_policy(purpose)
            resolved = registry.resolve(purpose, profile=profile)
            emission.model_metadata = resolved.audit_snapshot()
            emission.save(update_fields=["model_metadata", "updated_at"])
            llm_client = client or OpenAICompatibleClient()

            def run_completion():
                return llm_client.complete_resolved(
                    resolved,
                    build_render_prompt(emission.observation_view),
                    system=str(
                        getattr(
                            settings,
                            "LLMAGENT_SCENE_RENDER_SYSTEM_PROMPT",
                            RENDER_SYSTEM,
                        )
                    ),
                )

            deferred = get_dispatcher().submit(
                npc_id=profile.npc_id,
                priority=purpose_policy.priority,
                kind="scene_render",
                purpose=purpose,
                work_class=purpose_policy.work_class,
                parallel_group=purpose_policy.parallel_group,
                provider_key=resolved.endpoint_key,
                deadline_seconds=purpose_policy.queue_deadline_seconds,
                factory=run_completion,
            )
        except Exception as err:
            return facade.fail_emission(
                emission_id=emission.id,
                error=str(err),
            )
        deferred.addTimeout(
            purpose_policy.total_deadline_seconds,
            reactor,
        )
        deferred.addCallback(
            lambda content: self._apply_emission_content(emission.id, content)
        )
        deferred.addErrback(
            lambda failure: facade.fail_emission(
                emission_id=emission.id,
                error=failure.getErrorMessage(),
            )
        )
        return deferred

    def _apply_emission_content(self, emission_id, content):
        emission = RPAudienceEmission.objects.select_related(
            "beat",
            "beat__scene",
        ).get(id=int(emission_id))
        if emission.status != RPAudienceEmission.Status.RUNNING:
            return emission
        text = sanitize_model_output(str(content or ""))
        policy = get_scene_policy(emission.beat.scene.scene_kind)
        accepted, reason = policy.validate_emission(
            scene=emission.beat.scene,
            beat=emission.beat,
            observation_view=dict(emission.observation_view or {}),
            text=text,
        )
        if not accepted:
            return facade.finalize_emission(
                emission_id=emission.id,
                text=deterministic_render(emission.observation_view),
                model_metadata=emission.model_metadata,
                fallback=True,
                error=reason or "host emission validation rejected output",
            )
        return facade.finalize_emission(
            emission_id=emission.id,
            text=text,
            model_metadata=emission.model_metadata,
        )

    @staticmethod
    def _director_profile(scene):
        if scene is None:
            return None
        metadata = dict(scene.metadata or {})
        director_id = metadata.get("director_npc_id")
        if director_id:
            profile = LLMAgentProfile.objects.filter(
                npc_id=int(director_id),
                active=True,
            ).first()
            if profile:
                return profile
        return (
            LLMAgentProfile.objects.filter(
                active=True,
                npc__rp_scene_memberships__scene=scene,
                npc__rp_scene_memberships__active=True,
            )
            .order_by("id")
            .first()
        )


def _view_hash(value):
    payload = dict(value or {})
    payload.pop("observer_id", None)
    return hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _bounded(name, default, minimum, maximum):
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


scheduler = SceneDirectorScheduler()
