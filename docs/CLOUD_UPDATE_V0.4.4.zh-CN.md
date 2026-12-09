# LLM Stack v0.4.4 云端更新与发布指南

源码提交、push、tag 和部署是四个独立动作，必须分别获得授权。本指南不授权其中
任何动作。

## 发布前

- 仅发布 `evennia-llm-stack 0.4.4` 与 `evennia-llmagent 0.4.4`。
- 确认 `0012_model_registry`、`0013_model_resolution_audit` 无迁移漂移。
- 确认包副本、发布副本和 player-agent 组件镜像哈希一致。
- 全量测试、安装器二次 dry-run、凭据脱敏和 rollback 冲突测试必须通过。
- 数据库、游戏资料和密钥文件不得进入源码包。

## 云端升级

先备份数据库，再安装包、migrate、check。配置云端自己的
`LLMAGENT_CREDENTIALS`，运行 `bootstrap --plan` 并由管理员审核后才 Apply。
本地和云端的 credential alias 可以相同，但密钥值分别管理。

不要把开发机 Bootstrap 产生的数据库直接覆盖云端数据库。不要在迁移中自动接管
Route。备用模型自动执行默认关闭，除非未来版本另有经过容量和成本审核的设计。

## 验收与回退

验证每个激活用途的解析快照及一次真实请求；敏感命令输出不得出现密钥。故障时先
停用新 Route 或执行冲突安全的 rollback，再确认 legacy 路径恢复。发布记录必须
区分静态/测试验证和真实 Provider 成功。
