# LLM Stack v0.4.3 本地测试升级指南

> `0.4.3` 源码发布版。升级前先备份数据库，并优先在副本验证。

## 1. 版本变化

- `evennia-llm-stack`: `0.4.2 -> 0.4.3`
- `evennia-llmagent`: `0.4.2 -> 0.4.3`
- `evennia-crawlerbrain`: `0.2.0 -> 0.2.1`
- `evennia-llmstore`、`evennia-activity`: 保持 `0.3.0`、`0.2.0`
- 新迁移：`llmagent.0008_conversation`、`0009_rp_authority`、
  `0010_rp_authority_state_patch`、`0011_rp_authority_resolution_audit`

## 2. 升级

在目标游戏实际使用的虚拟环境中执行：

```powershell
cd D:\games\evennia-llm-stack
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --dry-run
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --migrate --check
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --dry-run
```

第二次 dry-run 应为零变化。确认 import 指向本次源码，而不是另一份旧 editable install：

```powershell
python -c "import llmagent,crawlerbrain; print(llmagent.__file__); print(crawlerbrain.__file__)"
```

## 3. 启用

通用安装默认关闭会话。先配置 provider 和 Policy，再开启：

```python
LLMAGENT_CONVERSATION_ENABLED = True
LLMAGENT_CONVERSATION_AUTONOMOUS_ENABLED = False
LLMAGENT_CONVERSATION_POLICY_CLASS = "world.conversation.GameConversationPolicy"
```

自主社交还需要宿主 ActionSpec，并把自主开关改为 `True`。完整设置和接口见 [会话架构](CONVERSATION_ARCHITECTURE.zh-CN.md)。

## 4. 验证

```powershell
evennia migrate
evennia check
evennia makemigrations --check --dry-run llmagent crawlerbrain
evennia test llmagent crawlerbrain
```

游戏内最小测试：

```text
talk NPC = 测试会话
talk/status
sayto NPC = 这是第二轮
talk/leave
llmnpc/conversations
```

至少确认：一名参与者不能占用两场会话、拒绝不继续排队、最大轮数必然结束、重启后不重复 turn index、终态没有 pending/running 请求。

## 5. 回退

最安全的功能回退是先关闭：

```python
LLMAGENT_CONVERSATION_ENABLED = False
LLMAGENT_CONVERSATION_AUTONOMOUS_ENABLED = False
```

代码回退与数据库迁移回退是两件事。正式数据库已产生会话数据时，不要只切换旧代码；应先备份，并评估是否迁移回 `llmagent 0007`。如果只需要停止新会话，保留 `0008` 数据表并关闭开关通常更安全。

## 6. dev2 RP Authority 与宿主生命周期

`dev2` 在持久会话之上增加服务器权威 Beat：

```text
COLLECTING -> LOCKED -> RESOLVING
-> FACTS_COMMITTED -> RENDERING -> COMMITTED
```

Stack 层新增的主要 Facade/API：

```python
session = conversation_tools.start_accepted(
    initiator=npc,
    invitee=player,
    authority_mode="full_beat",
    schedule_turns=False,
    lifecycle_policy="host_managed",
)
beat = open_beat(session.id, authority_profile=profile)
mark_proposal_request(beat.id, npc.id, "pending")
pending_proposal_actor_ids(beat.id)
submit_proposal(beat, actor_id, intent, source="llm")
mark_proposal_request(beat.id, npc.id, "completed")
lock_beat(beat.id)
resolve_and_commit(beat.id, state_adapter, profile)
render_emission(beat.id, renderer, state_adapter, profile, narrative_profile)
```

`proposal_requests` 保存在 `RPBeat.metadata`，状态为
`pending/completed/fallback/timed_out/stale`。截止时间前只要仍有 pending，
`lock_beat()` 就关闭式拒绝；截止后可由宿主先补一个可审计的 script `pass`
再收束。Renderer 只能表达已经提交的事实，不能写状态 patch。

`lifecycle_policy="host_managed"` 用于“指名服务”等由宿主活动控制结束条件的
长会话：Stack 不再套用普通聊天的 idle/game deadline。宿主必须在取消、结算或
恢复时通过 `conversation_tools.close()` 正式关闭，不能只改 Session.status。

某个参考宿主曾将 `RP_AUTHORITY_PROPOSAL_DEADLINE_SECONDS=240` 用作本地模型
参数；它不是 Stack 通用默认，部署者应按模型和负载自行测量。
