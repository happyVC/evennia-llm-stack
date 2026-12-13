# Evennia LLM Stack 组件开发与上下文引擎参考

> 如果你要从空环境开始安装、配置和使用整套插件，请先阅读仓库的 [`docs/USER_MANUAL.zh-CN.md`](../../docs/USER_MANUAL.zh-CN.md)。本文保留为组件边界、上下文选择算法和扩展示例的开发参考。

> 当前聚合版本为 `0.9.1rc1`。统一模型注册表、Agency、Scene Authority 与
> Hindsight Edge Memory 的发布边界分别见仓库 `docs/` 下的架构和版本文档。

v0.7.0 安装器只接入中性 Stack 能力，不会自动执行模型注册表 Bootstrap，
也不会加载任何宿主项目的行动模块。目标游戏必须先审核
`evennia llmregistry bootstrap --plan`，再 Apply；项目行动通过
`--crawler-action-module` 显式注册。

本文档说明从多 NPC 实测项目中提炼出来的可复用 Evennia LLM 组件栈。它面向两个场景：

- 在新的 Evennia 项目里一键安装并调用这套能力。
- 维护、扩展上下文引擎、记忆/世界书、LLM NPC、easyNPC 行动层和活动时钟。

当前组件栈包含八个本地包：

| 包目录 | Python 包名 | Django app | 职责 |
| --- | --- | --- | --- |
| `evennia_llm_stack` | `evennia-llm-stack` | 无 | 一键安装器和聚合 `LLMStackCmdSet` |
| `evennia_llmstore` | `evennia-llmstore` | `llmstore` | 上下文引擎、记忆、世界书、pack 导入 |
| `evennia_activity` | `evennia-activity` | `activity` | 世界时钟、延迟活动、活动事件 |
| `evennia_crawlerbrain` | `evennia-crawlerbrain` | `crawlerbrain` | easyNPC utility AI、行动评分、安全指令、类型化执行器 |
| `evennia_llmagent` | `evennia-llmagent` | `llmagent` | LLM NPC 反应层、持久多轮会话、意图解析、NPC 行动应用 |
| `evennia_agency` | `evennia-agency` | `agency` | 长期动机、可验证目标与宿主行动提案 |
| `evennia_cognition` | `evennia-cognition` | `cognition` | 宿主驱动的计划、记忆整理与反思 |
| `evennia_limbic` | `evennia-limbic` | 无 | 心理评分与情绪衰减 |

依赖方向是：

```mermaid
flowchart LR
    User["玩家/Builder 命令"] --> Stack["LLMStackCmdSet"]
    Stack --> Store["llmstore 上下文引擎"]
    Stack --> Activity["activity 活动与事件"]
    Stack --> Brain["crawlerbrain easyNPC"]
    Stack --> Agent["llmagent LLMNPC"]
    Agent --> Store
    Agent --> Activity
    Agent --> Brain
    Agency["agency 长期目标"] --> Agent
    Agency --> Activity
    Brain --> Activity
    Store -.可选.-> Activity
    Store -.可选 hook.-> Relations["宿主关系格式化器"]
```

## 一、各个模块的项目说明

### 1. `evennia_llm_stack`：安装器和统一入口

位置：

- `components/evennia_llm_stack/install_llm_stack.py`
- `components/evennia_llm_stack/evennia_llm_stack/installer.py`
- `components/evennia_llm_stack/evennia_llm_stack/cmdsets.py`

它不存游戏数据，也不是 Django app。它负责两件事：

1. 用当前 Python 环境把本地组件按 editable 模式安装进去。
2. 给目标 Evennia 游戏自动补 `settings.py` 和 `commands/default_cmdsets.py` 接线。

安装器会处理：

- `INSTALLED_APPS` 加入 `llmstore`、`activity`、`crawlerbrain`、`llmagent`、`agency`。
- `GLOBAL_SCRIPTS` 加入 activity、crawlerbrain、RP、Conversation、Scene、Agency 和 Edge Memory heartbeat。
- `CRAWLERBRAIN_ACTION_MODULES` 只加入中性基础行动模块；宿主和 Activity actions 显式追加。
- 模型注册表、Context Blueprint 和中性 prompt 接线。
- 持久会话的中性默认设置、Context Provider、事件桥和 CrawlerBrain handler；两个会话开关默认关闭。
- `CharacterCmdSet` 加入一个聚合命令集：`LLMStackCmdSet`。

