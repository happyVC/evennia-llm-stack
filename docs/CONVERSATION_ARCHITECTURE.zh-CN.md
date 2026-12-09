# LLM Stack v0.4.3 持久多轮会话架构

> 状态：`0.4.3` 发布基线
> 接口版本：`conversation.*.v1`
> 适用组件：`evennia-llmagent >= 0.4.3`、`evennia-crawlerbrain >= 0.2.1`

本文是 v0.4.3 会话能力的正式接口记录。Stack 只提供会话生命周期、持久化、调度、协议、安全边界和扩展点；目标游戏通过 Policy、CrawlerBrain ActionSpec、Context Provider、Prompt 设置和事件订阅表达自己的世界规则。

## 1. 分层边界

| 层 | 负责 | 不负责 |
|---|---|---|
| `llmagent.conversation` | 邀请、响应、多轮交替、结束、持久请求、重启恢复、并发和审计 | 成员等级、职业、服务、队伍、好感等宿主语义 |
| `crawlerbrain` | 注册和分派类型化 `ExecutionHandler` | 执行未注册的任意 Evennia 命令 |
| `activity` | 记录可追踪 `ActivityEvent` | 替代正式 ConversationTurn |
| `llmstore` | 提供有预算的场景上下文与会话转录块 | 决定接受、拒绝或结束 |
| 宿主游戏 | 候选评分、忙碌/战斗/服务限制、文风、奖励结算 | 复制 Stack 的事务和调度状态机 |

Stack 源码不得导入宿主的 `world.*` 模块。宿主只能通过本文公开接口接入。

## 2. 生命周期

```mermaid
stateDiagram-v2
    [*] --> PROPOSED: propose
    PROPOSED --> ACTIVE: accept
    PROPOSED --> DECLINED: decline
    PROPOSED --> EXPIRED: invite timeout
    ACTIVE --> ACTIVE: speak / yield
    ACTIVE --> CLOSING: end / max turns
    CLOSING --> CLOSED: one bounded farewell
    ACTIVE --> CLOSED: explicit leave
    ACTIVE --> INTERRUPTED: location / activity / combat
    CLOSING --> INTERRUPTED: deterministic interrupt
    PROPOSED --> FAILED: bounded model failures
    ACTIVE --> FAILED: bounded model failures
```

终态为 `closed`、`declined`、`expired`、`interrupted`、`failed`。终态不可恢复为活跃态。`PROPOSED` 已占用双方的会话名额，避免同一对象同时收到或建立多场会话。

## 3. 持久模型

迁移：`llmagent.0008_conversation`。

### 3.1 ConversationSession

| 字段 | 类型/约束 | 含义 |
|---|---|---|
| `schema_version` | string，默认 `conversation.session.v1` | 会话记录版本 |
| `kind` | `one_to_one` | v1 仅双人会话 |
| `status` | 状态枚举、索引 | 生命周期状态 |
| `initiator` | ObjectDB FK | 发起者 |
| `location` | nullable ObjectDB FK | 固定会话场景 |
| `topic` / `goal` | 320 / 480 字符 | 主题和目标 |
| `current_speaker` | nullable ObjectDB FK | 下一个发言者 |
| `revision` | 非负整数 | 乐观并发版本 |
| `turn_count` / `max_turns` | 非负整数 | 已应用轮数和硬上限 |
| `closing_turns_remaining` | 非负整数 | 告别阶段剩余轮数 |
| `started_game_second` | nullable int | 开始游戏秒 |
| `last_turn_game_second` | nullable int | 最近一轮游戏秒 |
| `deadline_game_second` | nullable int、索引 | 游戏时间硬截止 |
| `invite_expires_at` | nullable datetime、索引 | 邀请现实时间截止 |
| `idle_expires_at` | nullable datetime、索引 | 空闲现实时间截止 |
| `source` | string、索引 | `player`、`crawler` 或宿主来源 |
| `end_reason` | 64 字符 | 稳定结束原因 |
| `metadata` | JSON | 宿主附加信息 |
| `created_at` / `updated_at` / `closed_at` | datetime | 审计时间 |

### 3.2 ConversationParticipant

每场 v1 会话固定两名参与者。角色为 `initiator` 或 `invitee`，状态为 `invited`、`accepted`、`declined`、`left`。

数据库约束：

- `(session, object)` 唯一；
- 对 `active=True` 的 `object` 建条件唯一约束；
- `(object, active)` 有查询索引。

这条条件唯一约束是“一名对象最多占用一场未结束会话”的最终数据库防线。

### 3.3 ConversationTurn

每个已应用轮次保存 `speaker`、`receiver`、`action`、`text`、`source`、关联 `ActivityEvent`、`end_reason` 和 `model_metadata`。

