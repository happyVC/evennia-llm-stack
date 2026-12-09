# evennia-cognition

Optional evidence-backed planning, consolidation and reflection for Evennia hosts.
Reuses Stack Agency, LLMStore and persistent model task records. Adds only a versioned
Plan model. No game content, own world clock, automatic heartbeat or command execution.

Install through Stack with `--with-cognition --migrate --check`, implement
`cognition.host.CognitionHost`, then explicitly configure `COGNITION_HOST_ADAPTER`
and `COGNITION_ENABLED=True`. The host drives `service.enqueue`, `service.recover`
and the serial `scheduler.pump`; defaults keep the feature disabled.

The local cognition memory workflow is an explicit alternative integration;
it never activates as a fallback when Hindsight is unavailable.

See [host integration](../../docs/HOST_RUNTIME_V0.8.md) and
[upgrade notes](../../docs/UPDATE_V0.8.0.zh-CN.md).
