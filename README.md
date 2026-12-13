# Evennia LLM Stack

当前源码为 **v0.9.1-rc.1 候选版**。需要为个别 OpenAI 兼容服务关闭 HTTP 连接复用时，请参阅下方的[连接设置](#按服务设置连接复用)。

**[v0.9.0 正式版](https://github.com/happyVC/evennia-llm-stack/releases/tag/v0.9.0)** 提供源码包和八个组件的 wheel。Windows 用户可解压源码包，运行 `install-llm-stack.cmd`。八个组件的自有代码由 happyVC 按 [MIT](LICENSE) 授权。

> 面向 Evennia 的模块化 AI NPC 运行时：把可追踪上下文、持久记忆与世界书、低成本自主 NPC、世界活动，以及按需触发的 LLM 角色扮演连接成一套可安装的组件栈。

Evennia LLM Stack 解决的不是“怎样让 NPC 调一次聊天 API”，而是一个更完整的运行时问题：NPC 如何知道当前人物、地点和世界事件，如何记住值得保留的经历，如何在没有模型调用时继续生活，以及如何把 LLM 输出限制在游戏允许的行动边界内。

从环境准备开始的安装、配置与完整组件用法，请直接阅读 [中文完整使用说明书](docs/USER_MANUAL.zh-CN.md)。

它采用分层设计：

- `crawlerbrain` 负责高频、低成本、可预测的日常行动。
- `activity` 负责世界时间、延迟活动和事实事件。
- `llmstore` 负责上下文、记忆、世界书和来源追踪。
- `llmagent` 只在玩家交互或高价值事件中调用模型，并输出受约束的结构化决策。
- `evennia_llm_stack` 负责一键安装和统一命令入口。

这使项目可以把“持续模拟”留给确定性系统，把有限的模型算力用在真正需要语言理解和角色表现的时刻。

## 适合什么项目

- 基于 [Evennia](https://www.evennia.com/) 的 MUD、多人文字 RPG、AI 沙盒或持续世界。
- 希望 NPC 具备记忆、世界知识、日程与事件感知，而不是每轮只看一段临时 prompt。
- 希望同时支持 LM Studio 等本地服务和托管的 OpenAI-compatible API。
- 希望模型输出可追踪、可限流、可恢复，并由服务端规则决定最终能否执行。

## 架构

```mermaid
flowchart LR
    Player["玩家输入 / Builder 命令"] --> Stack["LLMStackCmdSet"]
    World["世界时间与游戏事件"] --> Activity["activity"]
    Stack --> Store["llmstore"]
    Stack --> Brain["crawlerbrain"]
    Stack --> Agent["llmagent"]
    Brain -->|"日常行动"| Activity
    Activity -->|"场景与近期事件"| Store
    Activity -.->|"可选事件唤醒"| Agent
    Store -->|"带预算和来源的上下文"| Agent
    Agent -->|"受限意图 / RP patch"| Brain
    Agent -->|"发言与活动事件"| Activity
    Agent -->|"受控记忆写入"| Store
```

核心原则是：

1. **上下文优先**：模型看到的内容由 provider 链统一组装，并保留选择原因与预算轨迹。
2. **确定性系统托底**：普通生活循环不依赖 LLM 在线，也不会因模型不可用而让整个世界停摆。
3. **模型输出不等于世界事实**：LLM 只能提出允许的意图或有限 patch，最终由服务端校验和执行。
4. **可观察、可恢复**：请求有限流和超时；可选 RP 唤醒使用持久队列，可在重启后继续处理。

## 组件

当前总栈版本为 **`0.9.1rc1`**。宿主可以通过 `llmagent.generation_queue.GenerationQueue` 为模型请求设置共享并发数和先进先出队列。队列会等待实际传输结束后才释放已取消请求占用的名额。

happyVC 持权的 Stack 组件按 [MIT](LICENSE) 授权，依赖遵循各自的条款。

总栈包含可组合上下文、宿主驱动认知与通用心理评分核心。
安装不会自动接管游戏行为。见 [V0.8.0 更新与升级说明](docs/UPDATE_V0.8.0.zh-CN.md)
及 [通用宿主接入指南](docs/HOST_RUNTIME_V0.8.md)。组件采用独立版本号：

| 包目录 | Python 包 / Django app | 当前版本 | 职责 |
| --- | --- | ---: | --- |
| `components/evennia_llm_stack` | `evennia-llm-stack` / 无 | `0.9.1rc1` | 安装器、设置接线、聚合 `LLMStackCmdSet` |
| `components/evennia_agency` | `evennia-agency` / `agency` | `0.3.0` | Motive、单一当前 Goal、异步尝试、Scene 结果与边缘记忆注入 |
| `components/evennia_llmstore` | `evennia-llmstore` / `llmstore` | `0.4.0` | 整条目上下文、只读检索、记忆、世界书与原 Blueprint |
| `components/evennia_activity` | `evennia-activity` / `activity` | `0.2.0` | 世界时钟、延迟活动、活动事件 |
| `components/evennia_crawlerbrain` | `evennia-crawlerbrain` / `crawlerbrain` | `0.2.1` | easyNPC utility AI、需求与行动评分、安全行动注册表、类型化执行器 |
| `components/evennia_llmagent` | `evennia-llmagent` / `llmagent` | `0.9.1rc1` | 统一模型注册表、宿主提案、请求诊断、LLMNPC、Scene Authority、Edge Memory 与持久会话 |
| `components/evennia_cognition` | `evennia-cognition` / `cognition`（可选） | `0.1.0` | 有证据的计划、经历整理、反思和版本化 Plan |
| `components/evennia_limbic` | `evennia-limbic` / 无 | `0.1.0` | 宿主规则驱动的纯 Python 心理评分与情绪衰减 |

## 主要能力

### 可组合上下文与宿主驱动认知（v0.8.0）

`llmstore.runtime` 按状态组合独立信息域，支持必选绑定、整条目预算、连续历史、
权限检查、去重、冻结与版本重核。`llmagent.host_runtime` 将模型输出限制为
合法候选提案或台词字符串，所有世界变化仍交给宿主命令和领域规则。

可选的 `cognition` 提供 plan/consolidate/reflect、私人记忆与证据游标、
过期计划保护、失败恢复和结果重放。宿主实现 `CognitionHost` 并驱动自己的调度，
默认关闭且不安装新心跳。`limbic` 只提供评分、选择和衰减纯函数，
不附带人物、世界观、游戏时间或任何学院专属规则。

请求诊断保留有界的实际提交消息；预览不等于历史请求，提交不等于模型成功。
新接口均为显式接入，未迁移宿主继续使用原 Blueprint、LLMNPC 与 Hindsight 路径。
完整边界、迁移和验证见 [V0.8.0](docs/UPDATE_V0.8.0.zh-CN.md)。

### 数据库驱动的统一模型注册表（v0.4.4）

`llmagent.registry` 以用途而不是调用点解析模型。Endpoint 只保存凭据别名，
Preset 保存规范化生成参数，TaskRoute 与按 NPC 覆盖负责用途路由；密钥继续留在
本机 `LLMAGENT_CREDENTIALS`。迁移不会自动接管旧配置，管理员必须先运行
`evennia llmregistry bootstrap --plan`，审核后再用 `--apply`。架构与升级步骤见
[模型注册表架构](docs/MODEL_REGISTRY_ARCHITECTURE.zh-CN.md) 和
[v0.4.4 本地升级指南](docs/LOCAL_UPDATE_V0.4.4.zh-CN.md)。

### 可追踪的上下文引擎

`llmstore` 将角色、目标 NPC、地点、当前输入、活动状态、近期事件、关系 provider、世界书和记忆组装为有预算的上下文。Context Blueprint 可以按 purpose 配置 Provider 顺序、逐块预算、总预算、System Prompt 和 Prompt Prefix，并通过 `llmcontext` 进行审计与回滚。`context/why` 可以查看条目为什么被选中，便于排查“模型为什么知道或不知道某件事”。

世界书支持 `llmstore.pack.v1` 导入，并提供作用域、可见性、触发词、优先级、插入位置和记忆状态等字段，适合把通用组件与项目专属设定分开维护。

### 低成本自主 NPC

`crawlerbrain` 使用 utility AI 对已注册的安全行动评分。它适合处理移动、休息、观察、社交需求和项目自定义日程等高频行为，不要求每个 NPC 持续占用一个模型会话。

项目可以通过 `CRAWLERBRAIN_ACTION_MODULES` 注册自己的行动目录；模型和 Builder 只能引用注册过的行动，而不是执行任意 Evennia 命令。

宿主项目还可以禁用不适合自身世界观的需求或行动，按游戏小时配置需求漂移，为不同状态设置漂移覆盖，并用 policy overlay 对具体行动施加乘数。移动决策会尊重出口的 `traverse` lock 与 `crawler_exclude` 属性，并尽量避免立即折返。

### 世界时间与事实事件

`activity` 维护游戏时间、正在进行的活动、到期结算和近期事件。上下文引擎可以读取这些事实，其他系统也可以订阅事件，从而让 NPC 的语言反应和实际世界状态保持一致。

目标游戏可以通过 `ACTIVITY_RESOLVER_CLASS` 提供自己的 resolver 子类。活动结算会锁定运行记录，避免重复完成；宿主 resolver 出错时会写入带失败码的事实事件，而不是让整批到期任务停止。

### OpenAI-compatible LLMNPC

`llmagent` 使用 `/chat/completions` 风格接口，可连接本地 LM Studio、OpenAI、OpenRouter 或其他兼容服务。模型端点、预设、用途路由和 PurposePolicy 统一存入注册表；NPC 档案不再承担 provider 配置。

模型请求使用 Twisted 非阻塞 HTTP，并提供：

- 全局并发上限与等待队列上限。
- 每个 NPC 单请求约束，避免同一角色发生并发状态竞争。
- 排队超时、请求超时和总 deadline。
- `json_schema → json_object → none` 的兼容回退。
- 强制的 `decision.repair` 用途，以及一次受限的结构化输出修复。
- 对 reasoning 字段与最终可执行内容的严格分离。

### LLM 中心的长期 Agency（v0.5.0）

`evennia-agency` 保存 Motive、一个当前可验证 Goal、最近权威结果和异步尝试。
LLM 每次只选择一个注册 ActionSpec，并可决定 `keep / complete / replace /
abandon`；不构造 Plan 图。宿主 GoalChecker 只读检查世界状态，只有 Checker
返回 true 才能完成目标。修订号、中断事实、单飞请求和迟到回调拒绝支持跨长时间
游戏流程反复换方法。

### 场景权威与不对称观察（v0.6.0）

`llmagent.scene` 将多人一帧拆成复合输入、宿主权威 Resolution、按观察者投影的
View、分组渲染和每人 Receipt。间谍可以只获得声音而不被敌人看见；动态加入者
从下一 Beat 才能提交。LLM 不决定可见性、身份或世界结果。

### Hindsight 边缘记忆与世界 Epoch（v0.7.0）

睡眠、里程碑和低负载触发器把 NPC 自己的 Receipt/ActivityEvent 写入持久
Retain Outbox，再异步发送给独立 Hindsight Sidecar。Recall 先预取到当前
MemorySpace，之后才以有预算、带证据引用的 Memory ContextBlock 进入 Agency；
同步 ContextProvider 不发 HTTP。

MemorySpace 按 Game、Epoch、Backend 和稳定主体 UUID 隔离。数据库外 Epoch
Guard 能发现只回滚数据库却没有切换时间线的错误并关闭 Recall/Retain。
`fresh / core_only / selected` 继承会在新 Bank 生成带来源的新文档；旧 Bank
保持可审计但默认不可查询。Hindsight 离线时系统使用“无长期记忆”继续游戏，
不会回退到旧本地记忆实现。部署、备份和回档流程见
[Hindsight 与 MemoryEpoch 运维手册](docs/HINDSIGHT_V0.7_OPERATIONS.zh-CN.md)。

### 可选的持久多轮会话（v0.4.3）

`llmagent.conversation` 把原子 `sayto` 扩展为可拒绝、可恢复且必然结束的双人会话。邀请、参与者、正式轮次和待执行请求都持久化；数据库唯一约束、revision、幂等键和行锁防止一人同时参加两场会话或重启后重复生成同一轮。

玩家可使用 `talk`、`talk/accept`、`talk/reject`、`talk/status` 和 `talk/leave`。在活跃会话中，`sayto` 会写入正式 ConversationTurn；不在会话中时继续沿用旧单次响应行为。宿主通过 `ConversationPolicy` 决定候选、接受/拒绝和中断条件，通过类型化 CrawlerBrain handler 发起自主邀请。通用安装默认关闭该能力。

完整接口、协议、设置和安全边界见 [v0.4.3 会话架构](docs/CONVERSATION_ARCHITECTURE.zh-CN.md)。

### 可选的 RP 第三方状态权威（v0.4.3）

`llmagent.rp_authority` 将每一拍拆成 Actor Proposal、服务器规则/D20
Resolution、原子事实提交和只读 Narrative Emission。角色文本只是提案；只有
Resolver 可以改变权威状态，Renderer 只能表达已经提交且对当前观察者可见的
事实。异步 Proposal 请求具有 `pending/completed/fallback/timed_out/stale`
审计状态，截止时间前不会被 Heartbeat 提前锁帧。

宿主通过 `RPStateAuthorityAdapter`、`RPActionResolver` 和
`lifecycle_policy="host_managed"` 接入自己的状态字段、合法动作与活动结束
条件。Stack 不预设宿主的成员等级、场景阶段、装备、生理或关系字段；这些始终
由游戏层声明，并作为有界的宿主上下文传入。

### 可选的持久 RP 编排（v0.4.1）

开启 RP 编排后，高价值玩家输入或活动事件会进入持久唤醒队列。系统支持事件合并、直接请求优先级、过期控制、重启恢复和循环保护。

LLM 可以更新短期角色扮演方向、提出受限日程 patch、建立可执行承诺，或根据真实 `ActivityEvent` 提交“经验候选”。它不能直接修改关系值、硬锚点或世界事实；长期记忆候选还需要 Builder 明确晋升。

该能力默认关闭，确保普通安装保持兼容行为。

### 历史本地长期记忆（v0.4.2）

`llmagent.memory` 将“申请、生成、确认、提交”拆成持久状态机。宿主可以在睡眠等低干扰时机只写入申请；后台 heartbeat 仅在普通 RP dispatcher 完全空闲时调用共享模型，且记忆并发固定为 1。模型输出必须引用本次快照中的真实 `ActivityEvent`，否则整批失败且不写入。

`auto` 模式只会整批提交置信度不低于阈值的事件、承诺、稳定偏好和关系事实；其余结果进入 Builder 审核。生成条目固定为 `LLM_ONLY` 的 `memory_event` / `memory_summary`，不会覆盖角色设定、世界书或导入条目。通用安装默认关闭记忆功能并使用 `review` 写入模式。

该实现保留用于历史数据读取和代码审计，但 v0.7.0 安装器不再接线其命令或
heartbeat，也不会在 Hindsight 故障时启用它。

## 宿主项目适配

安装器会写入中性默认值。需要项目化时，可在目标游戏设置中先定义这些字段；重复运行安装器会保留已有值：

```python
ACTIVITY_RESOLVER_CLASS = "world.activities.GameActivityResolver"

CRAWLERBRAIN_NPC_TYPECLASS = BASE_CHARACTER_TYPECLASS
CRAWLERBRAIN_DISABLED_NEEDS = ("thirst",)
CRAWLERBRAIN_DISABLED_ACTION_IDS = ("needs.drink",)
CRAWLERBRAIN_NEED_DRIFT_PER_GAME_HOUR = {
    "hunger": 4.0,
    "energy": -5.0,
    "social": -2.0,
    "fun": -1.5,
    "stress": 0.0,
}
CRAWLERBRAIN_STATE_DRIFT_OVERRIDES = {
    "lying down": {"energy": 0.0},
}
CRAWLERBRAIN_EVENT_ONLY_INCREASE_NEEDS = ("stress",)
```

不设置 `CRAWLERBRAIN_NEED_DRIFT_PER_GAME_HOUR` 时，组件保留原有按分钟漂移行为，便于旧项目升级。

## 环境要求

当前包元数据声明以下兼容范围；发布者和接入项目仍应在自己的运行环境中验证：

- Python `>=3.11,<3.15`
- Evennia `>=4.0`
- 一个使用标准 `server/conf/settings.py` 与 `commands/default_cmdsets.py` 结构的 Evennia 游戏目录
- 运行安装器时，应激活目标游戏实际使用的 Python 环境

仓库包含 Windows `.cmd` 入口；安装器本身是 Python，也可以在 Linux 或 macOS 上直接运行。

## 快速开始

### 1. 克隆并预览安装改动

```powershell
git clone https://github.com/happyVC/evennia-llm-stack.git
cd evennia-llm-stack

.\install-llm-stack.cmd --game-dir "D:\games\mygame" --dry-run
```

### 2. 安装、迁移并检查

```powershell
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --migrate --check
```

Linux/macOS 或希望直接调用 Python 时：

```bash
python components/evennia_llm_stack/install_llm_stack.py \
  --game-dir /path/to/mygame \
  --migrate \
  --check
```

如果游戏有自己的 CrawlerBrain 行动模块：

```powershell
.\install-llm-stack.cmd `
  --game-dir "D:\games\mygame" `
  --crawler-action-module world.my_crawler_actions `
  --migrate `
  --check
```

安装器会以 editable 模式安装仓库内的六个本地包，并给目标项目接入：

- `INSTALLED_APPS`：`llmstore`、`activity`、`crawlerbrain`、`llmagent`、`agency`
- `GLOBAL_SCRIPTS`：activity、crawlerbrain、RP、Conversation、Scene、Agency 与 Edge Memory 心跳
- 中性的 CrawlerBrain 内置行动，以及 RP/Conversation/Scene/Agency provider 与 subscriber 接线
- `CharacterCmdSet` 中的聚合命令集 `LLMStackCmdSet`

安装器不会自动加载宿主行动、人物设定、世界书或关系实现；这些必须通过命令行
参数、settings hook、Context Blueprint 或 pack 显式注册。

安装器只替换自己维护的标记块；重复运行可用于同步升级后的接线。已有项目仍建议先提交或备份 `settings.py` 与 `default_cmdsets.py`，并先运行 `--dry-run`。

## 配置模型服务

在目标游戏的 `server/conf/settings.py` 中声明凭据别名和宿主注册表：

```python
LLMAGENT_CREDENTIALS = {"lmstudio.local": "lm-studio"}
LLMAGENT_PROVIDER_ADAPTERS = {}
LLMAGENT_REGISTRY_DEFAULTS_PROVIDER = "world.game_llm_registry.GameRegistryDefaults"

LLMAGENT_MAX_IN_FLIGHT = 4
LLMAGENT_MAX_QUEUE = 12
LLMAGENT_QUEUE_TIMEOUT = 8
LLMAGENT_TOTAL_DEADLINE = 60
```

Endpoint、Preset、Route 和 PurposePolicy 由 `GameRegistryDefaults` 声明并经
`llmregistry/bootstrap` 审核写入数据库。不要把真实云端 API key 提交到 Git。
Builder 通过注册表修改用途或角色级路由：

```text
llmregistry/profile Guide = npc.direct:game.dialogue.long
llmpolicy/set npc.direct = temperature=0.35; max_tokens=30000; parallel_group=realtime; priority=90; total_deadline_seconds=300
llmnpc/status Guide
```

## 常用游戏命令

```text
# 上下文、记忆与世界书
context [target]
context/why [target]
remember <text>
remember/about <target> = <text>
lore/search <query>
lore/show <id>
lore/import <path>

# 时间与活动
clock
activity/list
activity/start <key> [target] [= note]

# 低成本自主 NPC
crawler/status <npc>
crawler/tick [npc]

# LLMNPC
sayto <npc> = <message>
llmnpc/react <npc> = <message>
llmnpc/status <npc>
```

Builder 在启用 RP 编排后还可以使用 `llmnpc/rpstate`、`llmnpc/wakes`、`llmnpc/decision`、`llmnpc/commitments`、`llmnpc/experiences`、`llmnpc/promote` 和 `llmnpc/queue` 进行诊断与审核。

## 从游戏代码调用

游戏模块应优先调用各组件的 `tools` facade，而不是导入命令类或直接绕过服务层。例如：

```python
from llmstore.tools import tools as llmstore_tools

result = llmstore_tools.assemble_context(
    character=character,
    target=npc,
    input_text="玩家当前输入",
    mode="npc_reaction",
    token_budget=1600,
)

prompt_context = result.text
selection_trace = result.trace.render()
```

`llmagent` v0.4 起的模型调用 API 返回 Twisted `Deferred`；自定义服务端代码需要通过 callback/errback 或 `yield` 消费异步结果。

## 启用 RP 编排

请先配置目标游戏的 ActionSpec 目录、策略和必要的世界 hook，再开启：

```python
RP_ORCHESTRATION_ENABLED = True
RP_EVENT_ROUTER_ENABLED = True
RP_HEARTBEAT_INTERVAL = 2
RP_SCHEDULER_MAX_STARTS_PER_PUMP = 2
```

不需要持久事件唤醒时，请保持默认的 `False`。

## 按服务设置连接复用

默认继续复用 HTTP 连接。若某个兼容服务在同一客户端连续调用时频繁立即断开，可在宿主的 Django 设置中仅列出受影响的 `base_url`。例如，本机 Basalt 监听 8081 时可以配置

```python
LLMAGENT_HTTP_CLOSE_BASE_URLS = ("http://127.0.0.1:8081/v1",)
```

重启宿主后，新建的 `OpenAICompatibleClient` 和 `StrictHostClient` 对匹配地址使用非持久连接。地址须包含实际 API 路径，省略末尾的 `/chat/completions`。忽略末尾斜线后按字符串全值匹配，不自动匹配其他主机、端口、路径或模型名。传入非空字符串组成的列表、元组或集合。移除设置或设为空元组即可恢复默认行为。

此设置仅作用于内置 HTTP 传输。宿主注入的 `agent` 仍由宿主管理。不要把它放入模型请求体或 `provider_options`。关闭复用会增加建连开销，不增加 POST 重试，不改变并发数、输出格式和模型采样。

## 验证

在 Stack 仓库根目录，可对一个已提交的版本运行组件回归、安装器检查，并生成源码 ZIP、组件 wheels、验证摘要和 SHA-256。需要 Git，以及已安装 Evennia、pip、wheel 和 setuptools（77.0.3 或更新）的 Python 环境。输出目录按版本分开保存。

```powershell
python tools/prepare_release.py --ref HEAD --output dist/v0.9.1-rc.1
```

在目标游戏目录运行：

```powershell
evennia migrate
evennia check
evennia test --settings settings.py activity llmstore crawlerbrain llmagent agency
```

v0.7.0 的发布验证覆盖六个组件、完整迁移链、安装器 dry-run、系统检查以及
提示词中性化回归。具体测试数量和环境记录见
[`docs/UPDATE_V0.7.0.zh-CN.md`](docs/UPDATE_V0.7.0.zh-CN.md)。这些结果只证明
共享 Stack 基线；接入自己的 action module、关系 hook、Context Blueprint 和
世界书后，仍应在目标游戏中重新运行检查。

## 安全与设计边界

- 这是第三方 Evennia 组件栈，不是 Evennia 官方 contrib，也不修改 Evennia 核心。
- 本仓库不附带模型；模型许可、API 成本、内容安全和数据隐私由部署者负责。
- LLM 输出应始终视为不可信输入。组件会校验结构和允许的意图，目标游戏仍需为项目行动实现权限与状态检查。
- 游戏专属设定、关系系统、行动目录和世界书 pack 应放在目标游戏内，通过 settings、provider 或导入接口接入。

## 文档

- [中文完整使用说明书：环境、安装、配置、六组件操作与排障](docs/USER_MANUAL.zh-CN.md)
- [组件开发与上下文引擎参考](components/evennia_llm_stack/README.zh.md)
- [版本更新记录](RELEASE_NOTES.md)
- [v0.7.0 更新与验收记录](docs/UPDATE_V0.7.0.zh-CN.md)
- [Hindsight 与 MemoryEpoch 运维手册](docs/HINDSIGHT_V0.7_OPERATIONS.zh-CN.md)
- [v0.4.2 本地升级说明](docs/LOCAL_UPDATE_V0.4.2.zh-CN.md)
- [v0.4.2 云端部署与发布说明](docs/CLOUD_UPDATE_V0.4.2.zh-CN.md)
- [v0.4.1 本地升级说明](docs/LOCAL_UPDATE_V0.4.1.zh-CN.md)
- [v0.4.1 云端部署与发布说明](docs/CLOUD_UPDATE_V0.4.1.zh-CN.md)
- 组件说明：[`llmstore`](components/evennia_llmstore/README.md) · [`activity`](components/evennia_activity/README.md) · [`crawlerbrain`](components/evennia_crawlerbrain/README.md) · [`llmagent`](components/evennia_llmagent/README.md)

## 项目定位

Evennia LLM Stack 不试图用大模型替代整个游戏服务器。它提供的是一条清晰的集成边界：世界状态仍由 Evennia 和确定性规则掌握，LLM 负责理解语境、生成角色化表达，并在受控范围内提出下一步意图。
