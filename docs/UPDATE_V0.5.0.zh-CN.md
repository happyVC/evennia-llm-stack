# Evennia LLM Stack v0.5.0 更新记录

日期：2026-07-31

基线：v0.4.4

阶段定位：Agency——跨游戏时间持续运行的 NPC 动机、目标与多方法尝试
发布状态：本地迭代候选，尚未执行 tag、push 或部署

## 1. 本版本解决的问题

v0.5.0 不再把 NPC 的主动性压缩进一次同步 Agent 调用。一个 NPC 可以在较长的游戏时间中保留动机和当前目标，每次唤醒只让 LLM 选择一次有界尝试；失败结果成为下一次决策的证据，LLM 可以换用另一种合法方法。

本版本保持 LLM 的核心地位，但没有引入复杂 Plan DSL：

- `Motive` 表达相对稳定的“为什么”。
- `GoalCandidate` 是游戏模组注册的、LLM 可读的目标模板。
- `AgencyProfile` 保存 NPC 当前 Goal、修订号、最近检查与结果。
- `GoalChecker` 只读检查权威世界状态，返回 `true`、`false` 或 `unknown`。
- LLM 每次只返回一份扁平的 `agency.decision.v1`，选择一个已注册 `ActionSpec`。
- 目标是否完成由 Checker 决定；模型不能靠文字宣称写入完成状态。

## 2. 新组件与版本

| 包 | v0.5.0 版本 |
|---|---:|
| `evennia-llm-stack` | `0.5.0` |
| `evennia-llmagent` | `0.5.0` |
| `evennia-agency` | `0.1.0` |
| `evennia-crawlerbrain` | `0.2.1` |
| `evennia-activity` | `0.2.0` |
| `evennia-llmstore` | `0.3.0` |

`evennia-agency` 是新的 Django 组件，迁移为：

```text
agency.0001_initial
```

主要持久化实体：

- `Motive`
- `AgencyProfile`
- `AgencyDecisionLog`

数据库约束保证每个 Agency Profile 同时最多存在一个 `pending` 或 `running` 请求。修订号和目标快照用于拒绝中断后的迟到回调。

## 3. 游戏模组接口

宿主注册 GoalCandidate 与 GoalChecker，由 Checker 结合存档状态确认目标是否完成。

### 3.2 合法动作

宿主继续使用 CrawlerBrain 的共享 `ActionSpec`，并给 Agency 动作添加 `agency` 标签。模型只能从服务器提供的候选集合中选择，不能输出任意 Evennia 命令或世界补丁。

### 3.3 权威执行

游戏模组通过 `ExecutionHandler` 实现动作语义并返回 `ExecutionResult`。只有执行器可以修改模组世界状态；Agency 保存请求、选择、结果与后续复查时间。

## 4. 扁平 LLM 协议

```json
{
  "version": "agency.decision.v1",
  "motive_id": 1,
  "goal_op": "keep",
    "action_id": "agency.example_action",
  "target_id": null,
  "params": {},
  "speech": "",
  "new_goal_candidate_key": "",
  "review_after_seconds": 60
}
```

`goal_op` 仅允许：

- `keep`
- `complete`
- `replace`
- `abandon`

`replace` 必须引用宿主已注册的 `new_goal_candidate_key`。其他操作必须保持该字段为空。`complete` 会再次运行确定性 Checker，只有 `GoalTruth.TRUE` 才能提交。

## 5. 异步与中断语义

- Heartbeat 扫描到期 Profile，并以单飞方式创建或合并请求。
- LLM 请求通过 LLMAgent 共享 dispatcher，避免同一 NPC 的高层请求并发。
- `expected_revision` 绑定当前 Motive 和 Goal 修订。
- 中断会持久化 `reason_code`、提升修订号并使迟到回调无效。
- 服务器重启后，遗留的 `running` 请求恢复为可重试 `pending`。
- 失败采用游戏时间指数退避；最近五次权威尝试会进入下一次提示词。
- 玩家查看其他对象的 Agency 状态或日志需要 Builder 权限；写操作同样需要 Builder。
