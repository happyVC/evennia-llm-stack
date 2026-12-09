# LLM Stack 强制用途注册表架构

> 当前基线：v0.7 Edge Memory

## 唯一运行路径

所有模型调用必须先解析一个 purpose。一个可执行 purpose 必须同时存在：

- `LLMTaskRoute`：选择全局 Preset；
- `LLMPurposePolicy`：选择温度、输出上限、并行组、优先级与 deadline；
- 可选 `LLMProfileRouteOverride`：只为某个角色替换该 purpose 的 Preset；
- 启用的 `LLMModelPreset` 与 `LLMProviderEndpoint`。

任一必需记录缺失或关闭，调用立即失败。运行期不会从 NPC Profile、全局 provider
settings 或调用器默认值构造模型请求。

## 参数顺序

```text
Endpoint + Preset
  -> TaskRoute parameters
  -> ProfileRouteOverride parameters
  -> PurposePolicy.temperature / max_tokens
  -> ResolvedLLMConfig
```

PurposePolicy 中非空的 `temperature` 与 `max_tokens` 是最终值，不存在调用器硬编码
上限。若字段为 `none`，最终值来自选中的 Preset。`provider_options` 禁止包含这些
规范字段，防止请求体反向覆盖。

调度只使用同一 PurposePolicy 的 `work_class`、`parallel_group`、`priority`、
`queue_deadline_seconds` 和 `total_deadline_seconds`。至少要声明 work class 或并行组，
并且 priority 与总 deadline 必须存在。

## 内置用途

```text
npc.decision
npc.direct
npc.event
npc.reflection
npc.conversation
agency.decision
combat.decision
memory.generate
mind.reflection
rp.proposal
rp.render
scene.proposal
scene.render
decision.repair
```

`npc.direct`、`npc.event`、`npc.reflection` 分离后，可分别使用 realtime、scene、
background 并行组，也可独立修改模型、温度和输出预算。

## 宿主声明与 Bootstrap

宿主必须设置：

```python
LLMAGENT_REGISTRY_DEFAULTS_PROVIDER = "world.game_llm_registry.GameRegistryDefaults"
LLMAGENT_CREDENTIALS = {"lmstudio.local": "lm-studio"}
```

Provider 返回包含 endpoints、presets、routes、policies 的 `RegistryDefaults`。
Bootstrap plan 不写库；apply 只接受无冲突计划并记录脱敏 revision。迁移只创建表，
不会自动激活任何模型路径。

## Builder 接口

```text
llmregistry/list
llmregistry/show npc.direct
llmregistry/set npc.direct = game.dialogue.long
llmregistry/preset game.dialogue.long = model=<model>; temperature=0.35; max_tokens=30000
llmregistry/profile Guide = npc.direct:game.dialogue.long
llmregistry/history [purpose]
llmregistry/rollback <change-id>

llmpolicy/list
llmpolicy/show npc.direct
llmpolicy/set npc.direct = temperature=0.35; max_tokens=30000; work_class=player_interactive; parallel_group=realtime; priority=90; total_deadline_seconds=300
llmpolicy/history [purpose]
llmpolicy/rollback <change-id>
```

真实 API Key 只通过本地 `LLMAGENT_CREDENTIALS` 别名解析，不进入数据库快照、命令
输出或对象 `repr`。

## Python 接口

```python
from llmagent.registry import LLMPurpose, registry

policy = registry.resolve_policy(LLMPurpose.NPC_DIRECT)
config = registry.resolve(LLMPurpose.NPC_DIRECT, profile=profile)

deferred = dispatcher.submit(
    npc_id=profile.npc_id,
    provider_key=config.endpoint_key,
    factory=lambda: client.complete_resolved(config, prompt),
    **policy.dispatch_kwargs(),
)
deferred.addTimeout(policy.total_deadline_seconds, reactor)
```

结构化调用使用 `complete_structured_resolved`。修复阶段也必须解析
`decision.repair`；不存在 Profile 客户端或同模型隐式修复分支。