`LLMStackCmdSet` 内部加载七个功能 cmdset：

```python
from agency.commands import AgencyCmdSet
from llmagent.edge_memory.commands import EdgeMemoryCmdSet
from llmagent.scene.commands import SceneAuthorityCmdSet
from activity.commands import ActivityCmdSet
from crawlerbrain.commands import CrawlerBrainCmdSet
from llmagent.commands import LLMAgentCmdSet
from llmstore.commands import LLMStoreCmdSet
```

这样目标项目只需要一个命令入口：

```python
from evennia_llm_stack.cmdsets import LLMStackCmdSet

self.add(LLMStackCmdSet)
```

### 2. `llmstore`：上下文引擎、记忆和世界书

这是整个栈的核心。它负责把玩家、NPC、场景、活动事件、关系、世界书和记忆拼成 LLM 可读上下文。

核心文件：

| 文件 | 作用 |
| --- | --- |
| `llmstore/models.py` | `LLMStore` 数据表，保存记忆、lore、规则、系统块 |
| `llmstore/context.py` | `ContextEngineV2`、provider 链、上下文块渲染 |
| `llmstore/selection.py` | 条目选择器，负责评分、过滤、token 预算 |
| `llmstore/services.py` | 创建、搜索、去重、自动记忆写入 |
| `llmstore/importers.py` | 导入 `llmstore.pack.v1` |
| `llmstore/schemas.py` | pack 结构校验和规范化 |
| `llmstore/tools.py` | 对游戏代码稳定开放的 facade |
| `llmstore/commands.py` | 玩家和 Builder 命令 |

`LLMStore` 的主要数据概念：

| 字段组 | 说明 |
| --- | --- |
| `entry_type` | 条目类型：`memory_event`、`memory_summary`、`manual_note`、`world_lore`、`location_lore`、`character_lore`、`faction_lore`、`rule_lore`、`system` |
| `source_type` | 来源：`observed`、`authored`、`inferred`、`imported` |
| `status` | 是否可用：`active`、`disabled`、`archived` |
| `visibility` | 可见性：`private`、`shared`、`room`、`staff`、`llm_only` |
| `scope` | 作用域：`global`、`account`、`character`、`npc`、`room`、`area`、`faction`、`conversation` |
| `keys` / `secondary_keys` | 触发词，决定条目是否和当前请求相关 |
| `match_mode` | 匹配方式：`any`、`all`、`regex`、`semantic`，当前选择器实际实现 `any`、`all`、`regex` |
| `priority` / `importance` | 排序权重，越高越容易进入上下文 |
| `token_estimate` | 条目 token 预算成本；不填时用简易估算 |
| `include_in_context` | 是否允许被上下文引擎选入 |
| `insertion_mode` | 输出槽位：`system_block`、`lore_block`、`memory_block`、`before_prompt`、`after_prompt` |
| `character` / `actor` / `target` / `location` | 与 Evennia 对象的关联 |
| `memory_state` | 记忆状态：`raw`、`summarized`、`pinned`、`superseded`、`forgotten` |

命令面：

```text
context
context <target>
context/why <target>
remember <text>
remember/about <target> = <text>
lore/search <query>
lore/show <id>
lore/create <title> = <body>
lore/keys <id> = key1, key2
lore/scope <id> = global|room|character|faction
lore/enable <id>
lore/disable <id>
lore/import <path>
lore/demo
```

代码面优先使用 facade：

```python
from llmstore.tools import tools as llmstore_tools

result = llmstore_tools.assemble_context(
    character=character,
    target=npc,
    input_text="我要问他昨晚的事",
    mode="npc_reaction",
)

text = result.text
trace = result.trace.render()
```

### 3. `activity`：世界时钟、延迟活动和事件记录

`activity` 给上下文引擎提供“当前时间、正在做什么、最近发生了什么”。`llmagent` 也用它把 NPC 发言记录成可广播、可查询的活动事件。

核心文件：

