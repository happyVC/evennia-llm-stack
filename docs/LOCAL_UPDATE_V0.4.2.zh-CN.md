# v0.4.2 本地升级与验证

v0.4.2 新增持久长期记忆生成，并将 `llmstore` 独立版本升级到 `0.3.0`。升级前请备份数据库；迁移会检查现有 active `content_hash` 冲突，发现冲突时会停止并报告，不会覆盖数据。

```powershell
git pull --ff-only
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --dry-run
.\install-llm-stack.cmd --game-dir "D:\games\mygame" --migrate --check

cd D:\games\mygame
evennia test --settings settings.py activity llmstore crawlerbrain llmagent
evennia reload
evennia status
```

通用安装仍保持 `LLMAGENT_MEMORY_ENABLED = False` 和 `LLMAGENT_MEMORY_WRITE_MODE = "review"`。宿主完成事件适配和真实模型审核前不要直接启用 AUTO。启用后可用 `llmmemory/status`、`/list` 和 `/show` 观察队列与生成结果。

如果迁移报告哈希冲突，请先在数据库备份或独立副本中确认重复条目的来源，归档或合并冲突后再重跑迁移；不要删除迁移文件或清空正式数据库。
