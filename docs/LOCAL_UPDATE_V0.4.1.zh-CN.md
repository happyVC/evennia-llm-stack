# Evennia LLM Stack v0.4.1 本地更新说明

## 更新范围

v0.4.1 在 v0.4.0 的异步限流基础上加入事件驱动 RP 编排，让普通 NPC 行动继续由 crawlerbrain 低成本推进，仅在直接交谈、重要事件、计划冲突和总结等场景唤醒 LLMagent。

本次最终修订还包含：

- 持久化唤醒队列、事件合并、优先级和重启恢复。
- 短期 `RoleplayState`、安全计划补丁、承诺执行和候选经验晋升。
- 服务端快照负责 RP revision；模型应省略 `base_revision`，避免后续对话被示例中的 `0` 误判为过期。
- 损坏的 Unicode 输出先进入 formatter 或同模型修复，不直接执行。
- `RPDecisionLog` 记录实际模型、token 上限、formatter 模型和最终解析阶段。
- 对话对象与输入中提及的第三方明确分离，减少 NPC 对不存在角色说话或叫错名字。
- 新增 `activity.0002` 索引重命名迁移，消除 Django 6 的待生成迁移漂移。
- `activity` 支持宿主自定义 resolver，并用行锁、事务 savepoint 和失败码保证结算可重入、可诊断。
- `crawlerbrain` 支持禁用需求/行动、按游戏小时漂移、状态覆盖、事件专属正向需求变化和 policy 行动乘数。
- NPC tick 优先处理从未评估和最久未评估的 profile；移动会尊重出口锁、可选排除标记并避免立即折返。
- 通用安装器使用目标游戏的基础 Character typeclass 和中性 LLMNPC 标签，不再依赖实测项目命名。
- `llmagent` 直接使用稳定 logger 模块，最小化宿主初始化时不会因完成日志对象为空而把成功请求转成失败。

## 从 v0.4.0 升级

先备份目标游戏数据库、`server/conf/settings.py`、本地 secret 配置和自定义 crawler action 模块。不要把 API key、数据库凭据或 `secret_settings.py` 提交到仓库。

如果目标游戏已经自行生成过名为 `activity.0002` 的迁移，先比较它与本版本的索引重命名迁移并人工合并迁移图，不要直接覆盖已应用的数据库历史。

在 LLM Stack 仓库更新到 v0.4.1 后，使用目标游戏的 Python 环境重新运行幂等安装器：

```powershell
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --migrate --check
```

如果游戏有专属动作模块：

```powershell
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --crawler-action-module world.my_crawler_actions --migrate --check
```

宿主项目需要自定义活动结算或需求模型时，可在安装器标记块之前配置；安装器重复运行会保留这些值：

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
CRAWLERBRAIN_STATE_DRIFT_OVERRIDES = {"lying down": {"energy": 0.0}}
CRAWLERBRAIN_EVENT_ONLY_INCREASE_NEEDS = ("stress",)
```

不设置 `CRAWLERBRAIN_NEED_DRIFT_PER_GAME_HOUR` 时仍使用原有按分钟漂移，避免旧世界升级后节奏突变。自定义 resolver 必须继承 `activity.tools.ActivityResolver`；加载失败会明确报错，不会静默换回基类。

安装器会保留已存在的 provider 配置和功能开关。先保持 RP 事件路由关闭，完成迁移与基础测试后再逐步启用：

```python
RP_ORCHESTRATION_ENABLED = True
RP_EVENT_ROUTER_ENABLED = False
RP_HEARTBEAT_INTERVAL = 2
```

确认直接交谈和 Builder 诊断正常后，再设置：

```python
RP_EVENT_ROUTER_ENABLED = True
```

## 本地模型建议

LM Studio 的 OpenAI-compatible 地址保持为：

```python
LLMAGENT_PROVIDER_BASE_URL = "http://127.0.0.1:1234/v1"
LLMAGENT_RESPONSE_FORMAT = "auto"
```

五 NPC 实测使用 12B QAT 主模型和 4B formatter。formatter 是可选的，只负责把损坏或非 JSON 的最终输出整理为协议对象：

```python
LLMAGENT_PROVIDER_MODEL = "google/gemma-4-12b-qat"
LLMAGENT_FORMATTER = {
    "base_url": "http://127.0.0.1:1234/v1",
    "model": "qwen/qwen3-4b",
    "response_format": "json_schema",
}
```

`max_tokens=3000` 是本轮复杂 RP 测试使用的单 NPC 上限，不是建议所有请求都消耗 3000 token，也不是安装器的新默认值。可按 NPC 调整：

```text
llmnpc/provider Avery = model=google/gemma-4-12b-qat; max_tokens=3000; response_format=auto
```

本地算力有限时，优先降低并发而不是关闭队列保护：

```python
LLMAGENT_MAX_IN_FLIGHT = 1
LLMAGENT_MAX_QUEUE = 12
LLMAGENT_QUEUE_TIMEOUT = 8
LLMAGENT_REQUEST_TIMEOUT = 180
LLMAGENT_TOTAL_DEADLINE = 210
```

较长 deadline 仅适用于已确认速度较慢的本地模型；云端 provider 应使用更紧的限制。

## 验证

在独立 Evennia 测试宿主运行 `python tools/test_stack.py`，再运行 `python tools/test_installer.py`。

## 回滚

出现问题时先关闭 `RP_EVENT_ROUTER_ENABLED`，crawlerbrain 的低成本行动仍可继续工作。若需完全回到旧反应路径，再关闭 `RP_ORCHESTRATION_ENABLED`。数据库迁移不要直接删除；应先备份并按部署系统的迁移回滚流程处理。
