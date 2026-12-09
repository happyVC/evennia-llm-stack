# LLM Stack v0.7.0：Hindsight 与 MemoryEpoch 运维手册

本文面向全新数据库和全新世界，不提供 v0.4.x 本地长期记忆数据迁移。
Evennia 数据库仍是世界事实权威；Hindsight 只保存按认知主体隔离的长期记忆。

## 1. 固定部署版本

仓库提供：

```text
deploy/hindsight/compose.yml
deploy/hindsight/.env.example
```

Compose 固定使用：

```text
ghcr.io/vectorize-io/hindsight:0.8.6
```

不要在正式环境改成 `latest`。升级 Hindsight 时应先在独立 Bank 上重跑
Retain、operation poll、Recall、Epoch 隔离和离线降级测试。

## 2. 使用 LM Studio 启动 Sidecar

先在 LM Studio 中加载模型并开放网络可访问的 OpenAI-compatible Server。容器访问
宿主机时不能使用容器自身的 `127.0.0.1`，默认 Compose 因此使用：

```text
http://host.docker.internal:1234/v1
```

PowerShell：

```powershell
Set-Location deploy\hindsight
Copy-Item .env.example .env
docker compose -f compose.yml config
docker compose -f compose.yml up -d
docker compose -f compose.yml ps
Invoke-RestMethod http://127.0.0.1:8888/health
```

Compose 不携带项目或模型默认值。复制 `.env.example` 后必须显式设置：

```text
HINDSIGHT_API_LLM_MODEL=<your-openai-compatible-model-id>
```

默认 `HINDSIGHT_API_LLM_MAX_CONCURRENT=1`，避免 Hindsight 的睡眠巩固与
Evennia 的即时 Agency/Scene 请求同时挤占本地模型。Hindsight 使用稳定
`HINDSIGHT_API_WORKER_ID`，避免容器重启后遗留无法接管的异步 operation。

首次启动需要下载本地 embedding/reranker 模型，健康检查的 `start_period`
因此为 120 秒。受限网络可以在 `.env` 或 Docker 环境中配置 `HF_ENDPOINT`。

## 3. Evennia 配置

```python
LLMAGENT_EDGE_MEMORY_ENABLED = True
LLMAGENT_MEMORY_GAME_UID = "my-game-stable-id"
LLMAGENT_MEMORY_BACKEND = "hindsight"
LLMAGENT_MEMORY_EPOCH_REQUIRED = True
LLMAGENT_MEMORY_CROSS_EPOCH_RECALL = False
LLMAGENT_MEMORY_EPOCH_GUARD_PATH = (
    f"{GAME_DIR}/server/.llm_memory_epoch_guard.json"
)

LLMAGENT_HINDSIGHT_BASE_URL = "http://127.0.0.1:8888"
LLMAGENT_HINDSIGHT_RETAIN_ASYNC = True
LLMAGENT_HINDSIGHT_RECALL_TIMEOUT = 2
LLMAGENT_HINDSIGHT_RECALL_BUDGET = "low"
LLMAGENT_HINDSIGHT_RECALL_MAX_TOKENS = 800
LLMAGENT_HINDSIGHT_RECALL_TOP_K = 6
LLMAGENT_HINDSIGHT_RECALL_TYPES = (
    "world",
    "experience",
    "observation",
)
LLMAGENT_HINDSIGHT_REFLECT_ENABLED = False
```

`LLMAGENT_MEMORY_GAME_UID` 是部署身份，不是显示名称。创建正式 Bank 后不要修改。
API Key 应通过本机环境或 `secret_settings.py` 提供，不能写入数据库。
不要删掉默认的 `world` 类型；Hindsight 0.8.6 会把客观事件抽取成
`world`，只查询 `experience/observation` 会造成 Retain 成功但 Recall 为空。

首次访问会为全新数据库创建 active Epoch 和数据库外 Guard。若这是可信的首次
部署，但数据库已经存在 active Epoch 而 Guard 尚未建立，可执行：

```text
llmmemory/guard-init = initial v0.7 deployment
```

该命令只接受 `missing` 状态，不会覆盖已有或不匹配的 Guard。

## 4. 日常诊断

Builder 命令：

```text
llmmemory/status
llmmemory/health
llmmemory/epoch
llmmemory/guard
llmmemory/spaces [NPC]
llmmemory/operations [NPC]
llmmemory/recalls [NPC]
llmmemory/trace <id>
```

