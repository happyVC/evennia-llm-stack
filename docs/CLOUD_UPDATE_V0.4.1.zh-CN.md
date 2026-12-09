# Evennia LLM Stack v0.4.1 云端更新说明

## 发布状态

本文件随 v0.4.1 发布提交一起维护。本轮会把 `main` 推送到 GitHub，但提交、push、tag 和 GitHub Release 仍是相互独立的动作；推送源码不会自动创建 `v0.4.1` tag 或 Release。

正式发布前确认工作区只包含 v0.4.1 文件，并复核：

```powershell
git status --short
git diff --check
git log --oneline --decorate -3
```

得到明确发布授权后再执行：

```powershell
git push origin main
git tag -a v0.4.1 -m "Evennia LLM Stack v0.4.1"
git push origin v0.4.1
```

如使用 GitHub CLI，可在 tag 上传后创建 Release，并引用仓库根目录的 `RELEASE_NOTES.md`。不要在 Release 文本或 CI 日志中粘贴 API key、玩家密码、数据库凭据或本地 secret 文件内容。

## 云端变更摘要

- LLM 调用仍由 v0.4.0 dispatcher 控制并发、排队、超时和单 NPC 未完成请求数。
- v0.4.1 新增持久化 RP wake、短期 RP 状态、安全计划编辑、游戏时间承诺和有证据的经验候选。
- LLM 只返回受限建议；世界事实、关系值、背包和硬锚点仍由确定性代码拥有。
- 解析链路可区分 `primary`、`formatter`、`same-model repair` 和 `fallback`，便于统计模型稳定性与成本。
- `RPDecisionLog` 会记录请求时的 provider model、token 上限和 formatter model，但不会记录 API key。
- 模型省略 `base_revision` 时，由服务端 wake snapshot 绑定并发版本；显式提交过期 revision 仍会被拒绝。
- 宿主可以选择 Activity resolver 与 NPC typeclass，并按世界规则禁用需求/行动、配置游戏小时漂移和状态覆盖。
- Activity 结算使用行锁与 savepoint 隔离宿主 resolver 故障；CrawlerBrain 采用最久未评估优先调度，并尊重出口 traverse lock 与排除标记。
- 通用测试不再要求宿主提供专属关系模块或固定名称的 NPC typeclass。
- 发布树已在全新 Evennia 6.0.0 / Python 3.14.5 游戏中应用 12 个迁移并通过 92 项组件测试；1 项可选关系测试按设计跳过，系统检查和组件迁移漂移检查均通过。

## 部署顺序

1. 备份数据库和配置，暂停会触发 NPC wake 的外部流量。
2. 拉取已标记的 `v0.4.1`，在目标虚拟环境中重新运行安装器。
3. 执行 Django/Evennia migrations；确认包含 `activity.0002`、`crawlerbrain.0002_phase3_game_time` 和 `llmagent.0002` 至 `0006`。
4. 运行 `evennia check`、模块测试和 `makemigrations --check --dry-run`。
5. 先以 `RP_EVENT_ROUTER_ENABLED=False` 部署，验证旧直接反应路径与 Builder 诊断。
6. 小范围 NPC 启用 RP orchestration，再开启事件路由，观察队列、延迟、fallback 比例和 stale decision。
7. 逐步扩大 NPC 数量；不要一次性让十名 NPC 都通过环境广播唤醒。

## 云端配置建议

云端 provider 的 key 应由部署平台 secret 注入，不写入 Git：

```python
import os

LLMAGENT_PROVIDER_BASE_URL = "https://provider.example/v1"
LLMAGENT_PROVIDER_MODEL = "your-approved-model"
LLMAGENT_API_KEY = os.environ["LLMAGENT_API_KEY"]
LLMAGENT_RESPONSE_FORMAT = "auto"
```

建议从保守限制开始：

```python
LLMAGENT_MAX_IN_FLIGHT = 2
LLMAGENT_MAX_QUEUE = 12
LLMAGENT_QUEUE_TIMEOUT = 8
LLMAGENT_REQUEST_TIMEOUT = 45
LLMAGENT_TOTAL_DEADLINE = 60
```

是否启用独立 formatter 取决于主模型的结构化输出失败率。只有当日志显示 formatter 能显著降低 fallback，且额外延迟和费用可接受时才启用。

## 上线验收与监控

至少检查以下指标：

- pending/running wake 数、排队时间和总耗时。
- `resolution_stage` 分布以及每种 provider/model 的失败率。
- stale revision、场景变化丢弃和 queue timeout 数量。
- 单 NPC 重复唤醒是否被合并，LLM 生成事件是否发生回环。
- 承诺只能在 crawlerbrain 动作真实完成后变为 fulfilled。
- 候选经验必须有 ActivityEvent 证据且经 Builder 晋升后才进入长期记忆。

快速止损顺序：先关闭 `RP_EVENT_ROUTER_ENABLED`，再按需关闭 `RP_ORCHESTRATION_ENABLED`；保留日志和 wake 表用于诊断。数据库回滚必须使用部署前备份或受控迁移流程，不要直接删表。