- `action`：`speak`、`yield`、`end`；
- `source`：`player`、`llm`、`system`；
- `(session, turn_index)` 唯一。

房间事件是旁观审计视图，`ConversationTurn` 才是正式会话转录。

### 3.4 ConversationTurnRequest

持久请求类型为 `invitation`、`invitation_response`、`normal`、`closing`；状态为 `pending`、`running`、`succeeded`、`failed`、`expired`。

关键字段：

- `expected_revision`：只允许应用到同一会话版本；
- `turn_index`：目标轮次；
- `idempotency_key`：全局唯一；
- `attempts`、`due_at`、`expires_at`：重试和截止；
- `started_at`、`finished_at`、`error`：可观测性。

## 4. Python Facade

稳定入口：

```python
from llmagent.conversation import tools
```

| 方法 | 用途 |
|---|---|
| `tools.candidates(initiator, location=None, limit=None)` | 返回 Policy 过滤并排序的候选 |
| `tools.propose(...)` | 事务化创建会话、参与者和邀请请求 |
| `tools.respond(session_id, responder, decision, visible_text="")` | 统一响应入口 |
| `tools.accept(...)` | 接受邀请并安排第一轮 |
| `tools.decline(...)` | 拒绝邀请并进入终态 |
| `tools.append_player_turn(...)` | 在当前轮次应用玩家发言 |
| `tools.schedule_next(session_id, reason="turn")` | 安排当前发言者的持久请求 |
| `tools.close(...)` | 显式结束 |
| `tools.interrupt_for(obj, reason_code)` | 中断该对象占用的会话 |
| `tools.active_for(obj)` | 查找占用中的会话 |
| `tools.pending_invites_for(obj)` | 查找待处理邀请 |
| `tools.get(session_id)` | 获取会话 |
| `tools.expire_due()` | 处理邀请、空闲和游戏时间截止 |
| `tools.recover_running()` | 将重启遗留的 running 请求安全恢复 |

宿主不得直接修改 `revision`、`current_speaker`、`turn_count` 或请求状态。

## 5. ConversationPolicy

设置：

```python
LLMAGENT_CONVERSATION_POLICY_CLASS = "world.my_policy.GameConversationPolicy"
```

实现接口：

```python
from llmagent.conversation.policy import (
    ConversationCandidate,
    ConversationPolicyDecision,
    DefaultConversationPolicy,
)

class GameConversationPolicy(DefaultConversationPolicy):
    def candidates(self, initiator, location): ...
    def preflight_invite(self, initiator, invitee, context): ...
    def score_candidate(self, initiator, candidate, context): ...
    def deterministic_response(self, session, responder, context): ...
    def should_interrupt(self, session, event, context): ...
    def should_continue(self, session, context): ...
```

`ConversationCandidate(obj, score=0.5, reason="...")` 用于稳定排序；同分按对象 ID。`ConversationPolicyDecision(allowed, reason_code="", decision=None)` 中 `decision` 可为 `accept`、`decline` 或 `interrupt`。

默认策略只接受同房间、可对话且未忙碌的目标；战斗以及 `eating`、`lying down`、`working`、`unconscious` 状态被拒绝。游戏专属规则应在子类中增加，而不是修改 Stack。

## 6. 三套 JSON 协议

协议只表达会话意图，不含命令名、Python 路径、关系修改、物品修改或任意世界 patch。解析器会移除外层 Markdown code fence，但正文必须包含一个合法 JSON object。

### 6.1 发起邀请

```json
{
  "version": "conversation.invite.v1",
  "action": "invite",
  "target_id": 42,
  "topic": "今晚的海风",
  "visible_text": "要不要聊聊今晚的海风？"
}
```

`action` 仅允许 `invite` / `none`。`target_id` 必须在服务器提供的候选 ID 集合内。

### 6.2 邀请响应

```json
{
  "version": "conversation.response.v1",
  "decision": "accept",
  "visible_text": "好，我们聊聊。",
  "reason_code": "interested"
}
```

`decision` 仅允许 `accept`、`decline`、`defer`。v1 的 `defer` 按有界拒绝路径处理，不形成无限等待。

### 6.3 正常轮次

```json
{
  "version": "conversation.turn.v1",
  "action": "speak",
  "target_id": 41,
  "text": "海面看起来很平静。",
  "end_reason": ""
}
```

`action` 仅允许 `speak`、`yield`、`end`。目标必须是当前会话参与者。`speak` 必须有文本；`end` 可进入有界告别或终止路径。

协议原因码包括空值、`interested`、`busy`、`unsafe`、`unavailable`、`uninterested`、`service_conflict`、`activity_conflict`、`combat`、`already_in_conversation`、`natural_end`、`topic_complete`。服务器内部还可记录 `participant_left`、`participant_missing`、`location_changed`、`idle_timeout`、`invite_timeout`、`game_deadline`、`model_failure` 等结束原因。

