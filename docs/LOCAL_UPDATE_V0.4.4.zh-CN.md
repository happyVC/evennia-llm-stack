# LLM Stack v0.4.4 本地升级与验证指南

升级对象只有 `evennia-llm-stack 0.4.4` 和 `evennia-llmagent 0.4.4`；
Activity、CrawlerBrain、LLMStore 版本不变。

## 固定流程

1. 备份游戏数据库并记录恢复位置。
2. 安装本地 v0.4.4 源码。
3. 运行 `evennia migrate` 与 `evennia check`。
4. 运行 `evennia llmregistry bootstrap --plan`，不得跳过 Plan。
5. 在 `secret_settings.py` 或环境设置中配置
   `LLMAGENT_CREDENTIALS = {"别名": "真实密钥"}`。
6. 审核 Endpoint、Preset、Route、Profile override 和最终参数。
7. 运行 `evennia llmregistry bootstrap --apply`。
8. 再次运行 Plan，确认 `apply_required=false` 且全部为 `unchanged`。

迁移不会自动接管模型。若不 Apply，所有尚无 Route 的用途继续走 v0.4.4 legacy
兼容解析。Apply 后不要再用 `llmnpc/provider` 或 `llmtest/all` 修改已接管用途。

## 验证清单

```text
evennia check
evennia makemigrations llmagent --check --dry-run
evennia test --settings settings.py llmagent
evennia-llm-stack-install <game-dir> --dry-run
```

还应核对六个用途的 model、temperature、max_tokens、response_format、
provider_options 与审计快照一致；`decision.repair` 无激活路由时应复用主请求快照。
真实模型验证必须在隔离数据库依次覆盖普通决策、Conversation、Memory、
RP proposal/render 和路由热切换。LM Studio 不可用时要明确记录“未做真实模型验证”。

## 回退

回退前先停止新请求。删除或停用新 TaskRoute 即可让无路由用途恢复 legacy 解析；
旧 Profile 字段从未被 Bootstrap 改写。生产回退优先使用
`llmregistry/rollback <change-id>` 保留审计链。数据库结构回退应在备份副本演练，
不要直接删除历史表。
