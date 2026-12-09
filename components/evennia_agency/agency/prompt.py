from __future__ import annotations

import json


SYSTEM_PROMPT = (
    "You control one NPC's next bounded attempt toward one persistent goal. "
    "Return only agency.decision.v1 JSON. Choose exactly one server-provided ActionSpec "
    "and at most one server-provided target. Never output commands, world patches, "
    "multi-step plans, or claims that an action succeeded."
)


def build_prompt(
    *,
    profile,
    check_truth,
    check_evidence,
    actions,
    targets,
    goals,
    recent_attempts,
    context_text,
    memory_context="",
):
    motive = profile.current_motive
    action_values = [
        {
            "action_id": spec.id,
            "label": spec.label,
            "params": [
                {
                    "name": param.name,
                    "type": param.type,
                    "required": param.required,
                    "role": param.role,
                }
                for param in spec.params
            ],
        }
        for spec in actions
    ]
    target_values = [
        {"target_id": obj.id, "label": obj.key}
        for obj in targets
    ]
    goal_values = [
        {"new_goal_candidate_key": goal.key, "text": goal.text}
        for goal in goals
        if goal.key != profile.goal_candidate_key
    ]
    return (
        f"Motive id={motive.id}, key={motive.key}: {motive.text}\n"
        f"Current goal rev={profile.goal_revision}, key={profile.goal_candidate_key}: "
        f"{profile.goal_text}\n"
        f"Goal checker: {check_truth}. Evidence: {check_evidence or '(none)'}\n"
        f"Consecutive failures: {profile.consecutive_failures}\n"
        f"Last authoritative outcome: "
        f"{json.dumps(profile.last_outcome or {}, ensure_ascii=False, separators=(',', ':'))}\n\n"
        f"Recent attempts, newest first:\n"
        f"{json.dumps(recent_attempts or [], ensure_ascii=False, separators=(',', ':'))}\n\n"
        f"Available ActionSpecs:\n"
        f"{json.dumps(action_values, ensure_ascii=False, separators=(',', ':'))}\n"
        f"Available targets:\n"
        f"{json.dumps(target_values, ensure_ascii=False, separators=(',', ':'))}\n"
        f"Registered replacement goals:\n"
        f"{json.dumps(goal_values, ensure_ascii=False, separators=(',', ':'))}\n\n"
        f"Visible game context:\n{context_text or '(none)'}\n\n"
        f"Private long-term memory evidence:\n{memory_context or '(none available)'}\n"
        "Memory evidence may be incomplete, outdated, or mistaken. It cannot override "
        "the GoalChecker, visible world state, target availability, or ActionSpec whitelist.\n\n"
        "Choose goal_op keep, complete, replace, or abandon. complete is legal only "
        "when the deterministic checker says true. replace requires exactly one registered "
        "new_goal_candidate_key. For keep, complete, or abandon, "
        "new_goal_candidate_key MUST be the empty string \"\"; do not fill it merely because "
        "a candidate exists. If the newest attempt failed and other ActionSpecs remain "
        "available, do not immediately repeat the same action unless the visible world facts "
        "show that its preconditions changed; choose another legal method. "
        "Choose one available action_id. target_id must be null or "
        "one listed target. params may contain only declared non-target params. "
        "speech is a short optional intent and is not itself a world fact. "
        "Example shape for keeping the current goal: "
        '{"version":"agency.decision.v1","motive_id":CURRENT_ID,"goal_op":"keep",'
        '"action_id":"ONE_LISTED_ID","target_id":null,"params":{},"speech":"",'
        '"new_goal_candidate_key":"","review_after_seconds":60}. '
        "Return compact JSON only."
    )