| 文件 | 作用 |
| --- | --- |
| `activity/models.py` | `ActivityClock`、`ActiveActivity`、`ActivityEvent` |
| `activity/definitions.py` | 活动定义注册表，比如 `rest`、`study`、`chat` |
| `activity/tools.py` | 活动 facade，启动、完成、取消、事件查询 |
| `activity/scripts.py` | `ActivityHeartbeatScript`，驱动世界时间 |
| `activity/commands.py` | `clock` 和 `activity/...` 命令 |
| `activity/crawler_actions.py` | 提供给 crawlerbrain 的活动行动示例 |

命令面：

```text
clock
activity
activity/list
activity/start <key> [target] [= note]
activity/stop [id]
activity/events
activity/advance <seconds>   # Builder
```

常用 API：

```python
from activity.tools import tools as activity_tools

activity_tools.start_activity(actor=character, activity_key="study")
events = activity_tools.complete_due()
activity_tools.create_event(
    event_type="scene_note",
    actor=npc,
    location=npc.location,
    body="Guide lowers his voice.",
)
```

### 4. `crawlerbrain`：easyNPC utility AI 行动层

`crawlerbrain` 是非实时 LLM 驱动的 low-cost NPC 行动系统。它不直接让模型操控世界，而是用 `ActionSpec`、需求值、权重、冷却、affordance 和安全指令决定 easyNPC 下一步做什么。

核心文件：

| 文件 | 作用 |
| --- | --- |
| `crawlerbrain/models.py` | `EasyNPCProfile` 持久化状态 |
| `crawlerbrain/actions/schema.py` | `ActionSpec`、`ScoringSpec`、`ExecutionSpec` |
| `crawlerbrain/actions/registry.py` | 从 `CRAWLERBRAIN_ACTION_MODULES` 加载行动模块 |
| `crawlerbrain/utility.py` | 行动评分与选择 |
| `crawlerbrain/brain.py` | 决策与执行管线 |
| `crawlerbrain/llm_editor.py` | LLM/Builder 安全 patch |
| `crawlerbrain/tools.py` | facade |
| `crawlerbrain/commands.py` | Builder 命令 |

`EasyNPCProfile` 重要字段：

- `needs`：饥饿、口渴、能量、社交、压力等需求值。
- `traits`：性格或行为倾向。
- `action_weights`：对行动的人工权重修正。
- `daily_plan`：LLM 或 Builder 给出的计划说明。
- `goal_stack` / `current_goal`：显式目标。
- `pinned_directives`：短期安全指令，比如让 NPC 下一 tick 执行 `look`。
- `cooldowns`：行动冷却。
- `last_scores`：上次评分结果，排障时很有用。
- `current_activity_id`：如果行动启动了 `activity`，这里记录活动 id。

命令面：

```text
crawler/setup
crawler/status <npc>
crawler/tick [npc]
crawler/pin <npc> = <command>
crawler/actions [tag]
crawler/needs <npc>
crawler/setneed <npc> <need> = <value>
crawler/weight <npc> <action_id> = <value>
crawler/patch <npc> = <json>
crawler/plan <npc>
crawler/scores <npc>
crawler/clear <npc> = goals|pins|cooldowns|scores|error
```

常用 API：

```python
from crawlerbrain.tools import tools as crawler_tools

crawler_tools.ensure_profile(npc, behavior="wanderer")
crawler_tools.set_need(npc, "hunger", 90)
crawler_tools.set_action_weight(npc, "needs.sleep", 2.0)
crawler_tools.tick(npc=npc)
```

### 5. `llmagent`：LLM NPC 反应层

`llmagent` 是服务器内的 LLMNPC 层。它读取 `llmstore` 上下文，调用 OpenAI-compatible 接口，让模型返回一个受限 JSON 意图，再把意图应用成 Evennia 世界中的安全行为。

核心文件：

| 文件 | 作用 |
| --- | --- |
| `llmagent/models.py` | `LLMAgentProfile`，保存模型、persona、允许意图 |
| `llmagent/client.py` | OpenAI-compatible chat client |
| `llmagent/protocol.py` | JSON 意图结构、解析、修复 prompt |
| `llmagent/tools.py` | 组 prompt、调用模型、应用意图 |
| `llmagent/commands.py` | `sayto`、`llmnpc/...` |

允许意图：

