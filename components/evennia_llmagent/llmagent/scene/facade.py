from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from llmagent.models import (
    RPAudienceEmission,
    RPBeat,
    RPObservationReceipt,
    RPProposal,
    RPResolution,
    RPScene,
    RPSceneInput,
    RPSceneInvitation,
    RPSceneMember,
    RPSceneProposalRequest,
)

from .events import emit_scene_outcomes
from .policy import get_perception_policy, get_scene_policy
from .types import (
    CanonicalFact,
    ObservationView,
    SceneMemberSpec,
    validate_observation_view,
)


class SceneAuthorityError(ValueError):
    pass


class SceneStaleError(SceneAuthorityError):
    pass


class SceneAuthorityFacade:
    def create_scene(
        self,
        *,
        scope_object,
        scene_kind,
        members=(),
        source_session=None,
        director_profile_key="",
        metadata=None,
    ):
        scene_kind = _key(scene_kind, "scene_kind", 64)
        normalized_members = tuple(_member_spec(value) for value in members)
        if not normalized_members:
            raise SceneAuthorityError("A scene requires at least one initial member.")
        try:
            with transaction.atomic():
                type(scope_object).objects.select_for_update().get(id=scope_object.id)
                if RPScene.objects.filter(
                    scope_object=scope_object,
                    scene_kind=scene_kind,
                    status=RPScene.Status.ACTIVE,
                ).exists():
                    raise SceneAuthorityError(
                        f"Scope #{scope_object.id} already has an active {scene_kind} scene."
                    )
                scene = RPScene.objects.create(
                    scope_object=scope_object,
                    scene_kind=scene_kind,
                    source_session=source_session,
                    director_profile_key=str(director_profile_key or "")[:96],
                    metadata=dict(metadata or {}),
                )
                seen = set()
                for spec in normalized_members:
                    if spec.object.id in seen:
                        raise SceneAuthorityError("Initial scene members must be unique.")
                    seen.add(spec.object.id)
                    self._create_member_locked(
                        scene=scene,
                        spec=spec,
                        joined_revision=scene.revision,
                        joined_input_seq=0,
                        eligible_beat_index=1,
                        activate_submit=spec.can_submit,
                    )
                return scene
        except IntegrityError as err:
            raise SceneAuthorityError(
                f"Scope #{scope_object.id} already has an active {scene_kind} scene."
            ) from err

    def add_member(
        self,
        *,
        scene,
        object,
        role=RPSceneMember.Role.ACTOR,
        presence=RPSceneMember.Presence.LOCAL,
        can_submit=True,
        metadata=None,
    ):
        spec = _member_spec(
            SceneMemberSpec(
                object=object,
                role=role,
                presence=presence,
                can_submit=can_submit,
                metadata=dict(metadata or {}),
            )
        )
        with transaction.atomic():
            locked = self._lock_active_scene(scene.id)
            open_beat = locked.beats.filter(
                status__in=[
                    RPBeat.Status.COLLECTING,
                    RPBeat.Status.LOCKED,
                    RPBeat.Status.RESOLVING,
                    RPBeat.Status.FACTS_COMMITTED,
                    RPBeat.Status.RENDERING,
                ]
            ).first()
            locked.revision += 1
            locked.input_seq += 1
            locked.save(update_fields=["revision", "input_seq", "updated_at"])
            eligible = locked.current_beat_index + 1
            activate_submit = bool(spec.can_submit and open_beat is None)
            existing = locked.members.select_for_update().filter(object=object).first()
            if existing is not None:
                if existing.active:
                    raise SceneAuthorityError(
                        f"{object.key} is already an active member of scene #{locked.id}."
                    )
                existing.role = spec.role
                existing.presence = spec.presence
                existing.can_submit = activate_submit
                existing.joined_revision = locked.revision
                existing.joined_input_seq = locked.input_seq
                existing.eligible_beat_index = eligible
                existing.left_revision = None
                existing.left_at = None
                existing.active = True
                existing.metadata = self._member_metadata(
                    spec,
                    activate_submit=activate_submit,
                )
                existing.save()
                member = existing
            else:
                member = self._create_member_locked(
                    scene=locked,
                    spec=spec,
                    joined_revision=locked.revision,
                    joined_input_seq=locked.input_seq,
                    eligible_beat_index=eligible,
                    activate_submit=activate_submit,
                )
            self._stale_open_requests_locked(
                locked,
                reason="membership_revision_changed",
            )
            return member

    def remove_member(self, *, scene, object, reason="left_scene"):
        now = timezone.now()
        with transaction.atomic():
            locked = self._lock_active_scene(scene.id)
            member = (
                locked.members.select_for_update()
                .filter(object=object, active=True)
                .first()
            )
            if member is None:
                raise SceneAuthorityError(
                    f"{object.key} is not an active member of scene #{locked.id}."
                )
            locked.revision += 1
            locked.input_seq += 1
            locked.save(update_fields=["revision", "input_seq", "updated_at"])
            member.active = False
            member.can_submit = False
            member.left_revision = locked.revision
            member.left_at = now
            member.metadata = {
                **dict(member.metadata or {}),
                "left_reason": str(reason or "left_scene")[:96],
            }
            member.save()
            self._stale_open_requests_locked(
                locked,
                reason="membership_revision_changed",
            )
            return member

    def invite(
        self,
        *,
        scene,
        invitee,
        inviter=None,
        role=RPSceneMember.Role.ACTOR,
        presence=RPSceneMember.Presence.LOCAL,
        expires_at=None,
        idempotency_key=None,
        metadata=None,
    ):
        scene = RPScene.objects.get(id=scene.id)
        if scene.status != RPScene.Status.ACTIVE:
            raise SceneAuthorityError("Invitations require an active scene.")
        return RPSceneInvitation.objects.create(
            scene=scene,
            invitee=invitee,
            inviter=inviter,
            role=_choice(role, RPSceneMember.Role.values, "role"),
            presence=_choice(
                presence,
                RPSceneMember.Presence.values,
                "presence",
            ),
            expected_revision=scene.revision,
            expires_at=expires_at,
            idempotency_key=idempotency_key
            or f"scene:{scene.id}:invite:{invitee.id}:rev:{scene.revision}",
            metadata=dict(metadata or {}),
        )

    def respond_invitation(self, *, invitation, accept):
        now = timezone.now()
        with transaction.atomic():
            row = (
                RPSceneInvitation.objects.select_for_update()
                .select_related("scene", "invitee")
                .get(id=invitation.id)
            )
            if row.status != RPSceneInvitation.Status.PENDING:
                return row
            if row.expires_at and row.expires_at <= now:
                row.status = RPSceneInvitation.Status.EXPIRED
                row.responded_at = now
                row.save(update_fields=["status", "responded_at"])
                return row
            if not accept:
                row.status = RPSceneInvitation.Status.DECLINED
                row.responded_at = now
                row.save(update_fields=["status", "responded_at"])
                return row
            row.status = RPSceneInvitation.Status.ACCEPTED
            row.responded_at = now
            row.save(update_fields=["status", "responded_at"])
        self.add_member(
            scene=row.scene,
            object=row.invitee,
            role=row.role,
            presence=row.presence,
            can_submit=row.role == RPSceneMember.Role.ACTOR,
            metadata={"invitation_id": row.id},
        )
        return row

    def open_beat(
        self,
        *,
        scene,
        authority_mode=RPBeat.Mode.FULL_BEAT,
        phase=RPBeat.Phase.TURN,
        deadline_seconds=None,
        metadata=None,
    ):
        with transaction.atomic():
            locked = self._lock_active_scene(scene.id)
            if locked.beats.filter(
                status__in=[
                    RPBeat.Status.COLLECTING,
                    RPBeat.Status.LOCKED,
                    RPBeat.Status.RESOLVING,
                    RPBeat.Status.FACTS_COMMITTED,
                    RPBeat.Status.RENDERING,
                ]
            ).exists():
                raise SceneAuthorityError(
                    f"Scene #{locked.id} already has an in-flight Beat."
                )
            locked.current_beat_index += 1
            locked.save(update_fields=["current_beat_index", "updated_at"])
            eligible = list(
                locked.members.select_for_update().filter(
                    active=True,
                    role=RPSceneMember.Role.ACTOR,
                    eligible_beat_index__lte=locked.current_beat_index,
                )
            )
            for member in eligible:
                desired = bool(
                    dict(member.metadata or {}).get(
                        "requested_can_submit",
                        member.can_submit,
                    )
                )
                if member.can_submit != desired:
                    member.can_submit = desired
                    member.save(update_fields=["can_submit", "updated_at"])
            deadline = None
            if deadline_seconds is not None:
                deadline = timezone.now() + timedelta(
                    seconds=max(1, min(int(deadline_seconds), 3600))
                )
            return RPBeat.objects.create(
                scene=locked,
                session=None,
                beat_index=locked.current_beat_index,
                authority_mode=_choice(
                    authority_mode,
                    RPBeat.Mode.values,
                    "authority_mode",
                ),
                phase=_choice(phase, RPBeat.Phase.values, "phase"),
                expected_revision=locked.revision,
                membership_revision=locked.revision,
                deadline_at=deadline,
                metadata=dict(metadata or {}),
            )

    def submit_input(
        self,
        *,
        beat,
        actor,
        speech="",
        action_id="",
        target_ids=(),
        params=None,
        source=RPSceneInput.Source.PLAYER,
        expected_membership_revision=None,
        idempotency_key=None,
        metadata=None,
    ):
        speech = str(speech or "").strip()
        action_id = str(action_id or "").strip()
        if len(speech) > _bounded("LLMAGENT_SCENE_MAX_SPEECH_CHARS", 1200, 1, 8000):
            raise SceneAuthorityError("Scene speech exceeds its configured bound.")
        target_ids = _target_ids(target_ids)
        params = _params(params)
        source = _choice(source, RPSceneInput.Source.values, "source")
        with transaction.atomic():
            row = (
                RPBeat.objects.select_for_update()
                .select_related("scene")
                .get(id=beat.id)
            )
            scene = RPScene.objects.select_for_update().get(id=row.scene_id)
            if row.status != RPBeat.Status.COLLECTING:
                raise SceneAuthorityError("Scene input requires a collecting Beat.")
            expected = (
                row.membership_revision
                if expected_membership_revision is None
                else int(expected_membership_revision)
            )
            if (
                scene.status != RPScene.Status.ACTIVE
                or scene.revision != expected
                or row.membership_revision != expected
            ):
                raise SceneStaleError(
                    "Scene membership changed after the proposal context was frozen."
                )
            member = (
                scene.members.select_for_update()
                .filter(
                    object=actor,
                    active=True,
                    role=RPSceneMember.Role.ACTOR,
                )
                .first()
            )
            if (
                member is None
                or not member.can_submit
                or member.eligible_beat_index > row.beat_index
            ):
                raise SceneAuthorityError(
                    f"{actor.key} is not eligible to submit in Beat #{row.id}."
                )
            view = self.observation_for_actor(scene=scene, beat=row, actor=actor)
            policy = get_scene_policy(scene.scene_kind)
            action_specs = tuple(
                policy.action_specs(
                    scene=scene,
                    beat=row,
                    actor=actor,
                    observation_view=view,
                )
                or ()
            )
            allowed_actions = {spec.id for spec in action_specs}
            if action_id and action_id not in allowed_actions:
                raise SceneAuthorityError(
                    f"Action {action_id} is not available to {actor.key}."
                )
            allowed_targets = {
                int(value)
                for value in policy.allowed_target_ids(
                    scene=scene,
                    beat=row,
                    actor=actor,
                    observation_view=view,
                )
            }
            if not set(target_ids).issubset(allowed_targets):
                raise SceneAuthorityError("Scene input contains an unavailable target.")
            kind = _input_kind(speech, action_id)
            if kind == RPSceneInput.Kind.PASS and (speech or action_id):
                raise SceneAuthorityError("Invalid pass input.")
            scene.input_seq += 1
            scene.save(update_fields=["input_seq", "updated_at"])
            key = idempotency_key or (
                f"scene:{scene.id}:beat:{row.id}:actor:{actor.id}:"
                f"rev:{expected}"
            )
            input_row = RPSceneInput.objects.create(
                scene=scene,
                beat=row,
                actor=actor,
                input_seq=scene.input_seq,
                membership_revision=expected,
                kind=kind,
                source=source,
                speech=speech,
                action_id=action_id,
                target_ids=list(target_ids),
                params=params,
                idempotency_key=key,
                metadata=dict(metadata or {}),
            )
            proposal_type = {
                RPSceneInput.Kind.SPEECH: RPProposal.ProposalType.SPEECH,
                RPSceneInput.Kind.ACTION: RPProposal.ProposalType.ACTION,
                RPSceneInput.Kind.COMPOSITE: RPProposal.ProposalType.COMPOSITE,
                RPSceneInput.Kind.PASS: RPProposal.ProposalType.PASS,
                RPSceneInput.Kind.SYSTEM: RPProposal.ProposalType.PASS,
            }[kind]
            proposal_source = {
                RPSceneInput.Source.PLAYER: RPProposal.Source.PLAYER,
                RPSceneInput.Source.LLM: RPProposal.Source.LLM,
                RPSceneInput.Source.SCRIPT: RPProposal.Source.SCRIPT,
                RPSceneInput.Source.AGENCY: RPProposal.Source.LLM,
            }[source]
            RPProposal.objects.create(
                beat=row,
                actor=actor,
                source=proposal_source,
                proposal_type=proposal_type,
                raw_text=speech,
                intent_envelope={
                    "version": "scene.input.v1",
                    "input_id": input_row.id,
                    "input_seq": input_row.input_seq,
                    "speech": speech,
                    "action_id": action_id,
                    "target_ids": list(target_ids),
                    "params": params,
                },
                target_ids=list(target_ids),
                expected_revision=expected,
                visibility="projected",
                idempotency_key=f"{key}:proposal",
                metadata={"scene_input_id": input_row.id},
            )
            return input_row

    def lock_beat(self, *, beat):
        with transaction.atomic():
            row = RPBeat.objects.select_for_update().get(id=beat.id)
            if row.status == RPBeat.Status.LOCKED:
                return row
            if row.status != RPBeat.Status.COLLECTING:
                raise SceneAuthorityError("Only a collecting Beat can be locked.")
            row.status = RPBeat.Status.LOCKED
            row.locked_at = timezone.now()
            row.save(update_fields=["status", "locked_at"])
            row.scene_inputs.filter(status=RPSceneInput.Status.PENDING).update(
                status=RPSceneInput.Status.LOCKED
            )
            return row

    def resolve_beat(self, *, beat, render_mode="llm"):
        outcomes = []
        with transaction.atomic():
            row = (
                RPBeat.objects.select_for_update()
                .select_related("scene", "scene__scope_object")
                .get(id=beat.id)
            )
            if row.scene_id is None:
                raise SceneAuthorityError("Scene Authority requires RPBeat.scene.")
            if row.status == RPBeat.Status.COLLECTING:
                row.status = RPBeat.Status.LOCKED
                row.locked_at = timezone.now()
                row.save(update_fields=["status", "locked_at"])
                row.scene_inputs.filter(status=RPSceneInput.Status.PENDING).update(
                    status=RPSceneInput.Status.LOCKED
                )
            if row.status != RPBeat.Status.LOCKED:
                raise SceneAuthorityError("Only a locked Scene Beat can resolve.")
            row.status = RPBeat.Status.RESOLVING
            row.save(update_fields=["status"])
            scene = RPScene.objects.select_for_update().get(id=row.scene_id)
            inputs = list(
                row.scene_inputs.select_related("actor").order_by("input_seq")
            )
            proposals = list(row.proposals.select_related("actor").order_by("id"))
            policy = get_scene_policy(scene.scene_kind)
            raw_facts = policy.resolve(
                scene=scene,
                beat=row,
                inputs=tuple(inputs),
                proposals=tuple(proposals),
            )
            facts = self._validate_facts(
                scene=scene,
                inputs=inputs,
                raw_facts=raw_facts,
            )
            serialized = [fact.as_dict() for fact in facts]
            result_hash = hashlib.sha256(
                json.dumps(
                    serialized,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            resolution = RPResolution.objects.create(
                beat=row,
                snapshot_revision=row.membership_revision,
                resolver_id=str(getattr(policy, "key", scene.scene_kind))[:160],
                canonical_facts=serialized,
                canonical_actions=[
                    fact.as_dict() for fact in facts if fact.kind == "action"
                ],
                accepted_claims=[],
                rejected_claims=[],
                result_hash=result_hash,
            )
            origins = {fact.origin_input_seq for fact in facts}
            for input_row in inputs:
                accepted = input_row.input_seq in origins or input_row.kind == RPSceneInput.Kind.PASS
                input_row.status = (
                    RPSceneInput.Status.RESOLVED
                    if accepted
                    else RPSceneInput.Status.REJECTED
                )
                input_row.save(update_fields=["status", "updated_at"])
                proposal = next(
                    (
                        value
                        for value in proposals
                        if int(
                            dict(value.metadata or {}).get(
                                "scene_input_id",
                                0,
                            )
                        )
                        == input_row.id
                    ),
                    None,
                )
                if proposal:
                    proposal.status = (
                        RPProposal.Status.ACCEPTED
                        if accepted
                        else RPProposal.Status.REJECTED
                    )
                    proposal.save(update_fields=["status"])
                outcomes.append(
                    {
                        "version": "rp.scene.outcome.v1",
                        "scene_id": scene.id,
                        "beat_id": row.id,
                        "input_id": input_row.id,
                        "input_seq": input_row.input_seq,
                        "actor_id": input_row.actor_id,
                        "source": input_row.source,
                        "speech": input_row.speech,
                        "action_id": input_row.action_id,
                        "target_ids": list(input_row.target_ids or []),
                        "status": "succeeded" if accepted else "failed",
                        "reason_code": "canonical_fact_committed"
                        if accepted
                        else "proposal_rejected",
                        "fact_ids": [
                            fact.fact_id
                            for fact in facts
                            if fact.origin_input_seq == input_row.input_seq
                        ],
                    }
                )
            row.status = RPBeat.Status.FACTS_COMMITTED
            row.resolved_at = timezone.now()
            row.save(update_fields=["status", "resolved_at"])
            self._project_and_create_emissions_locked(
                scene=scene,
                beat=row,
                resolution=resolution,
                facts=facts,
                render_mode=render_mode,
            )
            row.refresh_from_db()
        if outcomes:
            emit_scene_outcomes(outcomes)
        return row

    def finalize_emission(
        self,
        *,
        emission_id,
        text,
        model_metadata=None,
        fallback=False,
        error="",
    ):
        with transaction.atomic():
            emission = (
                RPAudienceEmission.objects.select_for_update()
                .select_related("beat")
                .get(id=int(emission_id))
            )
            if emission.status not in {
                RPAudienceEmission.Status.PENDING,
                RPAudienceEmission.Status.RUNNING,
            }:
                return emission
            safe_text = _emission_text(text)
            if not safe_text:
                safe_text = deterministic_render(emission.observation_view)
                fallback = True
            emission.text = safe_text
            emission.status = (
                RPAudienceEmission.Status.FALLBACK
                if fallback
                else RPAudienceEmission.Status.SUCCEEDED
            )
            emission.renderer_kind = "deterministic" if fallback else "llm"
            emission.model_metadata = dict(model_metadata or {})
            emission.validation_stage = "fallback" if fallback else "validated"
            emission.error = str(error or "")[:2000]
            emission.finished_at = timezone.now()
            emission.save()
            self._sync_receipts_and_beat_locked(emission.beat)
            return emission

    def fail_emission(self, *, emission_id, error):
        emission = RPAudienceEmission.objects.get(id=int(emission_id))
        return self.finalize_emission(
            emission_id=emission.id,
            text=deterministic_render(emission.observation_view),
            fallback=True,
            error=error,
        )

    def observation_for_actor(self, *, scene, beat, actor):
        receipt = (
            RPObservationReceipt.objects.filter(
                beat=beat,
                observer=actor,
            )
            .order_by("-id")
            .first()
        )
        if receipt:
            return dict(receipt.observation_view or {})
        prior = (
            RPObservationReceipt.objects.filter(
                beat__scene=scene,
                beat__beat_index__lt=beat.beat_index,
                observer=actor,
            )
            .order_by("-beat__beat_index")
            .first()
        )
        if prior:
            return dict(prior.observation_view or {})
        return get_scene_policy(scene.scene_kind).initial_observation_view(
            scene=scene,
            beat=beat,
            actor=actor,
        ).as_dict()

    def receipts_for(self, *, observer, scene=None):
        rows = RPObservationReceipt.objects.filter(observer=observer)
        if scene is not None:
            rows = rows.filter(beat__scene=scene)
        return rows.select_related("beat", "beat__scene").order_by(
            "beat__scene_id",
            "beat__beat_index",
        )

    def replay_receipts(self, *, observer, scene=None, send=None):
        sender = send or observer.msg
        delivered = []
        for receipt in self.receipts_for(observer=observer, scene=scene).filter(
            delivery_status__in=[
                RPObservationReceipt.DeliveryStatus.PENDING,
                RPObservationReceipt.DeliveryStatus.REPLAY_PENDING,
            ]
        ):
            sender(receipt.emission_text)
            receipt.delivery_attempts += 1
            receipt.delivery_status = RPObservationReceipt.DeliveryStatus.DELIVERED
            receipt.delivered_at = timezone.now()
            receipt.save(
                update_fields=[
                    "delivery_attempts",
                    "delivery_status",
                    "delivered_at",
                    "updated_at",
                ]
            )
            delivered.append(receipt)
        return delivered

    def close_scene(self, *, scene, reason="closed", interrupted=False):
        outcomes = []
        with transaction.atomic():
            row = RPScene.objects.select_for_update().get(id=scene.id)
            if row.status in {RPScene.Status.CLOSED, RPScene.Status.INTERRUPTED}:
                return row
            row.revision += 1
            row.status = (
                RPScene.Status.INTERRUPTED
                if interrupted
                else RPScene.Status.CLOSED
            )
            row.closed_at = timezone.now()
            row.metadata = {
                **dict(row.metadata or {}),
                "close_reason": str(reason or "closed")[:96],
            }
            row.save()
            self._stale_open_requests_locked(row, reason="scene_closed")
            members = list(row.members.filter(active=True))
            row.members.filter(active=True).update(
                active=False,
                can_submit=False,
                left_revision=row.revision,
                left_at=row.closed_at,
            )
            for member in members:
                outcomes.append(
                    {
                        "version": "rp.scene.outcome.v1",
                        "scene_id": row.id,
                        "beat_id": None,
                        "input_id": None,
                        "input_seq": row.input_seq,
                        "actor_id": member.object_id,
                        "source": "system",
                        "speech": "",
                        "action_id": "",
                        "target_ids": [],
                        "status": "interrupted" if interrupted else "closed",
                        "reason_code": str(reason or "scene_closed")[:96],
                        "fact_ids": [],
                    }
                )
        emit_scene_outcomes(outcomes)
        return row

    def _project_and_create_emissions_locked(
        self,
        *,
        scene,
        beat,
        resolution,
        facts,
        render_mode,
    ):
        policy = get_perception_policy(scene.scene_kind)
        members = list(
            scene.members.select_related("object").filter(active=True).order_by("id")
        )
        groups = defaultdict(list)
        views = {}
        for member in members:
            observer_facts = tuple(
                fact
                for fact in facts
                if fact.origin_input_seq == 0
                or fact.origin_input_seq >= member.joined_input_seq
            )
            snapshot = {
                "member_id": member.id,
                "object_id": member.object_id,
                "role": member.role,
                "presence": member.presence,
                "can_submit": member.can_submit,
                "joined_revision": member.joined_revision,
                "joined_input_seq": member.joined_input_seq,
                "metadata": dict(member.metadata or {}),
            }
            view = policy.project(
                scene=scene,
                beat=beat,
                canonical_facts=observer_facts,
                observer_snapshot=snapshot,
            )
            view = validate_observation_view(
                view,
                observer_id=member.object_id,
                beat_id=beat.id,
                allowed_fact_ids={fact.fact_id for fact in observer_facts},
            )
            views[member.object_id] = view
            groups[view.view_hash].append(member)
        max_groups = _bounded(
            "LLMAGENT_SCENE_MAX_VIEW_GROUPS",
            8,
            1,
            128,
        )
        force_fallback = render_mode != "llm" or len(groups) > max_groups
        for view_hash, group in groups.items():
            representative = views[group[0].object_id]
            text = (
                deterministic_render(representative.hash_payload())
                if force_fallback
                else ""
            )
            emission = RPAudienceEmission.objects.create(
                beat=beat,
                view_hash=view_hash,
                observation_view=representative.hash_payload(),
                text=text,
                status=RPAudienceEmission.Status.FALLBACK
                if force_fallback
                else RPAudienceEmission.Status.PENDING,
                renderer_kind="deterministic" if force_fallback else "llm",
                idempotency_key=f"scene:{scene.id}:beat:{beat.id}:view:{view_hash}",
                validation_stage="fallback" if force_fallback else "pending",
                finished_at=timezone.now() if force_fallback else None,
            )
            for member in group:
                view = views[member.object_id]
                RPObservationReceipt.objects.create(
                    beat=beat,
                    observer=member.object,
                    emission=emission,
                    view_hash=view_hash,
                    fact_refs=[fact.fact_id for fact in view.facts],
                    observation_view=view.as_dict(),
                    modalities=list(view.modalities),
                    identified_entities=list(view.identified_entities),
                    redactions=list(view.redactions),
                    emission_text=text,
                    idempotency_key=(
                        f"scene:{scene.id}:beat:{beat.id}:observer:{member.object_id}"
                    ),
                    metadata={
                        "scene_id": scene.id,
                        "resolution_id": resolution.id,
                    },
                )
        beat.status = (
            RPBeat.Status.COMMITTED
            if force_fallback
            else RPBeat.Status.RENDERING
        )
        beat.committed_at = timezone.now() if force_fallback else None
        beat.save(update_fields=["status", "committed_at"])

    def _sync_receipts_and_beat_locked(self, beat):
        emissions = list(beat.audience_emissions.select_for_update())
        for emission in emissions:
            if emission.status in {
                RPAudienceEmission.Status.SUCCEEDED,
                RPAudienceEmission.Status.FALLBACK,
            }:
                emission.receipts.update(emission_text=emission.text)
        if emissions and all(
            emission.status
            in {
                RPAudienceEmission.Status.SUCCEEDED,
                RPAudienceEmission.Status.FALLBACK,
            }
            for emission in emissions
        ):
            beat.status = RPBeat.Status.COMMITTED
            beat.committed_at = timezone.now()
            beat.save(update_fields=["status", "committed_at"])

    def _validate_facts(self, *, scene, inputs, raw_facts):
        input_seqs = {item.input_seq for item in inputs}
        active_member_ids = set(
            scene.members.filter(active=True).values_list("object_id", flat=True)
        )
        facts = []
        seen = set()
        for value in tuple(raw_facts or ()):
            fact = CanonicalFact.from_value(value)
            if fact.fact_id in seen:
                raise SceneAuthorityError(
                    f"Resolver duplicated canonical fact {fact.fact_id}."
                )
            seen.add(fact.fact_id)
            if fact.scope_id != scene.scope_object_id:
                raise SceneAuthorityError("Canonical fact escaped the Scene scope.")
            if fact.origin_input_seq not in input_seqs and fact.origin_input_seq != 0:
                raise SceneAuthorityError(
                    "Canonical fact references an unknown origin_input_seq."
                )
            referenced = set(fact.target_ids)
            if fact.actor_id is not None:
                referenced.add(fact.actor_id)
            if not referenced.issubset(active_member_ids):
                raise SceneAuthorityError(
                    "Canonical fact references a non-member object."
                )
            facts.append(fact)
        return tuple(facts)

    def _create_member_locked(
        self,
        *,
        scene,
        spec,
        joined_revision,
        joined_input_seq,
        eligible_beat_index,
        activate_submit,
    ):
        return RPSceneMember.objects.create(
            scene=scene,
            object=spec.object,
            role=spec.role,
            presence=spec.presence,
            can_submit=bool(activate_submit),
            joined_revision=joined_revision,
            joined_input_seq=joined_input_seq,
            eligible_beat_index=eligible_beat_index,
            metadata=self._member_metadata(
                spec,
                activate_submit=activate_submit,
            ),
        )

    @staticmethod
    def _member_metadata(spec, *, activate_submit):
        return {
            **dict(spec.metadata or {}),
            "requested_can_submit": bool(spec.can_submit),
            "submit_activated": bool(activate_submit),
        }

    @staticmethod
    def _lock_active_scene(scene_id):
        scene = RPScene.objects.select_for_update().get(id=int(scene_id))
        if scene.status != RPScene.Status.ACTIVE:
            raise SceneAuthorityError(f"Scene #{scene.id} is not active.")
        return scene

    @staticmethod
    def _stale_open_requests_locked(scene, *, reason):
        now = timezone.now()
        RPSceneProposalRequest.objects.filter(
            beat__scene=scene,
            status__in=[
                RPSceneProposalRequest.Status.PENDING,
                RPSceneProposalRequest.Status.RUNNING,
            ],
        ).update(
            status=RPSceneProposalRequest.Status.STALE,
            error=str(reason or "scene_revision_changed")[:2000],
            finished_at=now,
        )


def deterministic_render(observation_view):
    """Leak-safe fallback that reads only one already projected view."""

    value = dict(observation_view or {})
    lines = []
    for fact in list(value.get("facts") or []):
        payload = dict(fact.get("payload") or {})
        if fact.get("kind") == "speech" and payload.get("text"):
            actor = fact.get("actor_id")
            prefix = f"#{actor} says" if actor else "A voice says"
            lines.append(f"{prefix}: {payload['text']}")
        elif payload.get("description"):
            lines.append(str(payload["description"]))
        elif fact.get("kind") == "action":
            action_id = str(payload.get("action_id") or "an action")
            actor = fact.get("actor_id")
            prefix = f"#{actor}" if actor else "Someone"
            lines.append(f"{prefix} performs {action_id}.")
    return "\n".join(lines) if lines else "You perceive no new scene facts."


def _member_spec(value):
    if not isinstance(value, SceneMemberSpec):
        raise SceneAuthorityError("Scene members must be SceneMemberSpec values.")
    if getattr(value.object, "id", None) is None:
        raise SceneAuthorityError("Scene member object must be persistent.")
    role = _choice(value.role, RPSceneMember.Role.values, "role")
    presence = _choice(
        value.presence,
        RPSceneMember.Presence.values,
        "presence",
    )
    if role == RPSceneMember.Role.OBSERVER and value.can_submit:
        value = SceneMemberSpec(
            object=value.object,
            role=role,
            presence=presence,
            can_submit=False,
            metadata=dict(value.metadata or {}),
        )
    return SceneMemberSpec(
        object=value.object,
        role=role,
        presence=presence,
        can_submit=bool(value.can_submit),
        metadata=dict(value.metadata or {}),
    )


def _choice(value, allowed, field_name):
    normalized = str(value or "").strip().lower()
    if normalized not in set(allowed):
        raise SceneAuthorityError(f"Invalid {field_name}: {normalized or '<empty>'}.")
    return normalized


def _key(value, field_name, maximum):
    normalized = str(value or "").strip().lower()
    if (
        not normalized
        or len(normalized) > maximum
        or not all(char.isalnum() or char in "._-" for char in normalized)
    ):
        raise SceneAuthorityError(f"Invalid {field_name}.")
    return normalized


def _target_ids(values):
    if not isinstance(values, (list, tuple)) or len(values) > 16:
        raise SceneAuthorityError("target_ids must be a bounded list.")
    parsed = tuple(int(value) for value in values)
    if any(value < 1 for value in parsed) or len(parsed) != len(set(parsed)):
        raise SceneAuthorityError("target_ids must contain unique positive ids.")
    return parsed


def _params(value):
    value = {} if value is None else value
    if not isinstance(value, dict) or len(value) > 12:
        raise SceneAuthorityError("params must be a bounded object.")
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
    if len(encoded) > 6000 or "\ufffd" in encoded:
        raise SceneAuthorityError("params exceeds its safe bound.")
    return dict(value)


def _input_kind(speech, action_id):
    if speech and action_id:
        return RPSceneInput.Kind.COMPOSITE
    if speech:
        return RPSceneInput.Kind.SPEECH
    if action_id:
        return RPSceneInput.Kind.ACTION
    return RPSceneInput.Kind.PASS


def _emission_text(value):
    text = str(value or "").strip()
    maximum = _bounded("LLMAGENT_SCENE_MAX_EMISSION_CHARS", 4000, 64, 20000)
    if "\ufffd" in text or len(text) > maximum:
        return ""
    return text


def _bounded(name, default, minimum, maximum):
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


facade = SceneAuthorityFacade()