## 7. ActivityEvent

事件类型：

- `conversation_invited`
- `conversation_accepted`
- `conversation_started`
- `conversation_turn`
- `conversation_closing`
- `conversation_declined`
- `conversation_interrupted`
- `conversation_ended`

`metadata.schema` 固定为 `llmagent.conversation.event.v1`，并包含：

```json
{
  "conversation_session_id": 7,
  "session_id": 7,
  "revision": 3,
  "turn_index": 2,
  "actor_id": 41,
  "target_id": 42,
  "source": "crawler",
  "reason_code": "",
  "action": "speak",
  "speaker": "Example NPC",
  "visible_text": "……",
  "llm_generated": true
}
```

通用事件桥 `llmagent.conversation.events.handle_activity_event` 只检查非 `conversation_*` 事件，并调用 Policy 决定是否中断。带同一 `conversation_session_id` 的本会话事件不会反过来中断自己。

## 8. CrawlerBrain 类型化执行

注册：

```python
CRAWLERBRAIN_EXECUTION_HANDLERS = {
    "conversation": "llmagent.conversation.crawler.ConversationExecutionHandler",
}
```

宿主 ActionSpec 通过 `ExecutionSpec(kind="conversation", command="invite", params=...)` 发起。`crawlerbrain.execution.ExecutionHandler.execute(npc=..., step=...)` 返回原有 `ExecutionResult`。未知 `kind` 会报 `ExecutionHandlerError`，不会回退成任意命令执行。

会话执行器只有在 `LLMAGENT_CONVERSATION_AUTONOMOUS_ENABLED=True` 时工作。它重新从 Policy 获取候选，不信任动作中未经校验的目标。

## 9. 上下文与提示词

`ConversationContextProvider` 注册到 `LLMSTORE_EXTRA_CONTEXT_PROVIDERS`，slot 为 `conversation`。它只注入：

- 会话 ID、状态、主题和轮数；
- 固定参与者；
- 最近 `LLMAGENT_CONVERSATION_CONTEXT_TURNS` 条正式 ConversationTurn。

总预算由 `LLMAGENT_CONVERSATION_CONTEXT_TOKEN_BUDGET` 控制。宿主可继续注册自己的场景 Provider；宿主 Provider 应避免把参与者自己的 `conversation_turn` 再注入一遍，但可为旁观者保留房间事实。

## 10. 设置项

| 设置 | 默认值 | 含义 |
|---|---:|---|
| `LLMAGENT_CONVERSATION_ENABLED` | `False` | 会话总开关 |
| `LLMAGENT_CONVERSATION_AUTONOMOUS_ENABLED` | `False` | Crawler 主动邀请开关 |
| `LLMAGENT_CONVERSATION_POLICY_CLASS` | 默认 Policy | 宿主策略类 |
| `LLMAGENT_CONVERSATION_MAX_TURNS` | `8` | 会话最大应用轮数 |
| `LLMAGENT_CONVERSATION_CLOSING_TURNS` | `1` | 告别阶段上限 |
| `LLMAGENT_CONVERSATION_MAX_GAME_SECONDS` | `900` | 游戏时间硬上限 |
| `LLMAGENT_CONVERSATION_INVITE_EXPIRES_REAL_SECONDS` | `30` | 邀请现实秒超时 |
| `LLMAGENT_CONVERSATION_IDLE_EXPIRES_REAL_SECONDS` | `90` | 空闲现实秒超时 |
| `LLMAGENT_CONVERSATION_CANDIDATE_LIMIT` | `5` | 候选数量上限 |
| `LLMAGENT_CONVERSATION_CONTEXT_TURNS` | `8` | 转录注入条数 |
| `LLMAGENT_CONVERSATION_CONTEXT_TOKEN_BUDGET` | `2400` | 会话上下文预算 |
| `LLMAGENT_CONVERSATION_COOLDOWN_GAME_SECONDS` | `600` | 宿主可用冷却值 |
| `LLMAGENT_CONVERSATION_HEARTBEAT_INTERVAL` | `2` | 调度心跳秒数 |
| `LLMAGENT_CONVERSATION_MAX_STARTS_PER_PUMP` | `2` | 单次 pump 启动上限 |
| `LLMAGENT_CONVERSATION_MAX_TOKENS` | `1200` | 单次会话生成上限 |
| `LLMAGENT_CONVERSATION_MODEL` | `""` | 专用模型；空值沿用 profile/全局模型 |
| `LLMAGENT_CONVERSATION_REQUEST_BODY` | `{}` | 专用 OpenAI-compatible body 覆盖 |
| `LLMAGENT_CONVERSATION_TOTAL_DEADLINE` | `90` | 单次请求总 deadline |
| `LLMAGENT_CONVERSATION_MAX_FAILURES` | `2` | 熔断前失败次数 |
| `LLMAGENT_CONVERSATION_VISIBLE_CHAR_LIMIT` | `480` | 邀请/响应可见字符上限 |
| `LLMAGENT_CONVERSATION_TURN_CHAR_LIMIT` | `1200` | 正常发言字符上限 |
| `LLMAGENT_CONVERSATION_SYSTEM_PROMPT` | 内置安全提示词 | 宿主文风与规则 |

