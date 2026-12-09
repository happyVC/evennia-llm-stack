"""Bounded, non-blocking dispatch for LLMNPC completion requests."""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
from typing import Any, Callable
from uuid import uuid4

from django.conf import settings
from twisted.internet import defer, reactor, task

from .dispatch.types import ParallelGroupConfig


class LLMAgentDispatchError(RuntimeError):
    """Base error for admission-control failures."""


class LLMAgentBusyError(LLMAgentDispatchError):
    """Raised when an NPC already owns an unfinished request."""


class LLMAgentQueueFullError(LLMAgentDispatchError):
    """Raised when the global waiting queue has reached its limit."""


class LLMAgentQueueTimeoutError(LLMAgentDispatchError):
    """Raised when a request waits too long to reach the provider."""


@dataclass(slots=True)
class _QueuedJob:
    request_id: str
    npc_id: int
    factory: Callable[[], Any]
    deferred: defer.Deferred
    submitted_at: float
    priority: int = 100
    kind: str = "rp"
    purpose: str = ""
    work_class: str = ""
    parallel_group: str = "default"
    provider_key: str = "default"
    deadline_at: float | None = None
    queue_call: Any = None
    execution: defer.Deferred | None = None
    started: bool = False
    finished: bool = False


class LLMAgentDispatcher:
    """One coordinator with logical pools, ActorLease and provider capacity."""

    def __init__(
        self,
        *,
        max_in_flight: int | None = None,
        max_queue: int | None = None,
        queue_timeout: float | None = None,
        parallel_groups: dict | None = None,
        provider_capacities: dict | None = None,
        work_class_routes: dict | None = None,
        reserved_interactive: int | None = None,
        aging_step_seconds: float | None = None,
        aging_cap: float | None = None,
        clock=None,
    ):
        self.reactor = clock or reactor
        self.max_in_flight = max(1, int(max_in_flight or getattr(settings, "LLMAGENT_MAX_IN_FLIGHT", 4)))
        self.max_queue = max(0, int(max_queue if max_queue is not None else getattr(settings, "LLMAGENT_MAX_QUEUE", 12)))
        self.queue_timeout = max(
            0.0,
            float(queue_timeout if queue_timeout is not None else getattr(settings, "LLMAGENT_QUEUE_TIMEOUT", 8)),
        )
        self.parallel_groups = self._load_parallel_groups(parallel_groups)
        self.provider_capacities = self._load_provider_capacities(provider_capacities)
        self.work_class_routes = dict(
            work_class_routes
            if work_class_routes is not None
            else getattr(settings, "LLMAGENT_WORK_CLASS_ROUTES", {}) or {}
        )
        self.reserved_interactive = max(
            0,
            min(
                self.max_in_flight,
                int(
                    reserved_interactive
                    if reserved_interactive is not None
                    else getattr(settings, "LLMAGENT_RESERVED_INTERACTIVE", 1)
                ),
            ),
        )
        self.aging_step_seconds = max(
            0.001,
            float(
                aging_step_seconds
                if aging_step_seconds is not None
                else getattr(settings, "LLMAGENT_AGING_STEP_SECONDS", 10)
            ),
        )
        self.aging_cap = max(
            0.0,
            float(aging_cap if aging_cap is not None else getattr(settings, "LLMAGENT_AGING_CAP", 25)),
        )
        self._queues: dict[str, list[_QueuedJob]] = {
            key: [] for key in self.parallel_groups
        }
        self._active_npc_ids: set[int] = set()
        self._running = 0
        self._running_by_pool: dict[str, int] = {}
        self._running_by_provider: dict[str, int] = {}
        self._completed = 0
        self._rejected_busy = 0
        self._rejected_full = 0
        self._expired = 0
        self._deadline_missed = 0

    def submit(
        self,
        *,
        npc_id: int,
        factory: Callable[[], Any],
        priority: int = 100,
        kind: str = "rp",
        purpose: str = "",
        work_class: str = "",
        parallel_group: str = "",
        provider_key: str = "default",
        deadline_seconds: float | None = None,
    ) -> defer.Deferred:
        """Reserve one NPC and submit a Deferred-producing provider task."""

        npc_id = int(npc_id)
        if npc_id in self._active_npc_ids:
            self._rejected_busy += 1
            raise LLMAgentBusyError("This NPC is already considering another request.")
        group = self._route_group(
            purpose=str(purpose or ""),
            work_class=str(work_class or ""),
            parallel_group=str(parallel_group or ""),
        )
        config = self._group_config(group)
        queue = self._queues.setdefault(group, [])
        if (self._running >= self.max_in_flight or not self._can_start_group(group, provider_key)) and (
            self._queued_count() >= self.max_queue or len(queue) >= config.max_queue
        ):
            self._rejected_full += 1
            raise LLMAgentQueueFullError("The LLMNPC request queue is full.")

        job = _QueuedJob(
            request_id=uuid4().hex,
            npc_id=npc_id,
            factory=factory,
            deferred=defer.Deferred(),
            submitted_at=self._now(),
            priority=int(priority),
            kind=str(kind or "rp"),
            purpose=str(purpose or ""),
            work_class=str(work_class or ""),
            parallel_group=group,
            provider_key=str(provider_key or "default"),
            deadline_at=(self._now() + max(0.0, float(deadline_seconds))) if deadline_seconds is not None else None,
        )
        job.deferred.request_id = job.request_id
        job.deferred.addErrback(self._consume_cancelled_error, job)
        self._active_npc_ids.add(npc_id)
        if self._can_start(job):
            self._start(job)
        else:
            queue.append(job)
            timeout = config.queue_timeout
            if job.deadline_at is not None:
                timeout = min(timeout, max(0.0, job.deadline_at - self._now())) if timeout else max(
                    0.0, job.deadline_at - self._now()
                )
            if timeout:
                job.queue_call = task.deferLater(self.reactor, timeout, self._expire, job)
                job.queue_call.addErrback(self._suppress_timer_cancel)
        return job.deferred

    def snapshot(self) -> dict[str, Any]:
        """Return safe operational counters for status commands and logs."""

        return {
            "max_in_flight": self.max_in_flight,
            "max_queue": self.max_queue,
            "queue_timeout": self.queue_timeout,
            "in_flight": self._running,
            "queued": self._queued_count(),
            "busy_npcs": len(self._active_npc_ids),
            "completed": self._completed,
            "rejected_busy": self._rejected_busy,
            "rejected_full": self._rejected_full,
            "expired": self._expired,
            "deadline_missed": self._deadline_missed,
            "pools": {
                key: {
                    "running": self._running_by_pool.get(key, 0),
                    "queued": len(self._queues.get(key, [])),
                    "max_in_flight": config.max_in_flight,
                    "max_queue": config.max_queue,
                    "queue_timeout": config.queue_timeout,
                    "oldest_wait": self._oldest_wait(key),
                }
                for key, config in self.parallel_groups.items()
            },
            "providers": {
                key: {
                    "running": self._running_by_provider.get(key, 0),
                    "capacity": capacity,
                }
                for key, capacity in self.provider_capacities.items()
            },
        }

    def is_npc_busy(self, npc_id: int) -> bool:
        return int(npc_id) in self._active_npc_ids

    def _start(self, job: _QueuedJob) -> None:
        if job.finished:
            return
        job.started = True
        self._running += 1
        self._running_by_pool[job.parallel_group] = self._running_by_pool.get(job.parallel_group, 0) + 1
        self._running_by_provider[job.provider_key] = self._running_by_provider.get(job.provider_key, 0) + 1
        if job.queue_call and not job.queue_call.called:
            job.queue_call.cancel()
        job.queue_call = None

        job.execution = defer.maybeDeferred(job.factory)
        job.execution.addCallbacks(
            lambda value: self._settle(job, value, failed=False),
            lambda failure: self._settle(job, failure, failed=True),
        )

    def _settle(self, job: _QueuedJob, value, *, failed: bool):
        if job.finished:
            return value
        job.finished = True
        self._running = max(0, self._running - 1)
        self._running_by_pool[job.parallel_group] = max(
            0, self._running_by_pool.get(job.parallel_group, 0) - 1
        )
        self._running_by_provider[job.provider_key] = max(
            0, self._running_by_provider.get(job.provider_key, 0) - 1
        )
        self._active_npc_ids.discard(job.npc_id)
        self._completed += 1
        if job.deadline_at is not None and self._now() > job.deadline_at:
            self._deadline_missed += 1
        if not job.deferred.called:
            if failed:
                job.deferred.errback(value)
            else:
                job.deferred.callback(value)
        self._pump()
        # The public job Deferred already receives the original Failure. The
        # execution Deferred's errback must consume it to avoid a duplicate
        # "Unhandled error in Deferred" log entry.
        return None if failed else value

    def _expire(self, job: _QueuedJob) -> None:
        if job.finished or job.started:
            return
        try:
            self._queues.get(job.parallel_group, []).remove(job)
        except ValueError:
            return
        job.finished = True
        self._active_npc_ids.discard(job.npc_id)
        self._expired += 1
        if job.deadline_at is not None and self._now() >= job.deadline_at:
            self._deadline_missed += 1
        if not job.deferred.called:
            job.deferred.errback(LLMAgentQueueTimeoutError("The LLMNPC request waited too long in the queue."))

    def _pump(self) -> None:
        while self._queued_count() and self._running < self.max_in_flight:
            candidates = [job for queue in self._queues.values() for job in queue if self._can_start(job)]
            if not candidates:
                return
            job = max(candidates, key=self._effective_priority)
            self._queues[job.parallel_group].remove(job)
            self._start(job)

    def _consume_cancelled_error(self, failure, job: _QueuedJob):
        if not failure.check(defer.CancelledError):
            return failure
        if not job.started:
            try:
                self._queues.get(job.parallel_group, []).remove(job)
            except ValueError:
                pass
            job.finished = True
            self._active_npc_ids.discard(job.npc_id)
            if job.queue_call and not job.queue_call.called:
                job.queue_call.cancel()
        elif job.execution and not job.execution.called:
            job.execution.cancel()
        return failure

    def _now(self) -> float:
        seconds = getattr(self.reactor, "seconds", None)
        return float(seconds()) if callable(seconds) else monotonic()

    def _load_parallel_groups(self, configured) -> dict[str, ParallelGroupConfig]:
        raw = configured if configured is not None else getattr(settings, "LLMAGENT_PARALLEL_GROUPS", {}) or {}
        defaults = {
            "default": {"max_in_flight": self.max_in_flight, "max_queue": self.max_queue, "queue_timeout": self.queue_timeout},
            "realtime": {"max_in_flight": min(2, self.max_in_flight), "max_queue": self.max_queue, "queue_timeout": self.queue_timeout},
            "scene": {"max_in_flight": 1, "max_queue": self.max_queue, "queue_timeout": self.queue_timeout},
            "background": {"max_in_flight": 1, "max_queue": self.max_queue, "queue_timeout": max(self.queue_timeout, 30)},
            "maintenance": {"max_in_flight": 1, "max_queue": self.max_queue, "queue_timeout": max(self.queue_timeout, 60)},
        }
        for key, values in dict(raw).items():
            defaults[str(key)] = {**defaults.get(str(key), defaults["default"]), **dict(values or {})}
        return {
            key: ParallelGroupConfig(
                max_in_flight=max(1, int(values.get("max_in_flight", 1))),
                max_queue=max(0, int(values.get("max_queue", self.max_queue))),
                queue_timeout=max(0.0, float(values.get("queue_timeout", self.queue_timeout))),
            )
            for key, values in defaults.items()
        }

    def _load_provider_capacities(self, configured) -> dict[str, int]:
        raw = configured if configured is not None else getattr(settings, "LLMAGENT_PROVIDER_CAPACITY", {}) or {}
        capacities = {str(key): max(1, int(value)) for key, value in dict(raw).items()}
        capacities.setdefault("default", self.max_in_flight)
        return capacities

    def _route_group(self, *, purpose: str, work_class: str, parallel_group: str) -> str:
        if parallel_group:
            return parallel_group
        # Purpose policies may select a group directly or route a semantic work class.
        route = self.work_class_routes.get(work_class) if work_class else None
        if not route and purpose:
            route = self.work_class_routes.get(purpose)
        return str(route or "default")

    def _group_config(self, group: str) -> ParallelGroupConfig:
        if group not in self.parallel_groups:
            self.parallel_groups[group] = self.parallel_groups["default"]
            self._queues.setdefault(group, [])
        return self.parallel_groups[group]

    def _provider_capacity(self, provider_key: str) -> int:
        return self.provider_capacities.get(str(provider_key or "default"), self.provider_capacities["default"])

    def _can_start_group(self, group: str, provider_key: str) -> bool:
        config = self._group_config(group)
        if self._running >= self.max_in_flight:
            return False
        if self._running_by_pool.get(group, 0) >= config.max_in_flight:
            return False
        if self._running_by_provider.get(str(provider_key or "default"), 0) >= self._provider_capacity(provider_key):
            return False
        if group in {"background", "maintenance"} and self.reserved_interactive:
            reserve_line = max(0, self.max_in_flight - self.reserved_interactive)
            foreground_waiting = any(self._queues.get(key) for key in ("realtime", "scene"))
            if foreground_waiting and self._running >= reserve_line:
                return False
        return True

    def _can_start(self, job: _QueuedJob) -> bool:
        return not job.finished and self._can_start_group(job.parallel_group, job.provider_key)

    def _effective_priority(self, job: _QueuedJob):
        waited = max(0.0, self._now() - job.submitted_at)
        aging = min(self.aging_cap, waited / self.aging_step_seconds)
        deadline_boost = 1000.0 if job.deadline_at is not None and job.deadline_at <= self._now() else 0.0
        return (float(job.priority) + aging + deadline_boost, -job.submitted_at)

    def _queued_count(self) -> int:
        return sum(len(queue) for queue in self._queues.values())

    def _oldest_wait(self, group: str) -> float:
        queue = self._queues.get(group, [])
        if not queue:
            return 0.0
        return max(0.0, self._now() - min(job.submitted_at for job in queue))

    @staticmethod
    def _suppress_timer_cancel(failure):
        if failure.check(defer.CancelledError):
            return None
        return failure


_dispatcher: LLMAgentDispatcher | None = None


def get_dispatcher() -> LLMAgentDispatcher:
    """Get the process-local LLMNPC dispatcher."""

    global _dispatcher
    if _dispatcher is None:
        _dispatcher = LLMAgentDispatcher()
    return _dispatcher


def reset_dispatcher_for_tests() -> None:
    """Clear the cached dispatcher for isolated tests."""

    global _dispatcher
    _dispatcher = None
