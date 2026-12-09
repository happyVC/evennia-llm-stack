from __future__ import annotations

from django.conf import settings
from django.utils.module_loading import import_string
from django.utils.timezone import now

from .types import CanonicalFact, ObservationFact, ObservationView


class ScenePolicy:
    """Host-owned world semantics for one scene kind."""

    key = "default"

    def action_specs(self, *, scene, beat, actor, observation_view):
        return ()

    def allowed_target_ids(self, *, scene, beat, actor, observation_view):
        return tuple(
            scene.members.filter(
                active=True,
                presence="local",
            )
            .exclude(object_id=actor.id)
            .values_list("object_id", flat=True)
        )

    def initial_observation_view(self, *, scene, beat, actor):
        return ObservationView(
            observer_id=actor.id,
            beat_id=beat.id,
            context={"scope_id": scene.scope_object_id},
        )

    def proposal_context(self, *, scene, beat, actor, observation_view):
        return ""

    def resolve(self, *, scene, beat, inputs, proposals):
        occurred_at = now().isoformat()
        facts = []
        for item in inputs:
            signals = {
                "visual": True,
                "audible": bool(item.speech),
                "range": "local",
            }
            if item.speech:
                facts.append(
                    CanonicalFact(
                        fact_id=f"b{beat.id}:i{item.input_seq}:speech",
                        kind="speech",
                        actor_id=item.actor_id,
                        target_ids=tuple(int(value) for value in item.target_ids),
                        scope_id=scene.scope_object_id,
                        origin_input_seq=item.input_seq,
                        signals=signals,
                        payload={"text": item.speech},
                        occurred_at=occurred_at,
                    )
                )
            if item.action_id:
                facts.append(
                    CanonicalFact(
                        fact_id=f"b{beat.id}:i{item.input_seq}:action",
                        kind="action",
                        actor_id=item.actor_id,
                        target_ids=tuple(int(value) for value in item.target_ids),
                        scope_id=scene.scope_object_id,
                        origin_input_seq=item.input_seq,
                        signals={"visual": True, "audible": False, "range": "local"},
                        payload={
                            "action_id": item.action_id,
                            "params": dict(item.params or {}),
                            "outcome_status": "succeeded",
                        },
                        occurred_at=occurred_at,
                    )
                )
        return facts

    def validate_emission(self, *, scene, beat, observation_view, text):
        """Return ``(accepted, reason)`` for one already projected rendering."""

        if not str(text or "").strip():
            return False, "renderer returned empty text"
        return True, ""


class PerceptionPolicy:
    """Host-owned projection from facts to one observer's authorized view."""

    key = "default"

    def project(self, *, scene, beat, canonical_facts, observer_snapshot):
        raise NotImplementedError


class DefaultScenePolicy(ScenePolicy):
    pass


class DefaultPerceptionPolicy(PerceptionPolicy):
    """Safe baseline: local non-hidden members see local public signals."""

    def project(self, *, scene, beat, canonical_facts, observer_snapshot):
        observer_id = int(observer_snapshot["object_id"])
        presence = observer_snapshot.get("presence")
        visible_facts = []
        modalities = set()
        identified = set()
        redactions = []
        for fact in canonical_facts:
            signals = dict(fact.signals or {})
            explicitly_remote = observer_id in {
                int(value) for value in signals.get("remote_audience_ids", [])
            }
            if presence != "local" and not explicitly_remote:
                continue
            fact_modalities = []
            if signals.get("visual"):
                fact_modalities.append("visual")
            if signals.get("audible"):
                fact_modalities.append("auditory")
            if not fact_modalities:
                continue
            actor_id = fact.actor_id
            if actor_id is not None:
                identified.add(actor_id)
            identified.update(fact.target_ids)
            modalities.update(fact_modalities)
            visible_facts.append(
                ObservationFact(
                    fact_id=fact.fact_id,
                    kind=fact.kind,
                    modalities=tuple(fact_modalities),
                    actor_id=actor_id,
                    target_ids=fact.target_ids,
                    located=True,
                    understood=True,
                    payload=dict(fact.payload),
                )
            )
        if not visible_facts:
            redactions.append("no_authorized_signal")
        return ObservationView(
            observer_id=observer_id,
            beat_id=beat.id,
            facts=tuple(visible_facts),
            modalities=tuple(sorted(modalities)),
            identified_entities=tuple(sorted(identified)),
            redactions=tuple(redactions),
            context={"scope_id": scene.scope_object_id},
        )


def get_scene_policy(scene_kind):
    return _load_policy(
        mapping_name="LLMAGENT_SCENE_POLICIES",
        scene_kind=scene_kind,
        default=DefaultScenePolicy,
        expected=ScenePolicy,
    )


def get_perception_policy(scene_kind):
    return _load_policy(
        mapping_name="LLMAGENT_PERCEPTION_POLICIES",
        scene_kind=scene_kind,
        default=DefaultPerceptionPolicy,
        expected=PerceptionPolicy,
    )


def _load_policy(*, mapping_name, scene_kind, default, expected):
    mapping = dict(getattr(settings, mapping_name, {}) or {})
    value = mapping.get(str(scene_kind), mapping.get("*", default))
    if isinstance(value, str):
        value = import_string(value)
    if isinstance(value, type):
        value = value()
    if not isinstance(value, expected):
        raise ValueError(
            f"{mapping_name}[{scene_kind!r}] must implement {expected.__name__}."
        )
    return value