| 意图 | 效果 |
| --- | --- |
| `say` | NPC 对当前地点说话 |
| `sayto` | NPC 对目标说话 |
| `remember` | 写入一条 `llmstore` 记忆 |
| `start_activity` | 让 NPC 启动一个 `activity` |
| `pin_easy` | 给同房间 easyNPC 下发 `crawlerbrain` 安全指令 |
| `none` | 不采取动作 |

命令面：

```text
sayto <target> = <text>
llmnpc/status <npc>
llmnpc/react <npc> = <text>
llmnpc/setup <npc> = <persona>
```

注意：触发 LLMNPC 反应的是 `sayto <NPC> = <message>`，普通 `say` 不走这个路径。

## 二、操作方法，重点是上下文引擎

### 1. 一键安装到目标项目

推荐入口是仓库根下的 `.cmd` 包装器：

```powershell
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --migrate --check
```

如果目标项目需要额外 crawlerbrain 行动模块：

```powershell
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --crawler-action-module world.my_crawler_actions --migrate --check
```

常用参数：

| 参数 | 用途 |
| --- | --- |
| `--game-dir <path>` | 目标 Evennia 游戏目录 |
| `--components-dir <path>` | 组件目录，默认自动取当前安装器上级目录 |
| `--crawler-action-module <module>` | 追加 crawlerbrain 行动模块，可重复传 |
| `--no-pip` | 不执行 editable 安装，只改项目接线 |
| `--no-settings` | 不修改 `server/conf/settings.py` |
| `--no-cmdset` | 不修改 `commands/default_cmdsets.py` |
| `--migrate` | 安装后执行 `evennia migrate` |
| `--check` | 安装后执行 `evennia check` |
| `--dry-run` | 只显示会做什么，不写入、不执行命令 |

安装器写入的区块带有标记：

```python
# BEGIN EVENNIA LLM STACK
# END EVENNIA LLM STACK
```

以及：

```python
# BEGIN EVENNIA LLM STACK IMPORTS
# END EVENNIA LLM STACK IMPORTS

# BEGIN EVENNIA LLM STACK CMDSETS
# END EVENNIA LLM STACK CMDSETS
```

重复运行安装器会替换这些标记区块，因此可以安全更新配置。

### 2. 安装后的最小验证

在目标游戏目录运行：

```powershell
python -B -m evennia test --settings settings.py activity llmstore crawlerbrain llmagent agency
python -B -m evennia check --settings settings.py
```

启动或 reload 后，在游戏里检查：

```text
help context
clock
activity/list
context
context/why me
lore/demo
lore/search Memory
```

如果命令不存在，先查三件事：

1. 当前 Python 环境是否安装了 editable 包。
2. `commands/default_cmdsets.py` 是否加了 `LLMStackCmdSet`。
3. Evennia 是否已经 `reload` 或重启。

### 3. 上下文引擎的运行流程

上下文引擎入口一般是：

```python
from llmstore.tools import tools as llmstore_tools

result = llmstore_tools.assemble_context(
    character=caller,
    account=caller.account,
    location=caller.location,
    target=target,
    input_text="玩家刚才输入的文本",
    command_name="sayto",
    token_budget=1600,
    mode="character_basic",
)
```

内部流程：

1. `LLMStoreTools.assemble_context` 构造 `ContextRequest`。
2. `ContextAssembler` 检查 `mode`，当前允许 `character_basic` 和 `npc_reaction`。
3. `ContextEngineV2` 按 provider 顺序收集 `ContextBlock`。
4. `LLMStoreProvider` 调用 `ContextSelector` 从数据库选择条目。
5. 所有 block 用空行拼成 `ContextResult.text`。
6. 选择和拒绝原因记录在 `ContextResult.trace`。

默认 provider 顺序：

| 顺序 | Provider | 输出 block | 内容 |
| --- | --- | --- | --- |
| 1 | `CharacterProvider` | `[character]` | 当前角色名和账号 |
| 2 | `CharacterStateProvider` | `[character_state]` | 仅输出 Blueprint `options.fields` 或 `LLMSTORE_CHARACTER_STATE_FIELDS` 明确允许的项目状态；支持嵌套字典路径 |
| 3 | `LocationProvider` | `[location]` | 当前地点名和描述 |
| 4 | `ActivityProvider` | `[scene]` | 当前游戏时间、正在进行的活动、最近活动事件 |
| 5 | `TargetProvider` | `[target]` | 目标对象名和描述 |
| 6 | `RelationProvider` | `[relations]` | 仅在 `LLMSTORE_RELATION_FORMATTER` 显式配置时输出宿主关系摘要 |
| 7 | `LLMStoreProvider` | `[lore]`、`[memory]`、`[system]` | 从 `LLMStore` 选择出的世界书/记忆/系统条目 |
| 8 | `InputProvider` | `[input]` | 当前输入文本 |

