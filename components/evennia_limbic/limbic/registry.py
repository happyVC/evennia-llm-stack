"""Validation for host-authored, database-independent limbic rules."""

from collections.abc import Mapping

from .contracts import LimbicError


_TOP_LEVEL_KEYS = frozenset(("trait_count", "features", "traits", "policies", "affect"))
_POLICY_KEYS = frozenset((
    "base", "lower", "upper", "temperature", "caps", "features", "relationships",
    "default_features",
))
_CAP_KEYS = frozenset(("personality", "preference", "relationship", "affect", "goal", "cost"))
_AFFECT_KEYS = frozenset((
    "schema", "thresholds", "max_episodes", "decision_cap", "relationship_scale", "emotions",
))


def _mapping(value, message):
    if not isinstance(value, Mapping):
        raise LimbicError(message)
    return value


def _text(value, message):
    if type(value) is not str or not value:
        raise LimbicError(message)
    return value


def _int(value, message):
    if type(value) is not int:
        raise LimbicError(message)
    return value


def _sequence(value, message):
    if not isinstance(value, (list, tuple)):
        raise LimbicError(message)
    return value


def _unknown(mapping, allowed, message):
    if set(mapping) - allowed:
        raise LimbicError(message)


def validate_traits(traits, rules):
    """Validate one host-provided trait selection against the host rules."""
    rules = _mapping(rules, "rules must be a mapping")
    trait_defs = _mapping(rules.get("traits"), "traits rules are required")
    trait_count = rules.get("trait_count", 3)
    if type(trait_count) is not int or trait_count <= 0:
        raise LimbicError("trait_count must be a positive integer")
    if (not isinstance(traits, (list, tuple)) or len(traits) != trait_count
            or any(type(key) is not str or not key for key in traits)
            or len(set(traits)) != trait_count):
        raise LimbicError(f"exactly {trait_count} distinct traits are required")
    for key in traits:
        if key not in trait_defs:
            raise LimbicError(f"unknown trait: {key}")
        trait = _mapping(trait_defs[key], "trait definition is invalid")
        excludes = trait.get("excludes", ())
        _sequence(excludes, "trait exclusions must be a sequence")
        if any(type(item) is not str or not item for item in excludes):
            raise LimbicError("trait exclusions must contain non-empty strings")
        if set(excludes) - set(trait_defs):
            raise LimbicError("trait exclusion references an unknown trait")
        if set(excludes) & set(traits):
            raise LimbicError("traits contain a mutually exclusive combination")