Hindsight 离线、断线或超时时：

- Recall Trace 进入 `failed` 或 `timed_out`；
- 注入上下文为空；
- Agency、Scene、CrawlerBrain 和普通玩家命令继续；
- Retain 保留相同 operation UUID，按上限退避重试；
- 不会切换到旧 `llmagent.memory` 或其他隐式 Backend。

## 5. 世界重置与回档

### 普通 reload/restart

普通重启不创建 Epoch。启动后确认：

```text
llmmemory/guard
```

返回 `status=ok`，active Epoch UUID 应保持不变。

### 硬重置

在恢复自主 NPC 前执行：

```text
llmmemory/rotate fresh = hard world reset 2026-07-31
```

旧 Epoch 和 Bank 只 sealed，不自动删除。新 Recall 只能创建在新 Epoch。

### 数据库回档

Guard 文件必须与数据库分开保存，恢复数据库时不能用旧副本覆盖 Guard。

安全顺序：

1. 停止 Evennia Server 或关闭 Agency、Scene 和 Edge Memory heartbeat。
2. 恢复 Evennia 数据库。
3. 保留当前 `.llm_memory_epoch_guard.json`。
4. 在 Server 未启动时执行受控分支。
5. 检查 Guard 和新 Epoch 后再启动 Server。

示例：

```powershell
evennia shell -c "from llmagent.models import MemoryEpoch; from llmagent.edge_memory.facade import facade; old=MemoryEpoch.objects.get(status='active'); print(facade.branch_epoch(parent_epoch=old, reason='restore save 2026-07-31', inherit_policy='fresh').epoch_uid)"
evennia start
```

如果只恢复数据库而没有 rotate/branch，数据库中的 Epoch 会与数据库外 Guard
不一致。系统会明确报告 `mismatch`，并关闭 Recall/Retain；不能用
`guard-init` 绕过。应执行 `rotate` 或 `branch` 生成新 Epoch。

## 6. 选择性继承

支持：

- `fresh`：拒绝全部跨 Epoch 记忆；
- `core_only`：只接受 Builder 明确提交的 `memory_type=core`；
- `selected`：接受 Builder 明确选择的单条记忆。

不会自动继承观察、经历或信念。每个继承条目都会在新 Bank 中生成新文档，并记录：

```text
derived_from_epoch
derived_from_memory_id
transfer_reason
source_bank_id
```

示例：

```text
llmmemory/inherit <NPC> = from=<parent-epoch-uuid>; memory=<source-memory-id>; type=core; reason=preserve identity; text=<approved inherited memory>
```

稳定 persona、世界书和硬规则仍由 LLMStore/宿主提供，不应复制成跨 Epoch 经历。

## 7. 双侧备份

Evennia 数据库和 Hindsight volume 必须作为同一恢复点管理，同时保存 Guard 文件。

SQLite 测试环境应先停服，再复制数据库和 Guard：

```powershell
evennia stop
Copy-Item server\evennia.db3 backups\evennia-20260731.db3
Copy-Item server\.llm_memory_epoch_guard.json backups\epoch-guard-20260731.json
```

Hindsight 使用 Compose named volume。先停止 Sidecar，再对只读 volume 打包：

```powershell
docker compose -f deploy\hindsight\compose.yml stop hindsight
docker run --rm -v llmstack-hindsight_hindsight-data:/data:ro -v "${PWD}\backups:/backup" alpine:3.20 tar -czf /backup/hindsight-20260731.tgz -C /data .
docker compose -f deploy\hindsight\compose.yml start hindsight
```

恢复时不要假设两侧时间点完全一致。恢复 Evennia DB 后仍必须创建新 branch Epoch，
避免旧 Hindsight Bank 中存档点之后的未来记忆进入当前时间线。

## 8. 当前安全边界

- NPC Retain 只能消费自己的 Observation Receipt 或被授权 ActivityEvent。
- Canonical Facts 不会直接序列化成 NPC 记忆。
- Bank 地址包含 Game、Epoch、Backend、主体类型和稳定主体 UUID。
- Recall 只读取当前 active MemorySpace。
- MemoryHit 是不完整、可能过期或错误的证据，不能覆盖 GoalChecker、世界状态、
  可用目标或 ActionSpec 白名单。
- `reflect` 默认关闭，只允许未来在睡眠或显式反思任务中单独启用。
