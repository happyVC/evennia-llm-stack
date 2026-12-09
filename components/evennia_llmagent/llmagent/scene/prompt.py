from __future__ import annotations

import json


PROPOSAL_SYSTEM = (
    "You control exactly one NPC for one Scene Beat. You receive only that NPC's "
    "authorized Observation View. Never infer hidden members, canonical facts, or "
    "other observers' receipts. Return only scene.proposal.v1 JSON. Speech and one "
    "bounded action may occur together."
)

RENDER_SYSTEM = (
    "Render one already-authorized Observation View as concise second-person game "
    "text. Use only the supplied projected facts. Do not infer hidden actors, omitted "
    "facts, canonical state, or other audiences. Return narration text only."
)


def build_proposal_prompt(
    *,
    actor,
    observation_view,
    action_specs,
    targets,
    policy_context="",
):
    actions = [
        {
            "action_id": spec.id,
            "label": spec.label,
            "params": [
                {
                    "name": param.name,
                    "type": param.type,
                    "role": param.role,
                    "required": param.required,
                }
                for param in spec.params
                if param.role != "target"
            ],
        }
        for spec in action_specs
    ]
    target_values = [
        {"target_id": value.id, "name": value.key}
        for value in targets
    ]
    return (
        f"Actor: #{actor.id} {actor.key}\n"
        "Authorized Observation View:\n"
        f"{json.dumps(observation_view, ensure_ascii=False, sort_keys=True)}\n\n"
        "Available actions:\n"
        f"{json.dumps(actions, ensure_ascii=False, sort_keys=True)}\n"
        "Available targets:\n"
        f"{json.dumps(target_values, ensure_ascii=False, sort_keys=True)}\n"
        f"Host rules:\n{policy_context or '(none)'}\n\n"
        "Return exactly one object with version, speech, action_id, target_ids, and "
        "params. Use an empty action_id, empty target_ids, and empty params for "
        "speech-only input. Do not mention or react to anything absent from the "
        "Authorized Observation View."
    )


def build_render_prompt(observation_view):
    return (
        "Authorized Observation View:\n"
        f"{json.dumps(observation_view, ensure_ascii=False, sort_keys=True)}\n\n"
        "Render only these observations. If the view has no facts, state only that "
        "nothing new was perceived."
    )