安装器接入 `llm_conversation_heartbeat`，默认仍关闭功能，保证旧游戏升级后行为不变。

## 11. 玩家和 Builder 命令

玩家：

```text
talk <target> = <topic>
talk/accept <conversation id>
talk/reject <conversation id> [= reason]
talk/leave
talk/status
```

`conversation` 是 `talk` 的别名。处于活跃会话时，`sayto` 只允许对本会话另一方发言，并写入正式 ConversationTurn；对第三方的 `sayto` 被拒绝。未处于会话时保持旧原子 `sayto` 行为。

Builder：

```text
llmnpc/conversations [object]
llmnpc/conversation <session id>
llmnpc/conversationclose <session id> [= reason]
```

## 12. 并发、幂等与恢复

1. 所有状态转换在数据库事务中完成，关键 Session/Request 使用行锁。
2. `ConversationParticipant(active=True)` 条件唯一约束阻止双重占用。
3. 每个请求保存 `expected_revision`；结果应用时版本不符即标记 `expired`。
4. 每个 `(session, turn_index)` 只允许一条 ConversationTurn。
5. 请求 `idempotency_key` 唯一，重复安排不会产生第二个模型调用。
6. 心跳启动时把遗留 `running` 请求恢复到可重试状态。
7. 终态会使该 Session 的待处理和运行请求全部变为 `expired`。
8. 达到失败上限时以 `model_failure` 结束，不让世界循环等待模型。

## 13. 安全边界

- 协议没有 `command`、`python`、`patch`、`memory_write` 或关系字段。
- 模型目标必须来自服务器候选集或固定参与者集。
- Policy 的确定性拒绝在调用 LLM 之前执行。
- ActivityEvent 是审计事实，不自动等同关系、奖励或长期记忆。
- 宿主结算只能订阅已完成事件，并应检查轮数、结束原因和自己的幂等条件。
- `llm_generated` 标记继续参与现有防循环逻辑。
- API key 不应写入仓库。

## 14. 最小宿主接入

```python
# server/conf/settings.py
LLMAGENT_CONVERSATION_ENABLED = True
LLMAGENT_CONVERSATION_POLICY_CLASS = "world.conversation.GameConversationPolicy"

CRAWLERBRAIN_EXECUTION_HANDLERS = {
    "conversation": "llmagent.conversation.crawler.ConversationExecutionHandler",
}

LLMSTORE_EXTRA_CONTEXT_PROVIDERS = [
    "llmagent.conversation.context.ConversationContextProvider",
]

ACTIVITY_EVENT_SUBSCRIBERS = [
    "llmagent.conversation.events.handle_activity_event",
]
```

只有需要 NPC 自主发起时才开启：

```python
LLMAGENT_CONVERSATION_AUTONOMOUS_ENABLED = True
```

升级必须执行 `evennia migrate`、`evennia check`、迁移漂移检查和至少一个真实 provider 的受限端到端验证。

## 15. dev2 宿主权威活动接口

普通聊天继续使用 Stack 的默认 idle/game deadline。由宿主游戏拥有结束条件的
活动应显式创建为：

```python
conversation_tools.start_accepted(
    initiator=actor_a,
    invitee=actor_b,
    authority_mode="full_beat",
    schedule_turns=False,
    lifecycle_policy="host_managed",
    source="game.activity",
    metadata={"activity_id": activity.id},
)
```

`lifecycle_policy` 只允许：

- `default`：沿用普通会话的 idle/game deadline 和 Policy 中断；
- `host_managed`：`deadline_game_second` 与 `idle_expires_at` 为 `None`，
  通用 `expire_due()` 不结束该 Session，由宿主在活动取消、完成或恢复时调用
  `conversation_tools.close()`。

异步 Actor Proposal 的在途状态通过以下接口审计：

```python
mark_proposal_request(beat_id, actor_id, state, error="")
pending_proposal_actor_ids(beat_or_id)
```

状态集合为 `pending/completed/fallback/timed_out/stale`。`lock_beat()` 在
Beat 自身截止时间前检测到 pending 时拒绝锁定；截止后把仍 pending 的记录标为
`timed_out`。宿主若需要“无动作”事实，必须用 `submit_proposal(...,
source="script")` 显式提交 `pass`，不能让缺失响应悄悄消失。
