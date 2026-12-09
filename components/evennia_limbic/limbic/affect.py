"""Host-owned affect episodes with lazy tick decay and bounded influence."""

import copy
from collections.abc import Mapping

from .contracts import LimbicError
from .evaluator import scaled


def _feature_rules(rules):
    if not isinstance(rules, Mapping):
        raise LimbicError("rules must be a mapping")
    features = rules.get("features")
    if not isinstance(features, Mapping):
        raise LimbicError("features rules are required")
    return features


def _affect_rules(rules):
    if not isinstance(rules, Mapping):
        raise LimbicError("rules must be a mapping")
    affect = rules.get("affect")
    if not isinstance(affect, Mapping):
        raise LimbicError("affect rules are required")
    emotions = affect.get("emotions")
    if not isinstance(emotions, Mapping):
        raise LimbicError("affect emotions are required")
    return affect


def validate_preferences(preferences, rules):
    features = _feature_rules(rules)
    if not isinstance(preferences, (list, tuple)) or len(preferences) > 3:
        raise LimbicError("at most three sourced preferences may be configured")
    categories = set()
    for item in preferences:
        if (not isinstance(item, dict) or item.get("feature") not in features
                or type(item.get("value")) is not int or not -100 <= item["value"] <= 100
                or not isinstance(item.get("source"), dict) or not item["source"].get("ref")):
            raise LimbicError("preference needs a valid feature, value, and source")
        category = features[item["feature"]]["category"]
        if category in categories:
            raise LimbicError("preferences from one category cannot stack")
        categories.add(category)


def affect_state(profile, rules):
    affect = _affect_rules(rules)
    if not isinstance(profile, dict):
        raise LimbicError("profile is invalid")
    state = profile.get("affect", {"schema": 1, "episodes": []})
    if not isinstance(state, dict) or state.get("schema") != 1:
        raise LimbicError("affect state schema is invalid")
    episodes = state.get("episodes")
    if not isinstance(episodes, list) or len(episodes) > affect["max_episodes"]:
        raise LimbicError("affect episode count is invalid")
    seen = set()
    emotions = affect["emotions"]
    for episode in episodes:
        if (not isinstance(episode, dict) or not isinstance(episode.get("id"), str)
                or not episode["id"] or episode["id"] in seen
                or episode.get("kind") not in emotions
                or type(episode.get("intensity")) is not int or not 0 <= episode["intensity"] <= 100
                or type(episode.get("tick")) is not int or episode["tick"] < 0
                or (episode.get("target") is not None and not isinstance(episode["target"], str))
                or not isinstance(episode.get("source"), dict) or not episode["source"].get("ref")):
            raise LimbicError("affect episode needs a unique id, valid intensity, tick, and source")
        seen.add(episode["id"])
    sequence = state.get("sequence", 0)
    if type(sequence) is not int or sequence < 0:
        raise LimbicError("affect sequence is invalid")
    return state


def effective_episodes(profile, target, tick, rules):
    affect = _affect_rules(rules)
    if type(tick) is not int or tick < 0:
        raise LimbicError("affect read tick is invalid")
    result = []
    for episode in affect_state(profile, rules)["episodes"]:
        if episode["tick"] > tick or episode["target"] not in (None, target):
            continue
        decay = affect["emotions"][episode["kind"]]["decay_per_tick"]
        intensity = max(0, episode["intensity"] - (tick - episode["tick"]) * decay)
        if intensity:
            result.append({**episode, "intensity": intensity})
    return result


def intensity_level(intensity, rules):
    if type(intensity) is not int or not 0 <= intensity <= 100:
        raise LimbicError("affect intensity must be an integer from zero to one hundred")
    return sum(intensity >= threshold for threshold in _affect_rules(rules)["thresholds"])


def decision_affect(profile, target, tick, rules):
    affect = _affect_rules(rules)
    strongest = {}
    for episode in effective_episodes(profile, target, tick, rules):
        strongest[episode["kind"]] = max(strongest.get(episode["kind"], 0), episode["intensity"])
    value = sum(scaled(affect["emotions"][kind]["decision_weight"], intensity)
                for kind, intensity in strongest.items())
    cap = affect["decision_cap"]
    return max(-cap, min(cap, value))


def add_episode(profile, *, episode_id, kind, intensity, target, tick, source, rules):
    """Record a host-authored or domain-confirmed occurrence idempotently."""
    state = copy.deepcopy(affect_state(profile, rules))
    episode = {"id": episode_id, "kind": kind, "intensity": intensity, "target": target,
               "tick": tick, "source": copy.deepcopy(source)}
    existing = next((row for row in state["episodes"] if row["id"] == episode_id), None)
    if existing is not None:
        if existing != episode:
            raise LimbicError("the same affect evidence cannot be rewritten")
        return False
    state["episodes"].append(episode)
    state["episodes"] = state["episodes"][-_affect_rules(rules)["max_episodes"]:]
    affect_state({"affect": state}, rules)
    profile["affect"] = state
    return True
