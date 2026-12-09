# Evennia LLM Stack v0.6.0 更新记录

日期：2026-07-31

基线：v0.5.0（项目初始基线仍为 v0.4.4）

阶段定位：Scene Authority、不对称观察与多人同帧裁定
发布状态：本地迭代候选，尚未执行 tag、push 或部署

## 1. 本版本解决的问题

v0.6.0 把“角色说了什么”和“角色做了什么”放入同一个 `RPSceneInput`
和同一个 `RPBeat`，由宿主规则一次裁定。模型提交的内容只是 Proposal；只有
Resolver 可以提交 Canonical Facts。

场景输出不再使用一份全知历史。每个观察者先由宿主 `PerceptionPolicy` 获得
自己的 Observation View，随后 Renderer 只能渲染一个 `view_hash`。因此同一个
Scene Director 可以管理全场，但敌人、间谍、守卫和玩家不会共享不该知道的信息。

核心链路为：

```text
RPSceneInput
  -> RPBeat / RPProposal
  -> RPResolution.canonical_facts
  -> PerceptionPolicy
  -> Observation View
  -> RPAudienceEmission
  -> RPObservationReceipt
```

## 2. 组件版本与迁移

| 包 | v0.6.0 版本 |
|---|---:|
| `evennia-llm-stack` | `0.6.0` |
| `evennia-llmagent` | `0.6.0` |
| `evennia-agency` | `0.2.0` |
| `evennia-crawlerbrain` | `0.2.1` |
| `evennia-activity` | `0.2.0` |
| `evennia-llmstore` | `0.3.0` |

新增迁移：

```text
llmagent.0014_scene_authority
```

主要持久化实体：

- `RPScene`、`RPSceneMember`、`RPSceneInvitation`；
- `RPBeat`、`RPSceneInput`、`RPProposal`；
- `RPSceneProposalRequest`；
- `RPResolution.canonical_facts`；
- `RPAudienceEmission`；
- `RPObservationReceipt`。

## 3. 游戏模组接口

通用 Stack 不理解“监听孔”“魔法传音”“烟雾遮挡”或“变声术”。宿主游戏只需
注册两个策略层：

```python
LLMAGENT_SCENE_POLICIES = {
    "example": "world.scene_policy.ExampleScenePolicy",
}
LLMAGENT_PERCEPTION_POLICIES = {
    "example": "world.scene_policy.ExamplePerceptionPolicy",
}
```

`ScenePolicy` 负责：

- 为当前 actor 提供合法 `ActionSpec` 和目标 ID；
- 提供只包含授权观察的 Proposal 上下文；
- 把同帧 speech/action 解析为 `CanonicalFact`；
- 校验 Renderer 文本是否泄漏未识别实体。

`PerceptionPolicy` 负责：

- 判断事实可通过视觉、听觉或其他模态感知；
- 判断能否定位、识别和理解；
- 删除观察者无权获得的 actor、target 和 payload；
- 产生可审计的 redaction 原因。

核心 Facade 负责事务、revision、幂等、状态机、分组渲染和 Receipt，不要求游戏
模组复制调度器。

## 4. 不对称观察安全边界

- actor Proposal 只收到该 actor 的 Observation View；
- Canonical Facts 不直接进入 NPC Prompt；
- 相同 `view_hash` 共享一次渲染，不同视图绝不合并；
- `view_hash` 不含 observer 身份，避免同视图重复调用；
- Renderer 输出由宿主再次校验；失败时使用确定性、同视图回退；
- reconnect/replay 只查询调用者自己的 Receipt；
- Builder 可以审计 fact -> view -> emission -> receipt，但审计结果不自动成为
  角色知识。

## 5. 动态加入与异步中断

Scene 和 Beat 都冻结成员 revision。中途加入会：

1. 提升 Scene revision；
2. 使旧 revision 的 `pending/running` Proposal Request 变为 `stale`；
3. 为新成员记录 `eligible_beat_index`；
4. 当前 Beat 禁止其提交；
5. 下一 Beat 才恢复 `can_submit`。

服务重启时，仍属于活动 Scene 和 collecting Beat 的运行请求会重新排队；已经
变更成员、关闭 Scene 或结束 Beat 的请求不会再次应用。

Scene 的成功、失败和中断通过公开 outcome 订阅接口写入 Agency 的
`AgencyDecisionLog` 和 `last_outcome`。Scene 不替 Agency 修改 Goal，Agency 也不
能直接写 Canonical Facts。

## 10. v0.6.0 冻结边界

`rp.observation.v1` Receipt 契约在本版本后冻结。v0.7.0 Edge Memory 只能消费：

- 某 NPC 自己的 `RPObservationReceipt`；
- 该 NPC 被授权读取的 `ActivityEvent`。

记忆系统不得读取全知 `canonical_facts`。v0.6.0 不包含 Hindsight、睡眠 Retain、
MemoryEpoch、世界分支 Recall 或长期信念系统。
