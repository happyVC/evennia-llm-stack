"""FIFO admission for asynchronous generation on one Twisted reactor.

An active slot belongs to its transport until the transport terminates, even
when its caller cancels the returned Deferred.
"""
from collections import deque
from contextvars import copy_context
from time import time

from twisted.internet.defer import Deferred, maybeDeferred


class GenerationQueue:
    def __init__(self, limit=1):
        self._pending = deque()
        self._active = {}
        self._draining = False
        self.resize(limit)

    @property
    def active(self):
        """Snapshot of (opaque owner, Unix start time) for physical requests."""
        return tuple(self._active.values())

    def resize(self, limit):
        if type(limit) is not int or limit < 1:
            raise ValueError("Generation concurrency must be a positive integer")
        self.limit = limit
        self._drain()

    def submit(self, start, *, owner=None):
        def cancel(result):
            if result not in self._active:
                self._pending.remove(entry)

        result = Deferred(cancel)
        entry = (result, copy_context(), start, owner)
        self._pending.append(entry)
        self._drain()
        return result

    def _drain(self):
        if self._draining:
            return
        self._draining = True
        try:
            while self._pending and len(self._active) < self.limit:
                result, context, start, owner = self._pending.popleft()
                self._active[result] = (owner, time())
                context.run(maybeDeferred, start).addBoth(self._finished, result)
        finally:
            self._draining = False

    def _finished(self, outcome, result):
        del self._active[result]
        if not result.called:
            result.callback(outcome)
        self._drain()