输出示例结构：

```text
[character] Active character
Name: Guide
Account: player1

[location] Current location
Name: Example Hub
Description: ...

[scene] Activity scene
Time: Day 1 08:00
Running activities: none
Recent activity events:
- none

[lore] Service desk hours
The service desk closes at 18:00.

[input] Current input
Where were you last night?
```

### 4. `ContextSelector` 如何选择条目

选择器先拿到：

```python
active_entries().filter(include_in_context=True)
```

也就是：

- `status == active`
- `expires_at` 为空或尚未过期
- `include_in_context == True`

随后逐条过滤：

| 情况 | 结果 |
| --- | --- |
| `visibility == staff` | 拒绝，理由 `staff-only` |
| `visibility == private` 且不属于当前角色 | 拒绝，理由 `private to another character` |
| `memory_state == forgotten` | 拒绝 |
| `memory_state == superseded` | 拒绝 |

如果没有被过滤，就计算相关性分数。基础分：

```text
priority * 10 + importance
```

额外加分：

| 条件 | 加分 |
| --- | --- |
| `always_on` | 直接接受，额外 `+1000` |
| scope 是 `character` 且 entry.character 是当前 character | `+220` |
| entry.target 是当前 target | `+200` |
| entry.location 是当前 location | `+180` |
| 记忆类条目的 actor 是当前 character | `+120` |
| 主触发词命中 | 每个 `+70` |
| 次触发词命中 | 每个 `+35` |
| `match_mode == all` 且全部 key 命中 | `+110` |
| `match_mode == regex` 且任一正则命中 | `+100` |
| global 条目有关键词命中 | 额外 `+20` |
| `memory_state == pinned` | `+200` |

排序顺序：

1. `score` 高的优先。
2. `priority` 高的优先。
3. `importance` 高的优先。
4. id 新的优先。

最后按 `token_budget` 装入上下文。条目的 token 成本：

- 如果 `token_estimate` 有值，使用它。
- 否则使用 `max(16, len(body.split()) * 2)`。

中文长文本通常没有空格，自动估算可能偏低。长中文条目建议手动设置 `token_estimate`，避免上下文塞得过满。

### 5. 触发词和中文条目编写要点

选择器的 haystack 包含：

- 当前 `input_text`
- 当前角色名
- target 名和 target 描述
- location 名和 location 描述
- `recent_events` 的 body

触发词来自：

- `keys`
- `secondary_keys`

匹配规则：

- 单字 CJK 触发词会被忽略，避免“门”“人”“学”这类词造成误触发。
- 2 个字符以内的短 ASCII key 需要精确 token 命中，例如 `ai` 不会随便命中 `chair`。
- 多字中文短语可以用包含关系命中，例如 `服务台`、`开放时间`。
- `match_mode=all` 要所有 key 都命中。
- `match_mode=regex` 会把 key 当正则表达式。

推荐写法：

```json
"tags": {
  "triggers": ["服务台", "开放时间", "办事时间"],
  "secondary": ["访问规则", "巡逻", "七点后"],
  "scope": "global"
}
```

不推荐：

```json
"tags": {
  "triggers": ["旧", "门", "A"],
  "scope": "global"
}
```

### 6. `llmstore.pack.v1` 编写和导入

最小 pack：

```json
{
  "schema": "llmstore.pack.v1",
  "module": "example_world",
  "language": "zh-CN",
  "entries": [
    {
      "id": "example_world.location.service_desk.hours",
      "type": "location_lore",
      "title": "服务台开放时间",
      "prompt": "服务台每天十八点结束接待。",
      "summary": "服务台十八点关闭。",
      "tags": {
        "triggers": ["服务台", "十八点", "关闭"],
        "secondary": ["值班人员", "许可"],
        "scope": "global"
      },
      "activation": {
        "mode": "any",
        "always_on": false
      },
      "placement": {
        "slot": "lore_block",
        "priority": 40,
        "importance": 70,
        "include_in_context": true
      },
      "source": {
        "type": "imported",
        "confidence": 1.0
      }
    }
  ]
}
```

