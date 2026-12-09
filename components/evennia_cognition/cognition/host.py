"""Explicit host contract. No default world, clock, rules or implicit permissions."""
from abc import ABC, abstractmethod


class CognitionHost(ABC):
    # Unique evidence namespace. cutoff_tick is an integer in the host's clock.
    evidence_source = ''

    @abstractmethod
    def ensure(self, npc):
        """Return authorized (AgencyProfile, Plan); never silently activate an NPC."""

    @abstractmethod
    def revision(self, npc):
        """Return current authoritative host revision."""

    @abstractmethod
    def entries(self, domain, npc, request):
        """Return authorized cognition.context.Entry objects for the domain."""

    @abstractmethod
    def plan_choices(self, npc):
        """Return intentions with args.template; these do not execute commands."""

    @abstractmethod
    def goal_keys(self, npc):
        """Return current registered Agency goal candidate keys."""

    @abstractmethod
    def evidence(self, npc, *, after, cutoff_tick):
        """Return <=8 committed, observer-visible facts in monotonically increasing id order."""

    @abstractmethod
    def references_visible(self, npc, refs, metadata):
        """Recheck ownership, cutoff, validity and evidence provenance before applying."""

    @abstractmethod
    def store_request(self, npc, request):
        """Return the actor-scoped LLMStore request for memory retrieval."""

    @abstractmethod
    def store_visible(self, row, request):
        """Enforce host scope/knowledge conditions; exclude persona/background duplicates."""

    @abstractmethod
    def memory_visible(self, npc, entry, cutoff_tick):
        """Recursively verify the owned memory's underlying evidence."""

    @abstractmethod
    def validate_background(self, npc, entries):
        """Reject revoked/edited frozen background, including source revision changes."""

    @abstractmethod
    def model_config(self):
        """Return a resolved Stack model configuration with explicit output reserve."""

    @abstractmethod
    def model_client(self):
        """Return the host-selected structured model client."""
