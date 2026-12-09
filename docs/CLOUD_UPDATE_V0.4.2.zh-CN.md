# v0.4.2 云端部署与发布记录

发布对象：`evennia-llm-stack 0.4.2`、`evennia-llmagent 0.4.2`、`evennia-llmstore 0.3.0`。`activity` 与 `crawlerbrain` 保持 `0.2.0`。

部署前检查：

1. 备份数据库并确认目标项目使用预期虚拟环境中的 Stack 源码。
2. 先执行 installer dry-run，检查 settings/cmdset 标记块差异。
3. 运行 `evennia migrate`；若活跃内容哈希冲突预检停止迁移，先人工处理冲突。
4. 运行四组件回归、宿主记忆适配测试和 `evennia check`。
5. 先以 `review` 完成真实模型 shadow 审核，再决定是否在宿主设置中切换 `auto`。

云端仓库发布前应确认提交只包含组件代码、迁移、测试和本版本文档，不包含宿主世界书、角色文本、数据库、API key 或本地验证产物。标签 `v0.4.2` 应指向通过验证的发布提交。

回滚代码时仍应保留数据库备份。新迁移创建的请求、游标和内容哈希约束属于持久数据结构；不要仅通过切回旧代码来假设数据库已自动回滚。
