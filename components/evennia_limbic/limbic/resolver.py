"""Explicit random input makes retry and preview behavior testable."""

import math
from collections.abc import Mapping

from .contracts import LimbicError, Resolution


def require_random(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 1:
        raise LimbicError("ambiguous resolution requires a valid persisted random value")


def _policy_value(policy, key):
    if not isinstance(policy, Mapping):
        raise LimbicError("policy must be a mapping")
    try:
        return policy[key]
    except KeyError:
        raise LimbicError(f"policy is missing {key}") from None


def _thresholds(policy):
    lower = _policy_value(policy, "lower")
    upper = _policy_value(policy, "upper")
    temperature = _policy_value(policy, "temperature")
    if (type(lower) is not int or type(upper) is not int or type(temperature) is not int
            or lower >= upper or temperature <= 0):
        raise LimbicError("policy thresholds or temperature are invalid")
    return lower, upper, temperature


def resolve_binary(evaluation, policy, random_value=None):
    lower, upper, _ = _thresholds(policy)
    if evaluation.score <= lower:
        return Resolution("reject", evaluation.key, 0.0)
    if evaluation.score >= upper:
        return Resolution("accept", evaluation.key, 1.0)
    probability = (evaluation.score - lower) / (upper - lower)
    require_random(random_value)
    return Resolution("accept" if random_value < probability else "reject", evaluation.key, probability)


def select_one(evaluations, policy, random_value=None):
    lower, upper, temperature = _thresholds(policy)
    unique = {}
    for evaluation in evaluations:
        if evaluation.key in unique and unique[evaluation.key] != evaluation:
            raise LimbicError("the same candidate has conflicting evaluations")
        unique[evaluation.key] = evaluation
    eligible = sorted((e for e in unique.values() if e.score > lower), key=lambda e: e.key)
    if not eligible:
        return Resolution("unavailable", None)
    best = max(e.score for e in eligible)
    if best >= upper:
        eligible = [e for e in eligible if e.score == best]
        if len(eligible) == 1:
            return Resolution("selected", eligible[0].key)
        weights = [1.0] * len(eligible)
    elif len(eligible) == 1:
        return Resolution("selected", eligible[0].key)
    else:
        weights = [math.exp((e.score - best) / temperature) for e in eligible]
    require_random(random_value)
    point = random_value * sum(weights)
    cumulative = 0.0
    for evaluation, weight in zip(eligible, weights):
        cumulative += weight
        if point < cumulative:
            return Resolution("selected", evaluation.key)
    return Resolution("selected", eligible[-1].key)
