# V0.8.0：可组合上下文与宿主驱动认知

发布日期：2026-10-11。

这是通用 **Evennia LLM Stack** 的组件升级。提取了游戏项目中可复用的运行机制，
没有打包任何学院课程、地图、人物设定、存档、网页控制台或项目专属命令。
已有游戏不会因为更新依赖而自动切换上下文、改变世界时间或启用认知循环。

## 更新内容

### 1. 整条目上下文运行时

`llmstore.runtime` 新增 `Entry`、`Binding`、`ContextEngine` 和 `assemble`。
宿主按 Life、Chat、Combat 或自定义状态选择信息域，并独立配置各域预算。
必选条目检查数量、版本、权限和有效性；缺失或超限直接报错。
可选条目整条选取，历史按宿主提供的完整往返保留连续末段，不截断正文。
稳定标识去重后只计费一次，冲突内容不能以同一标识合并。

`freeze/restore` 提供输入快照及强制重新授权回调；恢复时不把当前内容冒充历史。
`validate_messages` 核对实际消息和输出预留。计数沿用混合语言估算器，
并非模型 tokenizer 的精确计数，宿主必须配置容量与安全余量。

`llmstore.runtime_store.entries` 提供不更新使用时间的只读持久条目查询。
角色、账号和房间权限先筛选；未知 scope、非空 condition 与无评估器的知识条件拒绝读取。
最新 HP、位置、战况等动态状态仍由游戏权威投影提供。

### 2. 宿主驱动的模型提案

`llmagent.host_runtime` 提供 `StrictHostClient`、`request` 和 `Proposal`。
动作输出只能选择本次合法候选，聊天输出只能是受限长度的字符串。
完整候选表由独立 operations 信息域按宿主预算加入，不能悄悄绕过预算。
每次调用只尝试一次，错误交回宿主；重试和规则代行须由宿主明确管理。
插件不调用游戏命令、不发奖励、不改变关系、不判定任务成功。

### 3. 可选 cognition 组件

新增 `evennia-cognition 0.1.0`，复用 Agency、LLMStore、MemoryGenerationRequest
和 MemoryEvidenceCursor。提供 plan、consolidate、reflect 三种任务和版本化 Plan。
经历整理按已授权证据分批推进；推测与观察事实分开记录；低置信度结果不提升为检索记忆。
模型只能提出已注册活动意图；目标完成仍须 Agency GoalChecker 核验。

输入冻结、版本过期检查、READY 重放、重启恢复和证据去重共同保护任务生命周期。
新认知任务与旧记忆调度／提交入口隔离，避免共享表中的不同协议被错误处理。
长期目标基础仍属于 Agency，没有复制第二套目标系统。

宿主必须实现 `CognitionHost`，提供事实可见性、时钟 tick、当前修订、活动目录、
模型配置以及记忆来源校验。组件没有自己的世界时钟或自动心跳。
它是显式选择的本地认知工作流，不是 Hindsight 故障后的自动回退。

### 4. 通用心理评分核心

新增无 Django 依赖的 `evennia-limbic 0.1.0`：候选评分、分类贡献上限、
语义别名去重、二元接受／拒绝、多候选选择、带来源的偏好与临时情绪衰减。
性格数量、关系维度、情绪名称、权重和阈值全部来自宿主显式规则。
随机值由宿主保存并传入，重试可复用同一结果；插件不自动写世界状态。
没有导入游戏人物、性格分配表、礼物清单或组队职责。

### 5. 有界请求诊断

`llmagent.diagnostics` 提供 `record`、`record_messages`、`record_response` 和 `recent`。
保留最多 20 条／总计 2 MB 的进程内提交尝试，包含实际消息、提示后缀与筛选 trace。
记录不复制配置凭据，超大记录跳过而非截断生产请求，重启后清空。
提交记录不代表请求成功；回复记录不代表语义正确。
诊断可能含私人上下文，调用入口的用户授权和 UI 展示由宿主管理。
本版本不包含游戏项目的维护网页、资料编辑器或发布数据库。

## 组件版本

| 包 | 版本 |
|---|---|
| evennia-llm-stack | 0.8.0 |
| evennia-llmagent | 0.8.0 |
| evennia-llmstore | 0.4.0 |
| evennia-cognition | 0.1.0（新增） |
| evennia-limbic | 0.1.0（新增） |
| evennia-agency | 0.3.0（不变） |
| evennia-activity | 0.2.0（不变） |
| evennia-crawlerbrain | 0.2.1（不变） |

## 安装和迁移

更新目标游戏前先备份，使用该游戏的 Python 环境运行安装器。

```powershell
git checkout v0.8.0
python components/evennia_llm_stack/install_llm_stack.py --game-dir "你的游戏目录" --check
```

默认安装新 Python 包，但不把 cognition 加入 Django app，也不切换旧 Blueprint、
NPC 响应、Agency 或 Hindsight 路径。原接口继续服务未迁移宿主。

启用认知前明确接入宿主接口，再显式注册 app 并迁移：

```powershell
python components/evennia_llm_stack/install_llm_stack.py --game-dir "你的游戏目录" --with-cognition --migrate --check
```

此选项只注册 app；`COGNITION_ENABLED` 仍默认 False。新增迁移仅为
`cognition.0001_initial` 的 Plan 表，没有改动原组件表结构。
在宿主 settings 的安装器管理区块之外配置：

```python
COGNITION_HOST_ADAPTER = "world.cognition_adapter.MyHost"
COGNITION_ENABLED = True
COGNITION_CONTEXT_CAPACITY = 16384  # 必须与实际加载模型匹配
COGNITION_CONTEXT_SAFETY = 1024
```

宿主在初始化完成后调用 `cognition.service.recover()`，在自己的串行调度器中
调用 `cognition.scheduler.pump()`，并保证前台决策优先、网络等待期间不持有世界事务。
停止调度并设置 `COGNITION_ENABLED=False` 可关闭新任务；既有记录保留。
重新运行安装器时如需保留 cognition 注册，应继续带 `--with-cognition`。

调用示例、预算与权限职责见 [通用接入指南](HOST_RUNTIME_V0.8.md)。

## 验证边界

使用新建的标准 Evennia 临时宿主，不加载任何游戏项目 app 或存档。
可复现入口：

```powershell
python tools/test_stack.py
python tools/test_installer.py
python tools/test_stack.py check
python tools/test_stack.py makemigrations --check --dry-run activity llmstore crawlerbrain llmagent agency cognition
```

既有游戏的历史真实模型结果不算本通用组件版本的验收。
未声称完成多人并发、任意游戏自动适配、长期记忆压缩／遗忘、
通用世界书编辑器或模型叙述质量的完整验证。