导入：

```text
lore/import world/context_engine_v2_smoke_pack.json
```

或者在代码里：

```python
from llmstore.tools import tools as llmstore_tools

report = llmstore_tools.import_pack("world/my_lore_pack.json", caller=builder)
```

幂等规则：

- pack 里的 `id` 会被规范化为 `metadata.source_id`。
- 再次导入同一 `id` 会更新已有条目。
- 不会因为重复导入制造一堆相同世界书。

常见字段说明：

| pack 字段 | 写入模型字段 |
| --- | --- |
| `id` | `metadata.source_id` |
| `type` | `entry_type` |
| `title` | `title` |
| `prompt` | `body` |
| `summary` | `summary` |
| `tags.triggers` | `keys` |
| `tags.secondary` | `secondary_keys` |
| `tags.scope` | `scope` |
| `activation.mode` | `match_mode` |
| `activation.always_on` | `always_on` |
| `placement.slot` | `insertion_mode` |
| `placement.priority` | `priority` |
| `placement.importance` | `importance` |
| `placement.include_in_context` | `include_in_context` |
| `source.type` | `source_type` |
| `source.confidence` | `confidence` |
| `memory.state` | `memory_state` |

### 7. 上下文调试方法

最重要的调试命令是：

```text
context/why <target>
```

输出会分两段：

```text
Selected entries:
  #12 world_lore 服务台开放时间: primary key match (provider=llmstore slot=lore_block score=...)
Rejected entries:
  #7 world_lore 市场规则: not relevant to request (...)
```

如果条目没进上下文，按这个顺序查：

1. `status` 是否为 `active`。
2. `include_in_context` 是否为 `True`。
3. `expires_at` 是否已过期。
4. `visibility` 是否被当前角色挡住。
5. `memory_state` 是否是 `forgotten` 或 `superseded`。
6. `keys` 或 `secondary_keys` 是否真的出现在输入、地点、目标、描述或 recent events 中。
7. `match_mode=all` 是否要求过严。
8. `token_budget` 是否被前面高分条目用完。
9. 中文 key 是否只写了单字。
10. 长中文正文是否缺少 `token_estimate`。

Builder 可用 `lore/show <id>` 看完整条目：

```text
lore/show 12
```

也可以临时提高优先级，但当前命令面没有专门的 priority 设置命令。推荐通过 pack 更新，或者在 Django shell 里处理：

```python
from llmstore.models import LLMStore

entry = LLMStore.objects.get(id=12)
entry.priority = 80
entry.importance = 90
entry.save(update_fields=["priority", "importance", "updated_at"])
```

### 8. LLMNPC 如何使用上下文

当玩家输入：

```text
sayto Guide = 服务台什么时候开放？
```

`llmagent` 的流程是：

1. `CmdSayTo` 找到目标 NPC。
2. `llmagent_tools.react(npc=target, actor=caller, text=...)`。
3. `build_prompt` 调用 `llmstore_tools.assemble_context`。
4. 上下文模式为 `npc_reaction`，token 预算为 `1800`。
5. prompt 包含 persona、触发文本、允许意图和 `ContextResult.text`。
6. client 只读取最终 `content`，不会把 `reasoning_content` 当成答案。
7. 解析器依次尝试纯 JSON、`<final_json>`、JSON 代码块和去除思考标签后的平衡 JSON 对象。
8. `parse_decision` 校验意图 allowlist。
9. 如果最终 JSON 缺失或损坏，通过必需的 `decision.repair` 路由最多修复一次。
10. 仍失败则写入主错误和第二阶段错误，使用 fallback 发言。

模型端点、预设、用途路由和用途策略统一来自数据库注册表。`settings.py` 只声明
本地凭据别名、Provider Adapter 和宿主默认注册表：

