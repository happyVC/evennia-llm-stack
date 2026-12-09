# Evennia LLM Stack v0.7.0 更新记录

日期：2026-07-31

初始基线：全新项目安装 v0.4.4 后按 v0.5.0、v0.6.0、v0.7.0 分阶段实现

阶段定位：Hindsight 边缘记忆、世界时间线隔离与三系统联合验收
发布状态：`v0.7.0` 主分支发布记录；未创建版本 tag，部署仍由宿主自行完成

## 1. 本版本解决的问题

v0.7.0 在已经分别验收的 Agency 与 Scene Authority 外增加长期记忆控制面：

```text
Observation Receipt / authorized ActivityEvent
  -> Retain Outbox
  -> Hindsight Bank
  -> bounded Recall
  -> private MemoryHit context
  -> Agency decision
```

LLM 仍负责理解记忆和选择方法；记忆系统不替 LLM 制定多步骤 Plan，也不能直接
修改 Goal、世界状态或 Scene Canonical Facts。Evennia 数据库继续作为世界事实
权威，Hindsight 只保存认知主体隔离的长期记忆。

## 2. 组件版本与迁移

| 包 | v0.7.0 版本 |
|---|---:|
| `evennia-llm-stack` | `0.7.0` |
| `evennia-llmagent` | `0.7.0` |
| `evennia-agency` | `0.3.0` |
| `evennia-crawlerbrain` | `0.2.1` |
| `evennia-activity` | `0.2.0` |
| `evennia-llmstore` | `0.3.0` |

从 v0.4.4 功能基线到 v0.7.0 的新增迁移：

```text
agency.0001_initial
llmagent.0014_scene_authority
llmagent.0015_edge_memory
llmagent.0016_llmpurposepolicy
llmagent.0017_remove_legacy_profile_provider_fields
llmstore.0003_context_blueprint
```

新增持久化实体：

- `MemoryEpoch`：一条世界时间线；
- `MemorySpace`：一个 Epoch、Backend 与认知主体对应一个 Bank；
- `MemoryRetainOperation`：幂等、可轮询、可重试的 Retain Outbox；
- `MemoryEvidenceClaim`：本地证据到外部记忆的来源声明；
- `MemoryRecallTrace`：查询、预算、结果引用、延迟和失败审计。

## 3. MemoryBackend 与 Hindsight Adapter

公开 `MemoryBackend` 接口只暴露：

```text
health / retain / operation / recall / seal
```

内置 Hindsight Adapter 使用非阻塞 HTTP，请求固定走当前官方 API：

```text
POST /v1/default/banks/{bank_id}/memories
GET  /v1/default/banks/{bank_id}/operations/{operation_id}
POST /v1/default/banks/{bank_id}/memories/recall
GET  /health
```

Bank 地址包含稳定的 Game UID、Epoch UUID、Backend、主体类型与主体 UUID。不同
Backend 不会复用同一 Bank 地址。

真实 Hindsight 0.8.6 验收发现并修正了两个仅靠 mock 无法发现的契约问题：

1. Retain 不再发送无效的 `observation_scopes=["private"]`。隐私由一主体一 Bank
   和 `visibility:private` tag 保证；
2. Recall 默认类型由 `experience/observation` 扩展为
   `world/experience/observation`，因为 Hindsight 会把客观事件抽取为 `world`；
3. 相关度同时兼容旧顶层 `score` 与 0.8.6 的 `scores.final` 响应形态。

## 4. 证据权限与索引

NPC Retain 只允许消费：

- 自己的 `RPObservationReceipt`；
- 自己作为 actor 或显式授权主体的 `ActivityEvent`。

它不会读取 `RPResolution.canonical_facts`。因此间谍没看到的地图动作不会因为
场景全知记录而进入其记忆，已被隐藏或去身份的信息也不会在 Retain 时恢复。

每个 Episode 使用稳定 `document_id` 和调用方 operation UUID。相同证据重复触发
不会生成第二份文档。索引信息包括：

