# Release Notes

## v0.9.1-rc.1

- Hosts can opt out of HTTP connection reuse for individual OpenAI-compatible base URLs with the Django setting `LLMAGENT_HTTP_CLOSE_BASE_URLS`. This helps with servers that disconnect between consecutive requests. Other URLs keep the existing connection pool.
- The built-in transport sends each matching request over a nonpersistent connection. Injected agents retain their transport policy. The change adds no retries and preserves request bodies, timeouts, output contracts and queue limits.
- Stack and LLMAgent use Python package version `0.9.1rc1`. No database migrations are required.

## v0.9.0

- Hosts can share a FIFO generation queue across model requests, change its capacity, and cancel waiting callers. In-flight transport retains its slot until it actually ends.
- Stack and LLMAgent use version 0.9.0. This change adds no database migrations. Hosts that already own a Django app named `cognition` must keep that app first on their game import path.
- The Stack source and component wheels ship the MIT license for happyVC-owned code. Third-party dependencies retain their own terms.

## v0.8.0 - 2026-10-11

**Composable context and host-driven cognition.** This release contains reusable
plugin mechanisms only; it does not distribute or depend on a gameplay project.

- Added whole-entry context domains, required bindings, explicit per-domain budgets,
  observer access, version checks, frozen snapshots, continuous conversation history,
  conflict-aware deduplication and complete-message validation in `llmstore.runtime`.
- Added side-effect-free, fail-closed LLMStore reads in `llmstore.runtime_store`.
- Added opt-in strict model transport and separate action-proposal / reply-string
  contracts in `llmagent.host_runtime`. No direct command execution or world writes.
- Added `evennia-cognition 0.1.0`: host-adapted plan, consolidate and reflect tasks,
  versioned Plan, evidence provenance, private memories, stale-result checks,
  idempotent replay and restart recovery. Reuses existing Agency and memory records.
- Isolated cognition-owned tasks from the existing memory scheduler and finalizer.
- Added `evennia-limbic 0.1.0`: explicit host rules, bounded score contributions,
  stable choice resolution, preferences and tick-based affect decay; no bundled lore.
- Added bounded process-local submission diagnostics, including the actual suffix
  and selected context. No model credentials are copied into diagnostic records.
- Added explicit installer `--with-cognition`; the feature remains disabled until
  the host configures its adapter. The only new migration creates `cognition.Plan`.
- Updated Stack/LLMAgent to 0.8.0 and LLMStore to 0.4.0. Other component versions
  remain unchanged. Existing Blueprint, Agency, conversations and Hindsight remain
  supported; this is not an automatic migration or an offline Hindsight fallback.

See [中文更新和迁移说明](docs/UPDATE_V0.8.0.zh-CN.md)
and [host integration](docs/HOST_RUNTIME_V0.8.md).

## Earlier versions

| Version | Main addition |
| --- | --- |
| v0.7.0 | Long-term memory integration and isolation across world timelines. [Upgrade guide](docs/UPDATE_V0.7.0.zh-CN.md) |
| v0.6.0 | Scene proposals, observer-specific views and authoritative receipts. [Upgrade guide](docs/UPDATE_V0.6.0.zh-CN.md) |
| v0.5.0 | Persistent NPC motives, goals and host-defined action execution. [Upgrade guide](docs/UPDATE_V0.5.0.zh-CN.md) |
| v0.4.4 | Database-backed model routing by purpose and NPC. [Registry guide](docs/MODEL_REGISTRY_ARCHITECTURE.zh-CN.md) |
| v0.4.3 | Persistent conversations and typed action execution. [Conversation guide](docs/CONVERSATION_ARCHITECTURE.zh-CN.md) |
