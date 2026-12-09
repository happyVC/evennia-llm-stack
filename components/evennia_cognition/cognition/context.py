"""Cognitive domains delegate selection to the shared whole-entry runtime."""
from dataclasses import dataclass, field
from llmstore.runtime import (Entry as RuntimeEntry, ContextEngine, ContextError,
                              assemble as assemble_runtime, encode)


@dataclass(frozen=True)
class Entry:
    domain: str
    ref: str
    body: str
    visible_to: tuple[int, ...]
    required: bool = False
    priority: int = 50

    def __post_init__(self):
        if not self.domain or not self.ref or not self.body or len(self.body.encode('utf-8')) > 24000:
            raise ValueError('Context entries require a domain, stable reference and bounded body')

    def serialized(self):
        return {'source': self.ref, 'body': self.body}


@dataclass(frozen=True)
class Request:
    npc_id: int
    state: str
    cutoff_tick: int
    query: str = ''
    choices: tuple = ()
    evidence: tuple = ()
    snapshot: dict = field(default_factory=dict)


# Example manual allocations, configurable by each host. A tick is host-defined.
COMMON = {'persona': 800, 'background': 600, 'self': 1600, 'scene': 1600,
          'goals': 1800, 'memory': 1200}
POLICIES = {'plan': {**COMMON, 'operations': 2600, 'evidence': 3000},
            'reflect': {**COMMON, 'operations': 2600, 'evidence': 5000},
            'consolidate': {'persona': 800, 'evidence': 5000}}


def policies():
    from django.conf import settings
    return getattr(settings, 'COGNITION_POLICIES', POLICIES)


def assemble(request, engines, *, policy=None):
    budgets = dict(policy if policy is not None else policies()[request.state])
    originals = {}
    domains = {}
    for domain in budgets:
        domains[domain] = []
        for entry in engines.collect(domain, request):
            if entry.domain != domain:
                raise ContextError('Engine returned an entry in another information domain')
            # Empty visible_to is DENIED for private cognitive data, never public.
            access = tuple(entry.visible_to) or ('!denied',)
            converted = RuntimeEntry(entry.ref, 'cognition', str(request.npc_id), entry.body,
                                     entry.ref, access=access, score=entry.priority,
                                     tags=('required',) if entry.required else ())
            domains[domain].append(converted)
            originals[(domain, entry.ref)] = entry
    result = assemble_runtime(state=request.state, actor=request.npc_id,
        sources=domains.__getitem__, engines={name: ContextEngine(name) for name in budgets},
        states={request.state: tuple(budgets)}, budgets=budgets,
        capacity=sum(budgets.values()), output_reserve=0, safety=0, wrapper=0)
    return {'state': request.state, 'cutoff_tick': request.cutoff_tick,
            'sections': {name: [originals[(name, e.key)].serialized() for e in selected]
                         for name, selected in result.sections.items()},
            'trace': result.trace}


def model_context(bundle):
    return {key: value for key, value in bundle.items() if key != 'trace'}