```python
LLMAGENT_CREDENTIALS = {"lmstudio.local": "lm-studio"}
LLMAGENT_PROVIDER_ADAPTERS = {}
LLMAGENT_REGISTRY_DEFAULTS_PROVIDER = "world.game_llm_registry.GameRegistryDefaults"
LLMAGENT_MAX_IN_FLIGHT = 4
LLMAGENT_MAX_QUEUE = 12
LLMAGENT_QUEUE_TIMEOUT = 8
LLMAGENT_TOTAL_DEADLINE = 60
LLMAGENT_NPC_ROLE_LABEL = "LLMNPC"
LLMAGENT_NPC_CONTROL_LABEL = "NPC"
LLMAGENT_SYSTEM_PROMPT = "Choose one legal LLM NPC intent. Return compact JSON only."
```

宿主的 `GameRegistryDefaults` 必须声明 Endpoint、Preset、Route 和
PurposePolicy；迁移本身不会激活任何模型请求。审核并写入配置：

```text
llmregistry/bootstrap
llmregistry/bootstrap/apply
```

Preset 的 `response_format` 支持：

| 值 | 行为 |
| --- | --- |
| `auto` | 先尝试严格 `json_schema`，被 API 拒绝后依次 fallback 到 `json_object` 和无 `response_format` |
| `json_schema` | 使用 OpenAI/LM Studio 新式 JSON Schema response format，失败后退回无强制格式 |
| `json_object` | 使用 OpenAI 旧式 JSON object 模式，失败后退回无强制格式 |
| `none` | 不发送 `response_format`，只靠 prompt 要求模型返回 JSON |

模型、结构化输出和思考开关属于 Preset；温度、最大 token、并行池、优先级和
deadline 属于 PurposePolicy。例如：

```text
llmregistry/set npc.direct = game.dialogue.long
llmregistry/profile Guide = npc.direct:game.dialogue.long
llmpolicy/set npc.direct = temperature=0.35; max_tokens=30000; parallel_group=realtime; work_class=player_interactive; priority=90; total_deadline_seconds=300
```

`decision.repair` 是普通且必需的用途路由，不存在隐式同模型修复。思维链字段
不会被解析、保存或转发。

给 NPC 建 profile：

```text
llmnpc/setup Guide = 负责介绍服务时间的向导。请简短回答。
```

检查状态：

```text
llmnpc/status Guide
```

手动测试一次反应：

```text
llmnpc/react Guide = 服务台什么时候开放？
```

### 9. 让上下文更好用的实际流程

推荐的创作流程：

1. 先写 `llmstore.pack.v1`，把世界事实、地点事实、人物事实、规则事实都放进去。
2. 每条都写 2 到 5 个短语型触发词，不用单字。
3. 对高优先级世界规则设置 `priority` 和 `importance`。
4. 导入后用 `lore/search` 和 `lore/show` 检查。
5. 用 `context/why <NPC>` 验证选中原因。
6. 如果目标 NPC 反应不稳定，先看 context 是否正确，再看 `llmnpc/status` 的模型和 last error。
7. 如果 NPC 需要记住对话，让它使用 `remember` 意图，或者玩家/Builder 用 `remember/about` 手动写入。

手动记忆：

```text
remember/about Guide = Guide 说明了服务台的开放时间。
context/why Guide
```

Builder 创建临时世界书：

```text
lore/create 服务台关闭 = 服务台十八点关闭。
lore/keys 15 = 服务台, 关闭, 二楼
lore/scope 15 = global
context/why Guide
```

### 10. 扩展上下文 provider

当前默认 provider 是在 `ContextEngineV2.__init__` 里硬编码的。如果项目想加入新上下文，例如课程表、天气、战斗状态，可以新增 provider：

```python
from llmstore.context import ContextBlock, ContextProvider


class ScheduleProvider(ContextProvider):
    provider_name = "schedule"

    def collect(self, request, trace):
        return [
            ContextBlock(
                "schedule",
                "Today schedule",
                "08:00 homeroom\n09:00 literature",
                provider=self.provider_name,
            )
        ]
```

然后在项目代码里自定义组装：

```python
from llmstore.context import (
    ActivityProvider,
    CharacterProvider,
    CharacterStateProvider,
    ContextEngineV2,
    InputProvider,
    LLMStoreProvider,
    LocationProvider,
    RelationProvider,
    TargetProvider,
)

engine = ContextEngineV2(
    providers=[
        CharacterProvider(),
        CharacterStateProvider(),
        LocationProvider(),
        ActivityProvider(),
        ScheduleProvider(),
        TargetProvider(),
        RelationProvider(),
        LLMStoreProvider(),
        InputProvider(),
    ]
)
result = engine.assemble(request)
```

