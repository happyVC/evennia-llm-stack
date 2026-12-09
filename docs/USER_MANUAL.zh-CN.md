# Evennia LLM Stack 完整使用说明书

> 本手册介绍整套插件的环境准备、安装、配置、首次运行、六个组件的日常使用、项目扩展、升级、验证与排障。它不是单一版本的发布介绍；文中的命令和默认值以总栈 `0.7.0` 为基线。新版增加的组件和接口见[发布说明](../RELEASE_NOTES.md)。

Evennia LLM Stack 是一套安装在 Evennia 游戏目录外、通过 Python 包和 Django app 接入游戏的 AI NPC 运行时。它不修改 Evennia 核心，也不附带模型。世界对象、权限、命令和数据库仍由 Evennia 管理；插件负责上下文、记忆、世界时间、低成本 NPC 行为，以及受约束的 LLM 反应。

如果你只想先跑起来，请依次阅读：

1. [一、先理解六个组件](#一先理解六个组件)
2. [二、准备运行环境](#二准备运行环境)
3. [三、一键安装](#三一键安装)
4. [四、完成第一次端到端测试](#四完成第一次端到端测试)

如果你要运营或开发正式世界，再继续阅读各组件章节、配置参考和升级排障部分。

---

## 一、先理解六个组件

这套插件采用“确定性世界托底，LLM 按需参与”的结构：

```text
玩家输入 / 世界事件
        │
        ├── activity：世界时间、延迟活动、事实事件
        │
        ├── crawlerbrain：无需模型的日常行为与行动评分
        │
        ├── llmstore：上下文、记忆、世界书、来源与预算轨迹
        │
        ├── agency：长期动机、可验证目标与受限尝试
        │
        └── llmagent：按需请求模型，解析并执行受限意图
                 │
                 └── Evennia：最终裁决对象、权限、命令和世界状态
```

| 组件 | Python 包 / Django app | 主要职责 | 是否需要模型 |
| --- | --- | --- | --- |
| `evennia_llm_stack` | `evennia-llm-stack` / 无 | 安装器、设置接线、聚合命令集 | 否 |
| `evennia_llmstore` | `evennia-llmstore` / `llmstore` | 上下文、记忆、世界书、pack 导入 | 否 |
| `evennia_activity` | `evennia-activity` / `activity` | 世界时钟、延迟活动、事实事件 | 否 |
| `evennia_crawlerbrain` | `evennia-crawlerbrain` / `crawlerbrain` | utility AI、需求、行动目录、安全执行 | 否 |
| `evennia_llmagent` | `evennia-llmagent` / `llmagent` | OpenAI-compatible LLMNPC 与可选 RP 编排 | 是，仅在触发时 |
| `evennia_agency` | `evennia-agency` / `agency` | 长期动机、目标检查与宿主行动提案 | 是，仅在复核时 |

几条必须先知道的边界：

- `llmstore` 不是向量数据库；当前正式实现以作用域、可见性、关键词、优先级和 token 预算选择条目。
- `activity` 的时钟只在服务器运行时前进，服务器停机期间默认不追赶离线时间。
- `crawlerbrain` 安装后自动心跳默认关闭；手动 `crawler/tick` 不受这个开关影响。
- `llmagent` 不会自动把所有角色变成 LLMNPC。每个 NPC 都要先建立 `LLMAgentProfile`。
- 持久 RP 唤醒是可选功能，安装器会接好代码路径，但两个总开关默认都是 `False`。
- 模型输出是提议，不是世界事实。最终行动仍需通过协议、行动目录、权限和服务器状态校验。

---

## 二、准备运行环境

### 2.1 环境要求

- Python `>=3.11,<3.15`
- Evennia `>=4.0`
- Git 或从项目页下载源码 ZIP
- 一个标准 Evennia 游戏目录，至少包含：

```text
mygame/
├── server/conf/settings.py
└── commands/default_cmdsets.py
```

- 如需真实 LLMNPC 回复：一个可访问的 OpenAI-compatible `/chat/completions` 服务

推荐把插件仓库和游戏目录并列放置，并保持插件路径固定。安装器使用 editable install；安装后移动或删除插件仓库，会使对应 Python 包失效。

```text
D:\games\
├── evennia-llm-stack\
└── mygame\
```

### 2.2 为 Evennia 建立独立虚拟环境

Windows PowerShell 示例：

```powershell
cd D:\games
py -3.12 -m venv .venv-evennia
.\.venv-evennia\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install "evennia>=4.0"
python --version
evennia --version
```

如果 PowerShell 不允许执行激活脚本，可以直接使用虚拟环境里的可执行文件；重点是后续安装器、`evennia` 和游戏服务器必须使用同一个 Python 环境。

Linux/macOS 示例：

```bash
cd ~/games
python3 -m venv .venv-evennia
source .venv-evennia/bin/activate
python -m pip install --upgrade pip
python -m pip install "evennia>=4.0"
python --version
evennia --version
```

已有 Evennia 游戏应复用它当前实际运行的虚拟环境，不要另开一个环境安装插件后，再用旧环境启动游戏。最常见的 `ModuleNotFoundError` 就来自安装和运行使用了两个不同的 Python。

### 2.3 没有游戏目录时，先创建 Evennia 骨架

已有游戏请跳过本节。

```powershell
cd D:\games
evennia --init mygame
cd .\mygame
evennia migrate
evennia check
```

首次 `evennia start` 会引导创建超级账号。默认 Telnet 端口通常是 `4000`，Web 端口通常是 `4001`；以目标游戏自己的 Evennia 设置为准。

```powershell
evennia start
evennia status
```

### 2.4 获取插件仓库

获取公开源码：

```powershell
cd D:\games
git clone https://github.com/happyVC/evennia-llm-stack.git
```

克隆完成后确认根目录中存在：

```text
install-llm-stack.cmd
components/evennia_llm_stack/install_llm_stack.py
components/evennia_llmstore/
components/evennia_activity/
components/evennia_crawlerbrain/
components/evennia_llmagent/
components/evennia_agency/
components/evennia_cognition/
components/evennia_limbic/
```

### 2.5 准备模型服务

只使用 `llmstore`、`activity` 或普通 `crawlerbrain` 时不需要模型。`sayto`、`llmnpc/react`、持久 RP 唤醒和 LLM 多轮会话需要可用的模型服务。

以 LM Studio 为例：

1. 在 LM Studio 中下载并加载一个模型。
2. 启动 OpenAI-compatible Local Server。
3. 本地示例地址使用 `http://127.0.0.1:1234/v1`；Stack 本身不选择默认模型。
4. 在启动 Evennia 的同一台机器上检查：

```powershell
curl.exe http://127.0.0.1:1234/v1/models
```

能返回模型列表只证明服务可达；最终还要用 `llmnpc/react` 验证模型能否稳定返回本插件要求的结构化结果。

无论本地或云端 OpenAI-compatible API，都应通过模型注册表声明 Endpoint、Preset
和 Purpose Route；密钥只保存在本地 settings 的别名映射中：

```python
# mygame/server/conf/settings.py
import os

LLMAGENT_CREDENTIALS = {
    "provider.primary": os.getenv("GAME_LLM_API_KEY", ""),
}
LLMAGENT_REGISTRY_DEFAULTS_PROVIDER = "world.game_llm_registry.GameRegistryDefaults"
```

不要把真实密钥写进仓库或数据库。`LLMAgentProfile` 不再保存 URL、模型或 API key；
所有用途和 NPC 覆盖都解析为注册表 Preset，并在审计快照中隐藏凭据。

---

## 三、一键安装

### 3.1 安装前检查

先确认当前终端使用的是目标游戏的 Python：

```powershell
python -c "import sys; print(sys.executable)"
evennia --version
```

对已有项目，至少备份或提交下面两个文件；生产世界还应备份数据库：

```text
mygame/server/conf/settings.py
mygame/commands/default_cmdsets.py
mygame/server/evennia.db3        # 使用 SQLite 时
```

### 3.2 先预览，再安装

在插件仓库根目录运行：

```powershell
cd D:\games\evennia-llm-stack
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --dry-run
```

确认目标路径正确后执行：

```powershell
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --migrate --check
```

Linux/macOS 或希望直接调用 Python 时：

```bash
python components/evennia_llm_stack/install_llm_stack.py \
  --game-dir ~/games/mygame \
  --migrate \
  --check
```

如果宿主项目已经有自定义 CrawlerBrain 行动模块：

```powershell
.\install-llm-stack.cmd `
  --game-dir "D:\games\mygame" `
  --crawler-action-module world.my_crawler_actions `
  --migrate `
  --check
```

`--crawler-action-module` 可以重复使用：

```powershell
.\install-llm-stack.cmd `
  --game-dir "D:\games\mygame" `
  --crawler-action-module world.social_actions `
  --crawler-action-module world.job_actions `
  --migrate `
  --check
```

### 3.3 安装器会做什么

安装器按顺序执行：

1. 用当前 Python 对六个本地包执行 `pip install -e`。
2. 在 `server/conf/settings.py` 中加入五个 Django app、组件设置和所需全局 Script。
3. 在 `commands/default_cmdsets.py` 中导入并挂载 `LLMStackCmdSet`。
4. 按参数选择是否执行 `evennia migrate` 和 `evennia check`。

它只维护带以下标记的区块：

```python
# BEGIN EVENNIA LLM STACK
# END EVENNIA LLM STACK
```

```python
# BEGIN EVENNIA LLM STACK IMPORTS
# END EVENNIA LLM STACK IMPORTS

        # BEGIN EVENNIA LLM STACK CMDSETS
        # END EVENNIA LLM STACK CMDSETS
```

重复运行会替换这些标记区块，不会重写整个文件。标记区块之外的宿主代码仍由项目自己维护。

### 3.4 安装器参数

| 参数 | 作用 |
| --- | --- |
| `--game-dir <path>` | 目标 Evennia 游戏目录；默认当前目录 |
| `--components-dir <path>` | 六个组件目录所在位置；通常无需设置 |
| `--crawler-action-module <module>` | 追加宿主行动模块，可重复传入 |
| `--no-pip` | 不执行 editable install，只做接线 |
| `--no-settings` | 不修改 `server/conf/settings.py` |
| `--no-cmdset` | 不修改 `commands/default_cmdsets.py` |
| `--migrate` | 安装后执行数据库迁移 |
| `--check` | 安装后执行 Evennia 系统检查 |
| `--dry-run` | 只报告将进行的操作，不写文件、不执行命令 |

### 3.5 安装完成后重载服务器

如果服务器正在运行：

```powershell
cd D:\games\mygame
evennia reload
evennia status
```

如果尚未启动：

```powershell
evennia start
evennia status
```

设置、Django app 或全局 Script 接线变更较大时，优先使用 `evennia restart`。不要用 `evennia reset` 验证插件；`reset` 会清空整个游戏数据库。

### 3.6 手动安装方式

自动安装器无法识别宿主自定义 `CharacterCmdSet` 结构时，可以只安装包和迁移：

```powershell
python -m pip install -e .\components\evennia_activity
python -m pip install -e .\components\evennia_llmstore
python -m pip install -e .\components\evennia_crawlerbrain
python -m pip install -e .\components\evennia_llmagent
python -m pip install -e .\components\evennia_agency
python -m pip install -e .\components\evennia_llm_stack
```

然后在宿主 `settings.py` 中接入 `llmstore`、`activity`、`crawlerbrain`、`llmagent`、`agency`，并在 `CharacterCmdSet.at_cmdset_creation()` 的 `super()` 之后加入：

```python
from evennia_llm_stack.cmdsets import LLMStackCmdSet


class CharacterCmdSet(default_cmds.CharacterCmdSet):
    def at_cmdset_creation(self):
        super().at_cmdset_creation()
        self.add(LLMStackCmdSet)
```

最稳妥的做法是先在一个标准 Evennia 骨架上运行安装器，再参考它生成的完整设置块接入特殊项目。

---

## 四、完成第一次端到端测试

以下步骤从不需要模型的部分开始，再测试真实 LLM 调用。请用具有 Builder 权限的角色进入游戏。

### 4.1 检查命令是否挂载

```text
help context
help activity
help crawler
help llmnpc
```

如果这些帮助都不存在，先检查 `commands/default_cmdsets.py` 中是否出现 `self.add(LLMStackCmdSet)`，然后执行 `evennia reload`。

### 4.2 检查世界时间、世界书和上下文

```text
clock
activity/list
lore/demo
lore/search Memory
context
context/why me
```

`lore/demo` 只用于确认数据表和命令链可用，不是正式世界内容。

### 4.3 创建 CrawlerBrain 演示 NPC

```text
crawler/setup
crawler/status Crawler Demo NPC
crawler/actions
crawler/scores Crawler Demo NPC
crawler/weight Crawler Demo NPC movement.wander = 0
crawler/weight Crawler Demo NPC idle.look = 5
crawler/tick Crawler Demo NPC
```

`crawler/setup` 会在当前房间创建或复用名为 `Crawler Demo NPC` 的对象，并建立 `EasyNPCProfile`。上面的临时权重让第一次 tick 优先原地 `look`，避免演示 NPC 沿出口离开后，下一节的本地搜索找不到它。这是演示入口；正式项目应在自己的建图、原型或初始化代码中创建 NPC，再调用 `crawler_tools.ensure_profile()`。

### 4.4 把演示 NPC 配置成 LLMNPC

```text
llmnpc/setup Crawler Demo NPC = 谨慎而友善的值班员。回答简短，只根据当前世界事实说话。
llmnpc/status Crawler Demo NPC
```

如果某个 NPC 需要不同 Preset，可给指定 purpose 设置 Profile Route Override：

```text
llmregistry/profile Crawler Demo NPC = npc.direct:game.dialogue.long
llmnpc/status Crawler Demo NPC
```

### 4.5 发起一次真实模型交互

```text
sayto Crawler Demo NPC = 你现在看到了什么？
```

也可以由 Builder 绕过玩家话语广播，直接测试：

```text
llmnpc/react Crawler Demo NPC = 请根据当前地点简短回应。
```

成功时，命令先报告 NPC 正在思考，异步请求完成后再应用结果。普通 `say` 不会触发 LLMNPC；必须使用 `sayto` 或 `llmnpc/react`。

### 4.6 最小验收标准

- `clock` 能显示时间。
- `lore/demo` 能创建或复用测试条目。
- `context` 能显示角色、地点、场景和输入块。
- `crawler/setup` 与 `crawler/tick` 能完成一次确定性决策。
- `llmnpc/status` 显示正确模型、地址、队列和 profile。
- `sayto` 能收到一个结构合法、由服务器应用的 NPC 反应。

前四项通过而最后一项失败，通常说明插件和数据库已经安装正确，问题集中在模型地址、模型名、API 密钥或结构化输出兼容性。

---

## 五、`evennia_llm_stack`：安装器与统一命令入口

`evennia_llm_stack` 本身不是 Django app，也不保存游戏数据。它提供：

- 一键安装器；
- 可重复运行的标记区块接线；
- 聚合 `LLMStackCmdSet`。

聚合命令集内部加载：

```python
from agency.commands import AgencyCmdSet
from llmagent.edge_memory.commands import EdgeMemoryCmdSet
from llmagent.scene.commands import SceneAuthorityCmdSet
from activity.commands import ActivityCmdSet
from crawlerbrain.commands import CrawlerBrainCmdSet
from llmagent.commands import LLMAgentCmdSet
from llmstore.commands import LLMStoreCmdSet
```

因此宿主项目通常不需要分别挂七个 cmdset。若宿主有复杂的命令权限或只想开放部分功能，可以不使用聚合 cmdset，改为逐个挂载。

这个组件只负责“安装和接线”，不负责：

- 创建正式 NPC；
- 生成世界书内容；
- 下载或启动模型；
- 替宿主项目定义行动、关系、库存或战斗规则。

---

## 六、`llmstore`：上下文、记忆与世界书

### 6.1 它保存什么

`LLMStore` 表可保存：

- `memory_event`：单次经历；
- `memory_summary`：压缩后的长期摘要；
- `manual_note`：人工记忆；
- `world_lore`、`location_lore`、`character_lore`、`faction_lore`、`rule_lore`：不同类型的世界书；
- `system`：系统上下文块。

每条记录还包含来源、状态、可见性、作用域、触发词、优先级、插入位置和记忆状态。上下文选择器只读取处于 active、尚未过期且允许进入上下文的记录。

当前 `match_mode` 数据结构允许 `any`、`all`、`regex`、`semantic`，但当前选择器真正实现的是 `any`、`all` 和 `regex`。不要把 `semantic` 当作已经接入向量检索的承诺。

### 6.2 玩家和 Builder 命令

| 命令 | 权限 | 作用 |
| --- | --- | --- |
| `context [target]` | 玩家 | 查看当前组装后的上下文 |
| `context/why [target]` | 玩家 | 查看选择、拒绝和预算轨迹 |
| `remember <text>` | 玩家 | 为自己写入手动记忆 |
| `remember/about <target> = <text>` | 玩家 | 写入与目标相关的手动记忆 |
| `lore/search <query>` | 玩家 | 搜索 lore |
| `lore/show <id>` | 玩家 | 查看条目全文 |
| `lore/create <title> = <body>` | Builder | 创建世界书条目 |
| `lore/keys <id> = key1, key2` | Builder | 设置主触发词 |
| `lore/scope <id> = <scope>` | Builder | 修改作用域 |
| `lore/enable <id>` | Builder | 启用条目 |
| `lore/disable <id>` | Builder | 禁用条目 |
| `lore/import <path>` | Builder | 导入 `llmstore.pack.v1` |
| `lore/demo` | Builder | 创建演示条目 |

`context/why` 是排障入口。条目没进入模型时，依次检查：

1. `status` 是否为 `active`；
2. `include_in_context` 是否为真；
3. 是否过期；
4. `visibility` 和 `scope` 是否允许当前角色读取；
5. 记忆是否已 `forgotten` 或 `superseded`；
6. 触发词是否出现在输入、目标、地点描述或近期事件中；
7. `match_mode=all` 是否要求过严；
8. token 预算是否已被更高优先级内容占满。

### 6.3 触发词写法

- 使用“服务台”“开放时间”这类可辨识短语。
- 单字中文触发词会被忽略，以避免“门”“人”“学”大量误触发。
- 两字符以内的短 ASCII key 需要精确 token 命中。
- 长中文正文建议提供合理摘要；当前全局预算估算约按四个字符一个 token 处理。
- `always_on` 只用于必须始终出现的少量规则，不要把整本世界书都设为常驻。

### 6.4 导入世界书 pack

最小 `llmstore.pack.v1`：

```json
{
  "schema": "llmstore.pack.v1",
  "module": "my_world",
  "language": "zh-CN",
  "entries": [
    {
      "id": "my_world.location.service_desk.hours",
      "type": "location_lore",
      "title": "服务台开放时间",
      "prompt": "服务台十八点结束接待。",
      "summary": "服务台十八点关闭。",
      "tags": {
        "triggers": ["服务台", "开放时间", "结束接待"],
        "secondary": ["十八点", "关闭"],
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

把文件放在目标游戏目录，例如：

```text
mygame/world/my_world_pack.json
```

游戏内导入：

```text
lore/import world/my_world_pack.json
lore/search 服务台
lore/show <返回的条目 id>
```

pack 的 `id` 会保存为 `metadata.source_id`。再次导入同一 `id` 会更新对应条目，适合把项目世界书作为版本化资产维护。导入前仍建议在独立数据库演练，尤其不要让来源不明的 pack 覆盖正式正典。

### 6.5 从游戏代码调用

优先使用 `llmstore.tools` facade：

```python
from llmstore.tools import tools as llmstore_tools

result = llmstore_tools.assemble_context(
    character=character,
    account=character.account,
    location=character.location,
    target=npc,
    input_text="玩家当前输入",
    command_name="sayto",
    token_budget=1800,
    mode="npc_reaction",
)

context_text = result.text
trace_text = result.trace.render()
```

写记忆和导入 pack：

```python
memory = llmstore_tools.remember(caller=npc, body="玩家交给我一封密信。", target=player)
report = llmstore_tools.import_pack("world/my_world_pack.json", caller=builder)
```

不要从游戏代码直接调用命令类，也不要绕过服务层随意写模型字段；facade 才是组件之间的稳定接口。

### 6.6 增加项目上下文 Provider

项目可通过 `LLMSTORE_EXTRA_CONTEXT_PROVIDERS` 增加天气、战斗、课程表或任务状态：

```python
# mygame/world/context_providers.py
from llmstore.context import ContextBlock, ContextProvider


class WeatherProvider(ContextProvider):
    provider_name = "weather"

    def collect(self, request, trace):
        return [
            ContextBlock(
                "weather",
                "Current weather",
                "Cold rain is falling.",
                provider=self.provider_name,
            )
        ]
```

```python
# mygame/server/conf/settings.py
LLMSTORE_EXTRA_CONTEXT_PROVIDERS = [
    "world.context_providers.WeatherProvider",
]
```

安装器会在保留现有列表的基础上追加 RP 编排所需 provider。自定义类必须继承 `ContextProvider`，导入失败会导致上下文组装报错，因此设置后要运行 `evennia check` 和实际 `context` 测试。

---

## 七、`activity`：世界时间、延迟活动与事实事件

### 7.1 世界时钟怎样运行

`ActivityClock` 默认从 Day 1 08:00 开始。`ACTIVITY_DEFAULT_SPEED=1.0` 表示一秒现实时间推进一秒游戏时间。`activity_heartbeat` 周期性推进时钟并结算到期活动。

时钟的 `speed` 会持久化在数据库。`ACTIVITY_DEFAULT_SPEED` 是首次创建时钟时的默认值；已有世界只改 settings 不会自动覆盖数据库中的现有 speed，应通过受控管理脚本或 Django shell 明确迁移该值。

服务器停机时不会补算离线时间。启动时 heartbeat 会重置真实时间基准，从数据库保存的游戏时间继续。这适合“世界只在服务器在线时运行”的项目；如果需要离线追赶，应由宿主另行设计并明确处理批量结算风险。

### 7.2 内置活动

| key | 默认时长 | 资源锁 |
| --- | ---: | --- |
| `rest` | 5 分钟 | `body`、`attention` |
| `cafeteria_meal` | 10 分钟 | `hands`、`attention` |
| `study` | 45 分钟 | `attention` |
| `gather_rumor` | 5 分钟 | `attention` |
| `deliver_note` | 4 分钟 | `hands`、`movement` |
| `watch_door` | 2 分钟 | `attention` |
| `chat` | 4 分钟 | `attention` |

资源锁用于阻止同一角色同时启动冲突活动。例如正在占用 `attention` 时，不能再启动另一个同样占用 `attention` 的活动。

### 7.3 游戏内命令

```text
clock
activity
activity/list
activity/start rest
activity/start chat Guide = 讨论今天的开放时间
activity/stop
activity/stop <activity id>
activity/events
activity/advance 600
```

- `activity` 显示当前角色的运行中活动和未读事件。
- `activity/events` 显示并标记未读事件。
- `activity/advance` 只有 Builder 可用，适合开发测试，不应作为正式玩家时间推进方式。

### 7.4 从游戏代码调用

```python
from activity.tools import tools as activity_tools

result = activity_tools.start_activity(
    actor=character,
    activity_key="study",
    metadata={"note": "服务点地图"},
)

event = activity_tools.create_event(
    event_type="letter_arrived",
    receiver=character,
    actor=messenger,
    target=character,
    location=character.location,
    body="你收到了一份新的活动通知。",
    metadata={"quest_id": "old_tower"},
    broadcast=False,
)
```

`ActivityEvent` 是已经发生的事实记录，也是 RP 唤醒和长期经验证据的来源。只有真正发生后才创建事件；不要用它记录模型尚未兑现的计划。

### 7.5 自定义活动和结算器

宿主项目可以注册新定义，并提供 `ActivityResolver` 子类：

```python
# mygame/world/activities.py
from activity.definitions import ActivityDefinition, registry
from activity.tools import ActivityResolver


registry.register(
    ActivityDefinition(
        key="read_book",
        label="reading a book",
        default_duration_seconds=20 * 60,
        locks=("attention",),
        description="read_book: read a book for 20 minutes",
    )
)


class GameActivityResolver(ActivityResolver):
    def _resolve_read_book(self, activity):
        return self.tools.create_event(
            event_type="activity_completed",
            receiver=activity.actor,
            actor=activity.actor,
            location=activity.location,
            body="You finish reading the book.",
            metadata={
                "activity_id": activity.id,
                "activity_key": activity.activity_key,
            },
            broadcast=False,
        )
```

```python
# mygame/server/conf/settings.py
ACTIVITY_RESOLVER_CLASS = "world.activities.GameActivityResolver"
```

确保 `world.activities` 在活动首次启动前已导入；大型项目宜通过自己的 Django app `AppConfig.ready()` 或明确的服务器启动模块完成注册。每个新 activity key 都应有同名 `_resolve_<key>` 方法，否则到期时会写入 `activity_failed`，失败码为 `resolver_missing`。

自定义结算器抛出异常时，该活动会标记失败并记录 `resolver_exception` 事件；一个失败活动不会阻止其他到期活动继续处理。

---

## 八、`crawlerbrain`：无需模型的 NPC 日常行为

### 8.1 工作方式

CrawlerBrain 为每个 NPC 保存一个 `EasyNPCProfile`。每次 tick 会：

1. 读取地点、可通行出口、状态标签和运行中活动；
2. 根据经过的游戏时间漂移需求值；
3. 依次考虑固定指令、显式目标、utility 评分和 fallback；
4. 从注册的 `ActionSpec` 中选择一个行动；
5. 由执行器运行安全命令或启动 `activity`；
6. 保存分数、冷却、最后行动和错误信息。

它不会调用 LLM。模型只能通过受限 patch 调整已注册行动的权重或普通日程，不能注入任意命令。

### 8.2 默认开关

安装器默认写入：

```python
CRAWLERBRAIN_HEARTBEAT_ENABLED = False
CRAWLERBRAIN_HEARTBEAT_INTERVAL = 60
CRAWLERBRAIN_HEARTBEAT_LIMIT = 20
```

先用 `crawler/tick <npc>` 完成手动验收，再开启自动心跳：

```python
CRAWLERBRAIN_HEARTBEAT_ENABLED = True
```

`CRAWLERBRAIN_HEARTBEAT_LIMIT` 是一次 heartbeat 最多处理的 active profile 数量，不是全世界允许存在的 NPC 总数。

### 8.3 建立正式 NPC profile

游戏内 `crawler/setup` 只建立演示 NPC。正式项目应在初始化代码中：

```python
from crawlerbrain.tools import tools as crawler_tools

profile = crawler_tools.ensure_profile(npc, behavior="wanderer")
crawler_tools.set_need(npc, "hunger", 30)
crawler_tools.set_action_weight(npc, "movement.wander", 0.5)
```

`EasyNPCProfile` 主要保存：

- `needs`、`traits`、`action_weights`；
- `daily_plan`、`goal_stack`、`current_goal`；
- `pinned_directives`、`cooldowns`；
- `current_activity_id`；
- `last_scores`、`last_action`、`last_error`。

### 8.4 Builder 命令

```text
crawler/setup
crawler/status <npc>
crawler/actions [tag]
crawler/needs <npc>
crawler/setneed <npc> <need> = <value>
crawler/weight <npc> <action_id> = <value>
crawler/patch <npc> = <json>
crawler/plan <npc>
crawler/scores <npc>
crawler/tick [npc]
crawler/pin <npc> = <command>
crawler/clear <npc> = goals|pins|cooldowns|scores|error
```

示例：

```text
crawler/setneed Miko hunger = 95
crawler/weight Miko needs.eat = 2.5
crawler/scores Miko
crawler/tick Miko
```

`crawler/scores` 会显示候选分数和拒绝原因。排障时先看它，不要先怀疑 LLM。

`crawler/pin` 是 Builder 的受控操作入口；LLM-facing 编辑应使用 `crawler/patch` 或代码 facade。不要把 `crawler/pin` 暴露为普通玩家的任意命令执行器。

### 8.5 房间 affordance 与移动边界

行动可要求地点能力，例如 cafeteria、quiet 或 note_source。CrawlerBrain 从房间 Attribute `crawler_affordances` 读取：

```python
room.db.crawler_affordances = ["cafeteria", "quiet"]
```

缺少必须 affordance 时，行动会被拒绝并出现在 `crawler/scores` 中。

移动行为只考虑：

- 有 destination 的出口；
- NPC 对出口拥有 `traverse` 权限；
- 出口没有设置 `crawler_exclude=True`。

```python
exit_obj.db.crawler_exclude = True
```

状态标签 `sitting`、`lying down`、`eating`、`working`、`unconscious` 或项目的战斗状态会阻止普通行动。

### 8.6 自定义 ActionSpec

在宿主项目中新建模块，例如 `world/my_crawler_actions.py`：

```python
from crawlerbrain.actions.schema import ActionSpec, ExecutionSpec, ScoringSpec


ACTIONS = (
    ActionSpec(
        id="needs.rest_in_library",
        label="Rest in the library",
        tags=("needs", "rest", "quiet"),
        scoring=ScoringSpec(
            base=0.2,
            need_weights={"energy": 2.0},
            affordances=("quiet",),
            require_affordance=True,
        ),
        execution=ExecutionSpec(
            kind="activity",
            activity_key="rest",
        ),
        effects={"energy": 30, "stress": -10},
        cooldown_seconds=600,
    ),
)
```

安装时传入模块，或手动加入设置：

```python
CRAWLERBRAIN_ACTION_MODULES = [
    "crawlerbrain.actions.builtin",
    "activity.crawler_actions",
    "world.my_crawler_actions",
]
```

行动模块必须导出 `ACTIONS`。action id 必须唯一；重复 id 会使行动注册报错。正式行动的执行命令仍应由宿主项目实现权限和状态校验。

### 8.7 需求漂移

旧行为以现实分钟漂移。设置 `CRAWLERBRAIN_NEED_DRIFT_PER_GAME_HOUR` 后，切换为按经过的游戏时间计算：

```python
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

还可以按项目禁用不适合的需求或行动：

```python
CRAWLERBRAIN_DISABLED_NEEDS = ("thirst",)
CRAWLERBRAIN_DISABLED_ACTION_IDS = ("needs.drink",)
```

---

## 九、`llmagent`：OpenAI-compatible LLMNPC

### 9.1 建立与配置 NPC

先确保目标 NPC 和 Builder 在同一房间：

```text
llmnpc/setup Guide = 负责接待访客的向导。使用当前可见的服务信息。
llmnpc/status Guide
```

`llmnpc/setup` 只创建或更新人物 persona、启用状态和允许意图。URL、模型、采样参数
与凭据不再写入 `LLMAgentProfile`；每次请求都按 purpose 从统一模型注册表解析。

按 NPC 修改某个 purpose 的 Preset：

```text
llmregistry/profile Guide = npc.direct:game.dialogue.long
llmpolicy/set npc.direct = temperature=0.5; max_tokens=5000; parallel_group=realtime; priority=90; total_deadline_seconds=120
llmnpc/status Guide
```

Endpoint 保存 API 地址和本地 credential alias；Preset 保存模型、response format、
prompt suffix 与 provider options；TaskRoute/Profile Override 选择 Preset；PurposePolicy
是 temperature、max tokens、并发组、优先级与总 deadline 的最终可调层。

### 9.2 触发一次反应

玩家入口：

```text
sayto Guide = 服务台今天几点开放？
```

Builder 测试入口：

```text
llmnpc/react Guide = 请回应当前玩家的问题。
```

`sayto` 会先在房间广播玩家说的话，再异步提交模型请求。只有发起请求时仍在原场景，且完成时场景快照仍有效，结果才会应用；这避免慢请求把旧场景的反应写进新场景。

### 9.3 普通模式允许的意图

新 profile 默认只允许 `say`、`sayto` 和 `none`。其余意图必须由宿主审核后显式
加入 profile；未启用的意图规则不会进入提示词。

| 意图 | 作用 |
| --- | --- |
| `say` | NPC 在当前地点说话 |
| `sayto` | NPC 对可见目标说话 |
| `remember` | 通过 `llmstore` 写记忆 |
| `start_activity` | 由 NPC 自己启动已注册 activity |
| `pin_easy` | 对同房间 easyNPC 下发受限指令 |
| `none` | 不采取动作 |

模型不能通过协议执行任意 Python、任意 Evennia 命令，或直接宣布数据库状态已经改变。即使模型返回 JSON，也会再次经过 allowlist 和参数校验。

### 9.4 持久多轮会话（v0.4.3）

通用安装默认关闭会话。宿主完成 Policy 和模型配置后开启：

```python
LLMAGENT_CONVERSATION_ENABLED = True
LLMAGENT_CONVERSATION_AUTONOMOUS_ENABLED = False
LLMAGENT_CONVERSATION_POLICY_CLASS = "world.conversation.GameConversationPolicy"
```

玩家入口：

```text
talk Guide = 今天的开放时间
talk/accept 12
talk/reject 12 = 现在不方便
talk/status
sayto Guide = 你还记得谁在场吗？
talk/leave
```

`PROPOSED` 阶段会预留双方会话名额；接受后按固定双方轮流调度。达到最大轮数、邀请/空闲超时、参与者移动、战斗/活动冲突、显式离开或连续模型失败都会进入终态。重启后 heartbeat 恢复遗留请求，并由 revision、幂等键和唯一 turn index 防止重复发言。

活跃会话中的 `sayto` 只允许目标为固定另一方，并形成 `ConversationTurn`。未处于会话时仍执行旧原子 `sayto`。Builder 可使用：

```text
llmnpc/conversations [object]
llmnpc/conversation <session id>
llmnpc/conversationclose <session id> [= reason]
```

如果希望 CrawlerBrain 主动邀请，还需注册类型化执行器并开启自主开关：

```python
CRAWLERBRAIN_EXECUTION_HANDLERS = {
    "conversation": "llmagent.conversation.crawler.ConversationExecutionHandler",
}
LLMAGENT_CONVERSATION_AUTONOMOUS_ENABLED = True
```

所有数据模型、Policy 方法、JSON 协议、ActivityEvent、设置项和恢复规则见 [v0.4.3 会话架构](CONVERSATION_ARCHITECTURE.zh-CN.md)。

### 9.5 统一模型注册表设置

```python
LLMAGENT_CREDENTIALS = {"provider.primary": "<local-secret-or-empty>"}
LLMAGENT_PROVIDER_ADAPTERS = {}
LLMAGENT_REGISTRY_DEFAULTS_PROVIDER = "world.game_llm_registry.GameRegistryDefaults"
```

运行 `evennia llmregistry bootstrap --plan` 审核宿主定义，再使用 `--apply` 写入
Endpoint、Preset、TaskRoute 与 PurposePolicy。`response_format`、`request_body`、
`prompt_suffix` 和 formatter/repair 路由都属于 Preset 或 purpose，不再有不可审计的
per-NPC provider 字段。空 API key 时客户端不会发送 Authorization header。

### 9.5 并发、排队与超时

```python
LLMAGENT_MAX_IN_FLIGHT = 4
LLMAGENT_MAX_QUEUE = 12
LLMAGENT_QUEUE_TIMEOUT = 8
LLMAGENT_TOTAL_DEADLINE = 60
```

- 最多 `MAX_IN_FLIGHT` 个 provider 请求同时运行。
- 最多 `MAX_QUEUE` 个请求等待；`0` 表示不允许等待队列。
- 同一个 NPC 同时只允许一个未完成请求。
- 排队、HTTP 请求、response format 回退和修复共享总 deadline。
- `llmnpc/status <npc>` 和 `llmnpc/queue` 可查看占用情况。

这些设置应按模型服务的真实并行能力调整。队列越来越长通常意味着 provider 吞吐不足，不应只靠无限增加超时时间掩盖。

### 9.6 从游戏代码调用

```python
from llmagent.tools import tools as llmagent_tools

profile = llmagent_tools.ensure_profile(
    npc,
    persona="A careful town guard.",
)

request = llmagent_tools.react(
    npc=npc,
    actor=player,
    text="What happened at the gate?",
)

request.addCallbacks(on_success, on_failure)
```

从 `0.4` 起，`react()` 和底层模型调用返回 Twisted `Deferred`。自定义代码必须使用 callback/errback、`inlineCallbacks` 或兼容的异步消费方式，不能把它当同步返回值。

---

## 十、可选的持久 RP 编排

### 10.1 何时需要开启

普通模式适合“玩家说一句，NPC 立即回应一次”。持久 RP 编排适合：

- 世界事件需要主动唤醒特定 NPC；
- 服务器重启后不能丢失重要反应；
- 希望把短期 RP 方向、普通日程、承诺和长期经验候选分开管理；
- 不希望每个 NPC 常驻一个模型 agent。

开启前应先完成：

1. 为正式 NPC 创建 `LLMAgentProfile`；
2. 配好 CrawlerBrain 的合法 `ActionSpec` 目录；
3. 确认世界事件通过 `ActivityEvent` 记录，并正确设置 `receiver` 或 `target`；
4. 完成普通 `sayto` 的模型兼容性测试；
5. 运行全部迁移和组件测试。

### 10.2 开启设置

```python
RP_ORCHESTRATION_ENABLED = True
RP_EVENT_ROUTER_ENABLED = True
RP_HEARTBEAT_INTERVAL = 2
RP_SCHEDULER_MAX_STARTS_PER_PUMP = 2
RP_MAX_PENDING = 64
RP_DIRECT_EXPIRES_REAL_SECONDS = 30
RP_EVENT_EXPIRES_REAL_SECONDS = 300
```

然后：

```powershell
evennia migrate
evennia restart
```

两个开关作用不同：

- `RP_ORCHESTRATION_ENABLED`：让 LLM 使用 `rp.decision.v1` 信封，并允许受限 RP patch。
- `RP_EVENT_ROUTER_ENABLED`：让符合条件的 `ActivityEvent` 自动创建持久 wake。

只打开前者时，直接 `sayto` 可以使用 RP envelope，但活动事件不会自动唤醒 NPC。

### 10.3 持久 wake 怎样产生

- 玩家直接 `sayto`：创建高优先级 direct wake。
- ActivityEvent：只有 `receiver` 或 `target` 是 active LLMNPC 时才会路由，不会唤醒房间里所有 NPC。
- 同一 NPC 的重复事件可以合并。
- 请求有优先级、到期时间和全局 pending 上限。
- 服务器重启时，原来处于 running 的请求会重新排队。
- 带 `llm_generated`、已创建 wake 标记或过深 reaction depth 的事件不会再次触发，避免自激循环。

### 10.4 模型可以改什么

RP envelope 的可见动作只有 `say`、`sayto` 或 `none`。可选 `rp_patch` 可以提出：

- `scene_goal`、`stance`、attention target；
- preferred / avoided action tags；
- open threads、interrupt triggers；
- 有 TTL 的短期 RP 方向；
- 基于已注册 ActionSpec 的普通 plan patch；
- 有边界的 commitment；
- 引用真实 ActivityEvent 的 experience candidate。

它不能：

- 直接写关系值；
- 修改库存或任意对象属性；
- 写入世界事实；
- 创建或改写 hard anchor；
- 用不存在的 action id 绕过行动目录；
- 直接把经验候选变成长久记忆。

服务器把请求绑定到自己的场景快照和 RP revision。模型返回过晚、人物已离开原场景或 revision 已变化时，结果会被丢弃，而不是覆盖新状态。

### 10.5 承诺和长期经验

承诺只是“未来应执行某个 ActionSpec”的记录。它只有在匹配行动真正执行后才标记 fulfilled；超过游戏时间期限会标记 broken，并产生事实事件。宿主可通过 `LLMAGENT_COMMITMENT_OUTCOME_HOOK` 显式配置关系或奖励后果；未配置时 Stack 不导入任何 `world.*` 实现。

经验候选必须引用 1 到 5 个存在且与当前参与者相关的 `ActivityEvent`。Builder 检查后手动晋升：

```text
llmnpc/experiences Guide
llmnpc/promote <candidate id>
```

晋升后才会通过 `llmstore` 写成长期记忆。

### 10.6 持久长期记忆

v0.4.2 提供独立的 `llmagent.memory` facade。宿主动作只需要持久化申请，并可在动作完成时确认、在中断时取消；调用现场不会发起 HTTP 请求。后台 heartbeat 只在普通 RP dispatcher 的在途与排队数量均为 0 时启动一个记忆请求。

```python
from llmagent.memory.tools import tools as memory_tools

memory_tools.request_generation(
    npc=npc,
    source="game.sleep",
    source_ref=f"activity:{activity.id}",
    evidence_until_event_id=event.id,
    commit_policy="confirmed",
)
memory_tools.confirm_generation(source="game.sleep", source_ref=f"activity:{activity.id}")
```

建议先启用 `review` 观察模型输出，再根据验证结果切换 `auto`。Builder 使用以下命令审核：

```text
llmmemory/status
llmmemory/list [npc]
llmmemory/show <request-id>
llmmemory/commit <request-id>
llmmemory/reject <request-id>
llmmemory/retry <request-id>
```

每个 `source_ref` 应在该来源内全局唯一；若多个 NPC 使用同一引用，facade 会拒绝模糊的确认或取消，避免操作错误请求。

### 10.7 Builder 诊断命令

```text
llmnpc/rpstate <npc>
llmnpc/wakes <npc>
llmnpc/decision <npc>
llmnpc/commitments <npc>
llmnpc/experiences <npc>
llmnpc/promote <candidate id>
llmnpc/queue
```

- `wakes` 看最近请求状态、优先级和尝试次数。
- `decision` 看最后一次解析、应用、耗时、stale 和错误。
- `commitments` 看待执行或已结算承诺。
- `experiences` 看候选及状态。
- `queue` 同时显示持久队列和 HTTP dispatcher 状态。

---

## 十一、完整设置参考

### 11.1 Activity

| 设置 | 默认值 | 含义 |
| --- | --- | --- |
| `ACTIVITY_HEARTBEAT_INTERVAL` | `30` | 时钟 heartbeat 的现实秒间隔 |
| `ACTIVITY_DEFAULT_SPEED` | `1.0` | 每现实秒推进的游戏秒数 |
| `ACTIVITY_RESOLVER_CLASS` | `activity.tools.ActivityResolver` | 活动到期结算器 dotted path |
| `ACTIVITY_RELATION_HOOK` | 空 | `chat` 完成后的可选宿主回调 dotted path |
| `ACTIVITY_EVENT_SUBSCRIBERS` | 安装器追加 RP handler | ActivityEvent 持久化后的观察者列表 |

### 11.2 CrawlerBrain

| 设置 | 默认值 | 含义 |
| --- | --- | --- |
| `CRAWLERBRAIN_HEARTBEAT_ENABLED` | `False` | 是否自动 tick |
| `CRAWLERBRAIN_HEARTBEAT_INTERVAL` | `60` | 自动 tick 的现实秒间隔 |
| `CRAWLERBRAIN_HEARTBEAT_LIMIT` | `20` | 每轮最多处理 profile 数 |
| `CRAWLERBRAIN_NPC_TYPECLASS` | `BASE_CHARACTER_TYPECLASS` | 演示 NPC 的 typeclass |
| `CRAWLERBRAIN_ACTION_MODULES` | 仅 builtin | ActionSpec 模块列表；宿主和 Activity actions 显式追加 |
| `CRAWLERBRAIN_DISABLED_NEEDS` | `()` | 禁用需求 |
| `CRAWLERBRAIN_DISABLED_ACTION_IDS` | `()` | 禁用行动 id |
| `CRAWLERBRAIN_NEED_DRIFT_PER_GAME_HOUR` | `None` | 按游戏小时漂移；None 使用旧分钟模式 |
| `CRAWLERBRAIN_STATE_DRIFT_OVERRIDES` | `{}` | 状态标签对应漂移覆盖 |
| `CRAWLERBRAIN_EVENT_ONLY_INCREASE_NEEDS` | `()` | 只允许事实事件增加的需求 |
| `CRAWLERBRAIN_POLICY_PROVIDERS` | 安装器追加 RP provider | utility 评分 overlay provider |

### 11.3 LLMAgent

| 设置 | 默认值 | 含义 |
| --- | --- | --- |
| `LLMAGENT_CREDENTIALS` | `{}` | 本地 credential alias 到密钥的映射；不写数据库 |
| `LLMAGENT_PROVIDER_ADAPTERS` | `{}` | 额外 provider adapter 注册表 |
| `LLMAGENT_REGISTRY_DEFAULTS_PROVIDER` | 空 | 宿主 Endpoint/Preset/Route/Policy 定义 provider |
| `LLMAGENT_MAX_IN_FLIGHT` | `4` | 全局同时请求数 |
| `LLMAGENT_MAX_QUEUE` | `12` | 等待队列上限 |
| `LLMAGENT_QUEUE_TIMEOUT` | `8` | 等待队列超时 |
| `LLMAGENT_TOTAL_DEADLINE` | `60` | 请求全流程总 deadline |
| `LLMAGENT_COMMITMENT_OUTCOME_HOOK` | 空 | 承诺结算后的可选宿主回调 dotted path |
| `LLMAGENT_NPC_ROLE_LABEL` | `LLMNPC` | 默认 persona 角色标签 |
| `LLMAGENT_NPC_CONTROL_LABEL` | `NPC` | prompt 中的控制对象标签 |
| `LLMAGENT_SYSTEM_PROMPT` | 内置结构化决策提示 | API system message |

长期记忆设置：

| 设置 | 默认值 | 含义 |
| --- | --- | --- |
| `LLMAGENT_MEMORY_ENABLED` | `False` | 通用安装是否启动后台记忆生成 |
| `LLMAGENT_MEMORY_WRITE_MODE` | `review` | `review` 人工审核，`auto` 高置信整批提交 |
| `LLMAGENT_MEMORY_HEARTBEAT_INTERVAL` | `5` | 记忆调度 heartbeat 秒数 |
| `LLMAGENT_MEMORY_MAX_IN_FLIGHT` | `1` | 记忆后台最大并发；实现固定上限为 1 |
| `LLMAGENT_MEMORY_MAX_EVENTS` | `40` | 单次证据事件上限 |
| `LLMAGENT_MEMORY_MAX_ENTRIES` | `3` | 单次记忆条目上限 |
| `LLMAGENT_MEMORY_CONFIDENCE_THRESHOLD` | `0.8` | AUTO 整批提交最低置信度 |
| `LLMSTORE_MEMORY_TOP_K` | `6` | 情景记忆最多注入条数 |
| `LLMSTORE_MEMORY_TOKEN_LIMIT` | `3000` | 记忆总 token 预算 |
| `LLMSTORE_MEMORY_SUMMARY_TOKEN_LIMIT` | `800` | 摘要 token 预算 |

迁移 `llmagent.0017` 删除了 profile 上的旧 URL、模型和 API key 字段。模型、
temperature、max tokens 与凭据现在只通过 Registry、PurposePolicy 和本地
credential alias 解析；`LLMAgentProfile` 只保存角色级行为配置。

### 11.4 RP 编排与扩展点

| 设置 | 默认值 | 含义 |
| --- | --- | --- |
| `RP_ORCHESTRATION_ENABLED` | `False` | 启用 RP envelope 与 state patch |
| `RP_EVENT_ROUTER_ENABLED` | `False` | 活动事件自动创建 wake |
| `RP_HEARTBEAT_INTERVAL` | `2` | 持久调度器 heartbeat 秒数 |
| `RP_SCHEDULER_MAX_STARTS_PER_PUMP` | `2` | 每次 pump 最多启动请求数 |
| `RP_MAX_PENDING` | `64` | 持久 pending 上限 |
| `RP_DIRECT_EXPIRES_REAL_SECONDS` | `30` | direct wake 现实时间有效期 |
| `RP_EVENT_EXPIRES_REAL_SECONDS` | `300` | event wake 现实时间有效期 |
| `RP_CONTEXT_BUDGETS` | 未设置时输入预算 `1800` | 按 mode 覆盖上下文 input 预算 |
| `LLMSTORE_EXTRA_CONTEXT_PROVIDERS` | 安装器追加两个 RP provider | 项目上下文 provider 列表 |
| `LLMSTORE_RELATION_FORMATTER` | 空 | `[relations]` 的可选宿主格式化器 dotted path |

`RP_CONTEXT_BUDGETS` 示例：

```python
RP_CONTEXT_BUDGETS = {
    "direct_reply": {"input": 2400},
    "npc_reaction": {"input": 1800},
}
```

---

## 十二、升级、迁移与卸载

### 12.1 更新插件

由于六个包采用 editable install，拉取新源码后 Python 会直接看到大多数代码变化；但新版本可能包含迁移和新的设置接线，所以仍应重新运行安装器。

```powershell
cd D:\games\evennia-llm-stack
git status --short
git pull --ff-only
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --dry-run
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --migrate --check

cd D:\games\mygame
evennia restart
```

如果 `git status` 有本地修改，应先理解并保存它们，不要使用强制覆盖命令。安装器会更新自己的标记块，但不会迁移宿主自定义 action、resolver、provider 或世界书内容。

### 12.2 数据库迁移

五个 Django app 有自己的迁移。升级后运行：

```powershell
evennia migrate
evennia check
```

正式环境迁移前应备份数据库。不要手动删除迁移文件，也不要通过删除数据库来解决普通迁移冲突。

### 12.3 卸载或回滚

先停止服务器并备份数据库。然后：

1. 从 `settings.py` 删除 `BEGIN/END EVENNIA LLM STACK` 标记块；
2. 从 `default_cmdsets.py` 删除插件 import 和 cmdset 标记块；
3. 确认没有宿主代码仍 import 五个 app；
4. 在目标虚拟环境卸载包：

```powershell
python -m pip uninstall evennia-llm-stack evennia-llmagent evennia-agency evennia-crawlerbrain evennia-activity evennia-llmstore
```

5. 启动前运行 `evennia check`。

卸载 Python 包不会自动删除数据库表和历史数据。回滚数据库迁移可能破坏正式世界，只有在有备份并明确理解依赖关系时才做。

---

## 十三、验证与测试

### 13.1 基础检查

在目标游戏目录：

```powershell
evennia migrate
evennia check
evennia test --settings settings.py activity llmstore crawlerbrain llmagent agency
```

检查是否存在待生成的组件迁移：

```powershell
evennia makemigrations --check --dry-run activity llmstore crawlerbrain llmagent agency
```

如果目标 Evennia CLI 不接受这一参数顺序，可以通过目标环境的 Django 管理入口执行等价的 `makemigrations --check --dry-run`；不要把命令行兼容问题误判为数据库 schema 错误。

### 13.2 运行时验收

```text
clock
activity/list
lore/demo
context
context/why me
crawler/setup
crawler/status Crawler Demo NPC
crawler/weight Crawler Demo NPC movement.wander = 0
crawler/weight Crawler Demo NPC idle.look = 5
crawler/tick Crawler Demo NPC
llmnpc/setup Crawler Demo NPC = 简短测试 persona
llmnpc/status Crawler Demo NPC
sayto Crawler Demo NPC = 你好
```

开启 RP 编排后再增加：

```text
llmnpc/queue
llmnpc/rpstate Crawler Demo NPC
llmnpc/wakes Crawler Demo NPC
llmnpc/decision Crawler Demo NPC
```

单元测试通过不等于叙事质量已经验证。模型文风、长对话稳定性和项目自定义行动必须另做真实场景测试。

---

## 十四、常见问题与排障

| 现象 | 优先检查 |
| --- | --- |
| `ModuleNotFoundError: llmstore/activity/...` | 安装器所用 Python 是否就是 Evennia 启动环境；插件仓库是否被移动 |
| 安装器说目标不是游戏目录 | `server/conf/settings.py` 和 `commands/default_cmdsets.py` 是否存在；`--game-dir` 是否指向游戏根 |
| 安装器找不到组件目录 | 是否从完整仓库运行；自定义 `--components-dir` 是否直接包含六个组件目录 |
| `context`、`crawler`、`llmnpc` 命令不存在 | `LLMStackCmdSet` 是否挂载；是否 reload/restart；角色是否 puppet |
| `lore/create` 或 `crawler/...` 被拒绝 | 当前角色或账号是否有 Builder 权限 |
| 世界书条目不进上下文 | 用 `context/why` 查 visibility、scope、触发词、过期和预算 |
| 中文条目频繁误触发 | 不使用单字 key；换成可区分短语；减少 `always_on` |
| 活动一直不完成 | activity heartbeat 是否存在；时钟是否推进；resolver 是否有 `_resolve_<key>` |
| 活动变成 `activity_failed` | 查看事件 metadata 的 `failure_code` 和服务端日志 |
| CrawlerBrain 手动 tick 正常但不自动运行 | `CRAWLERBRAIN_HEARTBEAT_ENABLED` 默认是 `False` |
| NPC 总是不选择某行动 | 用 `crawler/scores` 查 affordance、冷却、运行中活动、权重和禁用列表 |
| NPC 不能移动 | 出口 traverse lock、`crawler_exclude`、状态标签、战斗状态或无出口 |
| `say` 没有 LLM 回复 | 使用 `sayto <npc> = <text>` |
| `llmnpc/status` 提示没有 profile | 先执行 `llmnpc/setup <npc> = <persona>` |
| 连接被拒绝 | 检查 Base URL、服务进程、端口和防火墙；本地优先用 `127.0.0.1` |
| API 返回 404 | Base URL 通常应以 `/v1` 结尾，组件会调用 `/chat/completions` |
| 模型返回自然语言而非 JSON | 先用 `response_format=auto`；必要时用 formatter 或模型专属 suffix |
| 请求排队或被拒绝 | 看 `llmnpc/status` / `llmnpc/queue`；降低并发或提高 provider 吞吐 |
| 同一 NPC 第二次请求立即失败 | single-flight 正在保护该 NPC；等待前一个请求结束 |
| RP 事件没有唤醒 NPC | 两个 RP 开关、active profile、event receiver/target、subscriber 和 heartbeat |
| 重启后 wake 反复失败 | `llmnpc/wakes`、`llmnpc/decision`、provider 连通性和 scene/revision stale 状态 |

建议排障顺序：

1. `evennia check`；
2. `llmnpc/status <npc>` 或 `crawler/status <npc>`；
3. `context/why <npc>`；
4. `crawler/scores <npc>`；
5. `llmnpc/queue`、`llmnpc/wakes`、`llmnpc/decision`；
6. 最后再查 Evennia server 日志和 provider 日志。

---

## 十五、安全与生产使用边界

- LLM 输出始终按不可信输入处理。宿主行动必须再次验证权限、目标可见性、资源和当前状态。
- 插件只内置通用示例行动。战斗、交易、库存、关系和剧情正典属于宿主项目，不应交给模型直接写数据库。
- `crawler/pin`、`crawler/patch`、模型注册表写命令和 RP 审核命令只对 Builder 开放；不要放宽锁而不增加新的校验。
- 云端 API 会接收到发送给模型的上下文。部署者负责数据隐私、模型许可、内容安全和费用控制。
- `LLMAgentProfile` 不保存 provider key；Endpoint 只保存 credential alias，真实密钥通过本地 settings 或环境变量注入。
- 世界书 pack 是数据输入，也应像代码一样审计来源、作用域、可见性和覆盖行为。
- 持久 RP 编排不会自动让关系变化或模型经验成为正典。经验候选需要证据和 Builder 晋升，这是有意的安全边界。

---

## 十六、常见定位问题

### 它会替代 SillyTavern 吗？

不会。SillyTavern 主要面向对话、角色卡和前端扩展；Evennia LLM Stack 面向服务器权威的多人持续世界。当前仓库支持自己的 `llmstore.pack.v1`，没有宣称直接兼容 SillyTavern 角色卡、世界书、正则脚本或前端插件。

### 每个 NPC 都必须使用 LLM 吗？

不需要。普通 NPC 可以只用 Evennia 命令和 typeclass；easyNPC 可以只用 CrawlerBrain；只有需要语言理解或高价值 RP 的角色才需要 LLMAgent profile。

### 安装后会自动开始调用模型吗？

不会。没有 LLMAgent profile 就不会调用；CrawlerBrain 自动心跳默认关闭；RP 事件路由默认关闭。

### 插件包含模型或向量数据库吗？

不包含。模型服务由部署者提供。当前 `llmstore` 的正式选择流程也不是向量检索。

### 服务器离线时 NPC 会继续生活吗？

默认不会补算停机时间。数据库状态和未完成的持久 RP wake 可以保留，但 ActivityClock 从重启时的已保存游戏时间继续。

### 应该先调模型还是先调上下文？

先确认 `context/why` 中出现了正确人物、地点、事件和 lore，再调模型参数。错误上下文无法靠更高 temperature 或更大模型稳定修复。

---

## 十七、交付前检查表

### 环境与安装

- [ ] Python 和 Evennia 版本在声明范围内。
- [ ] 安装器与游戏服务器使用同一虚拟环境。
- [ ] 插件仓库位于固定路径。
- [ ] `--dry-run` 指向正确游戏目录。
- [ ] `migrate`、`check` 和组件测试通过。
- [ ] `LLMStackCmdSet` 已挂载。

### 世界与确定性系统

- [ ] 正式 lore pack 已在独立环境验证并可幂等导入。
- [ ] `context/why` 能解释关键条目的选择与拒绝。
- [ ] 自定义 activity 都有结算器。
- [ ] CrawlerBrain action id 唯一，affordance 和权限校验齐全。
- [ ] 自动 heartbeat 开启前已完成手动 tick 测试。

### LLM 与 RP

- [ ] 每个 LLMNPC 都有正确 persona 和 provider profile。
- [ ] API key 未进入版本库。
- [ ] 本地或云端 provider 通过真实 `sayto` 测试。
- [ ] 并发、队列和 deadline 与 provider 吞吐匹配。
- [ ] RP 编排开启前已配置事件 receiver/target 和行动目录。
- [ ] Builder 知道如何查看 wake、decision、commitment 和 experience candidate。
- [ ] 项目明确哪些数据永远不能由模型直接写入。

完成这份检查表，才算整套插件已经从“安装成功”进入“可用于项目开发”的状态。