- Game、Epoch、Backend 与主体 Bank；
- `source:*`、`trigger:*`、`visibility:private`、`layer:*` tags；
- Receipt/ActivityEvent 证据引用；
- 发生时间、文档类型与来源 metadata。

## 5. 睡眠期与低负载异步调度

`LLMEdgeMemoryHeartbeat` 负责：

- 扫描睡眠与里程碑触发；
- 领取 pending/retry/waiting Outbox；
- 异步提交和轮询 Hindsight operation；
- 在空闲时预取 Recall；
- 限制 Recall/Retain 并发和失败重试。

默认 Retain 并发为 1，Recall 并发为 2。25 个同时到达的睡眠任务测试中，调度器
只启动一个 Retain，其余 24 个保持 pending；即时 Agency/Scene 任务不会被批量
睡眠巩固直接占满。

Recall 受 `budget`、`max_tokens`、`top_k` 和超时共同约束。超时与无结果均写入
Trace，且上下文为空，不会把部分响应注入 LLM。

## 6. Agency 记忆注入

Agency 只读取当前 Goal revision、当前 active MemorySpace 中预取成功且未过期的
MemoryHit。提示词明确把它标为“私有、可能不完整或错误的长期证据”。

联合运行使用宿主显式配置的 OpenAI-compatible 模型：

```text
model: <host-configured-model-id>
agency.decision max_tokens: 8192
deadline: 300 seconds
```

测试 NPC 的后续决策读取了成功的 MemoryRecallTrace。模型先尝试一个被宿主
规则拒绝的方法，下一轮改选另一项已注册动作；最后由确定性 Checker 确认 Goal
完成。发布文档不携带宿主动作名、角色名或数据库主键。

这证明 MemoryHit 可以影响方法选择，但完成判定仍由游戏 Checker 决定。

## 7. Epoch、重置、回档与继承

普通 reload 不创建新 Epoch。硬重置或回档分支使用新的 `MemoryEpoch`，旧 Epoch
及 Bank 只 sealed，继续可审计但不再被当前 Recall 查询。

数据库外 Guard 文件记录当前 Epoch UUID。若只恢复旧数据库而没有新建分支，
Guard 与数据库会不匹配，Recall/Retain 会失败关闭，避免“未来记忆”进入旧存档。

继承策略：

- `fresh`：不接受跨 Epoch 记忆；
- `core_only`：只允许 Builder 明确转移 `memory_type=core`；
- `selected`：只允许 Builder 明确选择单条记忆。

每条继承记忆都在新 Bank 中创建派生文档，并记录
`derived_from_epoch`、`derived_from_memory_id`、`transfer_reason`、
`inherit_policy` 和 `source_bank_id`。

## 10. Builder 诊断接口

```text
llmmemory/status
llmmemory/health
llmmemory/epoch
llmmemory/guard
llmmemory/guard-init
llmmemory/spaces [NPC]
llmmemory/operations [NPC]
llmmemory/recalls [NPC]
llmmemory/trace <id>
llmmemory/rotate <fresh|core_only|selected> = <reason>
llmmemory/inherit <NPC> = ...
```

Telnet 验收成功核对 active/sealed Epoch、Guard、新旧 Bank、继承 operation 与
Recall 隔离。转录在发布前完成凭据检查，但个人路径、任务 ID 和转录文件不进入
共享仓库。

## 12. v0.7.0 冻结边界

- 旧 `llmagent.memory` 保留用于历史代码审计，但安装器不再接线，且不是离线
  fallback；
- Hindsight `reflect` 默认关闭，本版本只验证睡眠 Retain 与受控 Recall；
- 不自动继承经历、观察或信念；
- 不把记忆当作世界事实；
- 不要求 v0.4.4 数据库原地升级；验收基于全新项目和可重置数据库；
- 本记录随 v0.7.0 源码提交发布到 GitHub `main`；未创建版本 tag、PyPI 包或生产部署。