如果你希望所有 `context` 命令和 `llmagent` 都默认使用新 provider，下一步应该把 provider 列表做成 settings 可配置项。这是一个合理的后续演进点。

### 11. 扩展 activity

新增活动定义在 `activity/definitions.py` 注册：

```python
registry.register(
    ActivityDefinition(
        key="read_book",
        label="reading a book",
        default_duration_seconds=20 * 60,
        locks=("attention",),
        description="read_book: read a book for 20 minutes",
    )
)
```

如果活动完成时要产生特殊效果，在 `ActivityResolver` 增加：

```python
def _resolve_read_book(self, activity):
    return self.tools.create_event(
        event_type="activity_completed",
        receiver=activity.actor,
        actor=activity.actor,
        location=activity.location,
        body="You finish reading.",
        metadata={"activity_id": activity.id, "activity_key": activity.activity_key},
        broadcast=False,
    )
```

### 12. 扩展 crawlerbrain 行动

在目标游戏写行动模块，例如 `world/game_actions.py`，然后安装时传：

```powershell
--crawler-action-module world.game_actions
```

行动模块导出 `ACTIONS`：

```python
from crawlerbrain.actions.schema import ActionSpec, ExecutionSpec, ScoringSpec

ACTIONS = (
    ActionSpec(
        id="needs.rest_in_library",
        label="Rest in the library",
        tags=("needs", "rest", "activity"),
        scoring=ScoringSpec(
            base=0.2,
            need_weights={"energy": 2.0},
            affordances=("quiet",),
        ),
        execution=ExecutionSpec(kind="activity", activity_key="rest"),
        effects={"energy": 30, "stress": -10},
        cooldown_seconds=600,
    ),
)
```

验证：

```text
crawler/actions rest
crawler/scores Miko
crawler/tick Miko
```

### 13. 常见问题

| 现象 | 常见原因 | 处理 |
| --- | --- | --- |
| `ModuleNotFoundError: llmstore` | 没在当前 Python 环境安装 editable 包 | 重新跑安装器，确认用的是目标游戏启动时的 Python |
| `context` 命令不存在 | `LLMStackCmdSet` 未加入 `CharacterCmdSet` 或未 reload | 检查 `commands/default_cmdsets.py`，执行 `evennia reload` |
| `context/why` 显示条目被 `not relevant` 拒绝 | 触发词没有出现在输入、目标、地点或事件里 | 改 `tags.triggers`，使用短语型中文 key |
| 条目被 `token budget exhausted` 拒绝 | 前面高分条目占满预算 | 降低其他条目优先级，增加预算，或设置摘要 |
| LLMNPC 不回复 | 用了普通 `say`，不是 `sayto` | 使用 `sayto <NPC> = <message>` |
| `llmnpc/status` 说没有 profile | NPC 未 setup | 执行 `llmnpc/setup <npc> = <persona>` |
| LLM 请求失败 | 路由/策略缺失、凭据别名错误或 API 不兼容 | 检查 `llmregistry/show`、`llmpolicy/show` 与 `LLMAGENT_CREDENTIALS` |
| easyNPC 总是不行动 | 没 profile、action module 未加载、affordance 不满足或已有 running activity | 查 `crawler/status`、`crawler/actions`、`crawler/scores` |
| 中文长条目挤爆 prompt | `token_estimate` 自动估算偏低 | 在数据库或导入流程里补 `token_estimate`，或写短 `summary` |

### 14. 推荐验收清单

每次迁移到新项目后，按顺序验收：

```powershell
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --dry-run
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --migrate --check
```

进入游戏后：

```text
clock
activity/list
lore/demo
context
context/why me
crawler/setup
crawler/status Crawler Demo NPC
llmnpc/setup <npc> = <persona>
sayto <npc> = 你好
```

项目级 pack 验收：

```text
lore/import world/my_context_pack.json
lore/search <关键词>
context/why <npc>
```

如果这三步都正常，说明安装、命令层、上下文引擎、记忆/世界书检索和 LLMNPC 入口都通了。