def validate_rules(rules):
    """Validate every rule shape consumed by the pure decision and affect code.

    Unknown fields are rejected so a host cannot believe a rule is active when
    the generic component has no implementation for it.
    """
    rules = _mapping(rules, "rules must be a mapping")
    _unknown(rules, _TOP_LEVEL_KEYS, "unknown top-level rule")
    for key in ("features", "traits", "policies", "affect"):
        if key not in rules:
            raise LimbicError(f"missing rule section: {key}")
    if "trait_count" in rules:
        trait_count = _int(rules["trait_count"], "trait_count must be a positive integer")
        if trait_count <= 0:
            raise LimbicError("trait_count must be a positive integer")

    features = _mapping(rules["features"], "features rules are invalid")
    for key, feature in features.items():
        _text(key, "feature keys must be non-empty strings")
        feature = _mapping(feature, "feature definition is invalid")
        _unknown(feature, {"label", "category"}, "unknown feature rule")
        _text(feature.get("category"), "feature category is invalid")
        _text(feature.get("label"), "feature label is invalid")

    traits = _mapping(rules["traits"], "traits rules are invalid")
    for key, trait in traits.items():
        _text(key, "trait keys must be non-empty strings")
        trait = _mapping(trait, "trait definition is invalid")
        _unknown(trait, {"label", "weights", "excludes", "expression"}, "unknown trait rule")
        _text(trait.get("label"), "trait label is invalid")
        weights = _mapping(trait.get("weights"), "trait weights are invalid")
        for feature, weight in weights.items():
            if feature not in features or type(weight) is not int:
                raise LimbicError("trait weights must reference known features with integer weights")
        excludes = trait.get("excludes", ())
        _sequence(excludes, "trait exclusions must be a sequence")
        if any(type(item) is not str or not item for item in excludes):
            raise LimbicError("trait exclusions must contain non-empty strings")
        if set(excludes) - set(traits):
            raise LimbicError("trait exclusion references an unknown trait")
        if "expression" in trait and (type(trait["expression"]) is not str or not trait["expression"]):
            raise LimbicError("trait expression is invalid")

    policies = _mapping(rules["policies"], "policies rules are invalid")
    for policy_key, policy in policies.items():
        _text(policy_key, "policy keys must be non-empty strings")
        policy = _mapping(policy, "policy definition is invalid")
        _unknown(policy, _POLICY_KEYS, "unknown policy rule")
        for key in ("base", "lower", "upper", "temperature"):
            _int(policy.get(key), "policy scores and temperature must be integers")
        if policy["lower"] >= policy["upper"] or policy["temperature"] <= 0:
            raise LimbicError("policy thresholds or temperature are invalid")
        caps = _mapping(policy.get("caps"), "policy contribution caps are invalid")
        if set(caps) != _CAP_KEYS:
            raise LimbicError("policy contribution caps are incomplete or unknown")
        if any(type(value) is not int or value < 0 for value in caps.values()):
            raise LimbicError("policy contribution caps must be non-negative integers")
        allowed_features = _sequence(policy.get("features"), "policy features must be a sequence")
        if any(type(feature) is not str or feature not in features for feature in allowed_features):
            raise LimbicError("policy references an unknown feature")
        relationships = _mapping(policy.get("relationships"), "policy relationships are invalid")
        for relation, weight in relationships.items():
            if type(relation) is not str or not relation or type(weight) is not int:
                raise LimbicError("policy relationship keys must be strings with integer weights")
        if "default_features" in policy:
            defaults = _mapping(policy["default_features"], "policy default features are invalid")
            if any(type(feature) is not str or feature not in allowed_features
                   or type(value) is not int or not 0 <= value <= 100
                   for feature, value in defaults.items()):
                raise LimbicError("policy default features are invalid")

    affect = _mapping(rules["affect"], "affect rules are invalid")
    _unknown(affect, _AFFECT_KEYS, "unknown affect rule")
    if _int(affect.get("schema"), "affect schema must be an integer") != 1:
        raise LimbicError("unsupported affect schema")
    thresholds = _sequence(affect.get("thresholds"), "affect thresholds must be a sequence")
    if (not thresholds or any(type(value) is not int or not 0 < value <= 100 for value in thresholds)
            or any(a >= b for a, b in zip(thresholds, thresholds[1:]))):
        raise LimbicError("affect thresholds are invalid")
    max_episodes = _int(affect.get("max_episodes"), "max_episodes must be a positive integer")
    if max_episodes <= 0:
        raise LimbicError("max_episodes must be a positive integer")
    decision_cap = _int(affect.get("decision_cap"), "decision_cap must be a non-negative integer")
    if decision_cap < 0:
        raise LimbicError("decision_cap must be a non-negative integer")
    if _int(affect.get("relationship_scale"), "relationship_scale must be a positive integer") <= 0:
        raise LimbicError("relationship_scale must be a positive integer")
    emotions = _mapping(affect.get("emotions"), "affect emotions are invalid")
    for kind, emotion in emotions.items():
        _text(kind, "affect emotion keys must be non-empty strings")
        emotion = _mapping(emotion, "affect emotion definition is invalid")
        _unknown(emotion, {"label", "decay_per_tick", "decision_weight", "expression"},
                 "unknown affect emotion rule")
        decay = _int(emotion.get("decay_per_tick"), "decay_per_tick must be a positive integer")
        if decay <= 0:
            raise LimbicError("decay_per_tick must be a positive integer")
        _int(emotion.get("decision_weight"), "decision_weight must be an integer")
        if "label" in emotion:
            _text(emotion["label"], "affect emotion label is invalid")
        if "expression" in emotion:
            expression = _sequence(emotion["expression"], "affect expression must be a sequence")
            if any(type(text) is not str or not text for text in expression):
                raise LimbicError("affect expression must contain non-empty strings")
    return rules
