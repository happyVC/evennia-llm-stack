"""Explainable integer scoring; no ORM, model calls or random state."""

from collections.abc import Mapping

from .contracts import Contribution, Evaluation, LimbicError
from .registry import validate_traits


def clamp(value, cap):
    return max(-cap, min(cap, value))


def scaled(weight, intensity):
    # Round halves away from zero, consistently for positive and negative terms.
    value = weight * intensity
    return (1 if value >= 0 else -1) * ((abs(value) + 50) // 100)


def _evaluation_rules(rules):
    if not isinstance(rules, Mapping):
        raise LimbicError("rules must be a mapping")
    for key in ("features", "traits", "policies"):
        if not isinstance(rules.get(key), Mapping):
            raise LimbicError(f"missing or invalid rule section: {key}")


def evaluate(candidate, traits, policy_key, rules):
    _evaluation_rules(rules)
    validate_traits(traits, rules)
    try:
        policy = rules["policies"][policy_key]
        feature_rules = rules["features"]
        trait_rules = rules["traits"]
    except (KeyError, TypeError):
        raise LimbicError("unknown policy or invalid rules") from None
    if not isinstance(policy, Mapping):
        raise LimbicError("policy definition is invalid")
    if not candidate.key or len(dict(candidate.features)) != len(candidate.features):
        raise LimbicError("candidate identity or features are duplicated")
    if any(key not in policy["features"] or type(v) is not int or not 0 <= v <= 100
           for key, v in candidate.features):
        raise LimbicError("candidate feature is not allowed or has an invalid intensity")
    if len(dict(candidate.relationships)) != len(candidate.relationships) or any(
            key not in policy["relationships"] or type(v) is not int or not -100 <= v <= 100
            for key, v in candidate.relationships):
        raise LimbicError("candidate relationship input is invalid")
    if any(type(v) is not int for v in (candidate.cost, candidate.goal, candidate.affect)) or candidate.cost < 0:
        raise LimbicError("candidate cost or motivation is invalid")
    if len(dict(candidate.preferences)) != len(candidate.preferences) or any(
            key not in feature_rules or type(value) is not int or not -100 <= value <= 100
            for key, value in candidate.preferences):
        raise LimbicError("candidate preference is invalid")
    terms = [Contribution("base", policy_key, policy["base"], "base policy value")]
    # Semantic categories absorb aliases before scoring; strongest evidence wins.
    features = {}
    for key, intensity in sorted(candidate.features):
        category = feature_rules[key]["category"]
        if category not in features or intensity > features[category][1]:
            features[category] = (key, intensity)
    for trait_key in traits:
        trait = trait_rules[trait_key]
        for key, intensity in features.values():
            weight = trait["weights"].get(key, 0)
            if weight and intensity:
                terms.append(Contribution("personality", f"{trait_key}:{key}", scaled(weight, intensity),
                                          f"{trait['label']} and {feature_rules[key]['label']}"))
    preferences = dict(candidate.preferences)
    for key, intensity in features.values():
        category = feature_rules[key]["category"]
        matches = [(feature, value) for feature, value in preferences.items()
                   if feature_rules[feature]["category"] == category]
        if len(matches) > 1:
            raise LimbicError("preferences from one category cannot stack")
        if matches:
            feature, value = matches[0]
            terms.append(Contribution("preference", feature, scaled(value, intensity),
                                      "existing preference for " + feature_rules[feature]["label"]))
    for key, value in candidate.relationships:
        weight = policy["relationships"][key]
        if weight and value:
            terms.append(Contribution("relationship", key, scaled(weight, value), key))
    for category, value in (("affect", candidate.affect), ("goal", candidate.goal), ("cost", -candidate.cost)):
        if value:
            terms.append(Contribution(category, category, value,
                                      {"affect": "current affect", "goal": "current goal",
                                       "cost": "actual cost"}[category]))
    total = policy["base"]
    for category, cap in policy["caps"].items():
        total += clamp(sum(t.value for t in terms if t.category == category), cap)
    return Evaluation(candidate.key, clamp(total, 100), tuple(terms))
