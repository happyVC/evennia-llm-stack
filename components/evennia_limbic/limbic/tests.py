import copy
import unittest

from .affect import add_episode, effective_episodes
from .contracts import Candidate, Evaluation, LimbicError
from .evaluator import evaluate
from .registry import validate_rules, validate_traits
from .resolver import resolve_binary, select_one


def neutral_rules():
    return {
        "trait_count": 3,
        "features": {
            "feature.alpha": {"label": "Alpha", "category": "shared"},
            "feature.beta": {"label": "Beta", "category": "shared"},
            "feature.risk": {"label": "Risk", "category": "risk"},
        },
        "traits": {
            "trait.one": {"label": "One", "weights": {"feature.alpha": 40}, "excludes": []},
            "trait.two": {"label": "Two", "weights": {"feature.alpha": 40}, "excludes": ["trait.three"]},
            "trait.three": {"label": "Three", "weights": {"feature.alpha": 40}, "excludes": ["trait.two"]},
            "trait.four": {"label": "Four", "weights": {"feature.risk": -20}, "excludes": []},
        },
        "policies": {
            "choice": {
                "base": 0,
                "lower": -10,
                "upper": 10,
                "temperature": 5,
                "caps": {
                    "personality": 10,
                    "preference": 10,
                    "relationship": 10,
                    "affect": 10,
                    "goal": 10,
                    "cost": 10,
                },
                "features": ["feature.alpha", "feature.beta", "feature.risk"],
                "relationships": {"fellowship": 10},
            },
        },
        "affect": {
            "schema": 1,
            "thresholds": [20, 50, 80],
            "max_episodes": 8,
            "decision_cap": 10,
            "relationship_scale": 2,
            "emotions": {
                "positive": {"decay_per_tick": 7, "decision_weight": 8},
                "negative": {"decay_per_tick": 11, "decision_weight": -8},
            },
        },
    }


class LimbicTests(unittest.TestCase):
    def setUp(self):
        self.rules = neutral_rules()
        validate_rules(self.rules)

    def profile(self):
        return {"affect": {"schema": 1, "episodes": []}}

    def source(self, ref):
        return {"kind": "test", "ref": ref}

    def test_scoring_caps_contributions(self):
        candidate = Candidate(
            "cap",
            features=(("feature.alpha", 100), ("feature.risk", 100)),
            relationships=(("fellowship", 100),),
        )
        result = evaluate(candidate, ("trait.one", "trait.two", "trait.four"), "choice", self.rules)
        personality = sum(term.value for term in result.contributions if term.category == "personality")
        self.assertGreater(personality, self.rules["policies"]["choice"]["caps"]["personality"])
        self.assertLessEqual(result.score, 100)

    def test_aliases_in_one_category_do_not_stack(self):
        candidate = Candidate("alias", features=(("feature.alpha", 40), ("feature.beta", 100)))
        result = evaluate(candidate, ("trait.one", "trait.two", "trait.four"), "choice", self.rules)
        terms = [term for term in result.contributions if term.category == "personality"]
        self.assertEqual(len(terms), 0)

        candidate = Candidate("alias", features=(("feature.alpha", 100), ("feature.beta", 40)))
        result = evaluate(candidate, ("trait.one", "trait.two", "trait.four"), "choice", self.rules)
        terms = [term for term in result.contributions if term.category == "personality"]
        self.assertEqual(len(terms), 2)

    def test_mutually_exclusive_traits_are_rejected(self):
        with self.assertRaises(LimbicError):
            validate_traits(("trait.one", "trait.two", "trait.three"), self.rules)

    def test_binary_thresholds_and_retry_reuse_the_same_random_value(self):
        policy = self.rules["policies"]["choice"]
        low = resolve_binary(Evaluation("x", 0, ()), policy, random_value=0.49)
        high = resolve_binary(Evaluation("x", 0, ()), policy, random_value=0.5)
        self.assertEqual(low.probability, 0.5)
        self.assertEqual(low.outcome, "accept")
        self.assertEqual(high.outcome, "reject")
        self.assertEqual(low, resolve_binary(Evaluation("x", 0, ()), policy, random_value=0.49))

    def test_selection_is_stable_after_sorting_candidates(self):
        policy = self.rules["policies"]["choice"]
        ordered = (Evaluation("b", 1, ()), Evaluation("a", 1, ()))
        reversed_order = tuple(reversed(ordered))
        self.assertEqual(select_one(ordered, policy, 0.4), select_one(reversed_order, policy, 0.4))

    def test_affect_decays_by_tick_and_isolated_by_target(self):
        profile = self.profile()
        add_episode(profile, episode_id="target-a", kind="positive", intensity=80,
                    target="a", tick=0, source=self.source("a"), rules=self.rules)
        add_episode(profile, episode_id="target-b", kind="positive", intensity=80,
                    target="b", tick=0, source=self.source("b"), rules=self.rules)
        self.assertEqual(effective_episodes(profile, "a", 2, self.rules)[0]["intensity"], 66)
        self.assertEqual(effective_episodes(profile, "c", 2, self.rules), [])
        self.assertEqual(profile["affect"]["episodes"][0]["intensity"], 80)

    def test_duplicate_episode_is_idempotent_and_cannot_rewrite(self):
        profile = self.profile()
        kwargs = dict(episode_id="stable", kind="positive", intensity=60, target="a", tick=1,
                      source=self.source("stable"), rules=self.rules)
        self.assertTrue(add_episode(profile, **kwargs))
        stored = copy.deepcopy(profile)
        self.assertFalse(add_episode(profile, **kwargs))
        self.assertEqual(profile, stored)
        with self.assertRaises(LimbicError):
            add_episode(profile, **{**kwargs, "intensity": 61})
        self.assertEqual(profile, stored)

    def test_custom_relationship_keys_are_used_in_reasons(self):
        result = evaluate(
            Candidate("relation", relationships=(("fellowship", 50),)),
            ("trait.one", "trait.two", "trait.four"), "choice", self.rules,
        )
        relation = next(term for term in result.contributions if term.category == "relationship")
        self.assertEqual(relation.reason, "fellowship")

    def test_missing_rules_fail_with_limbic_error(self):
        with self.assertRaises(LimbicError):
            validate_rules({})
        with self.assertRaises(LimbicError):
            evaluate(Candidate("missing"), ("a", "b", "c"), "choice", {})


if __name__ == "__main__":
    unittest.main()
