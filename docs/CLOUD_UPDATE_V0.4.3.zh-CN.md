# LLM Stack v0.4.3 云端更新与发布指南

> `0.4.3` 源码发布版。推送、打 tag 与部署仍是三个独立动作，必须分别获得明确授权。

## 发布前

1. 备份生产数据库和 `settings.py`。
2. 在 staging 使用与生产相同的 Python、Evennia、Django 和数据库后端。
3. 固定 Stack commit，不直接跟随可变分支。
4. 运行安装器 dry-run，人工复核 managed block 外的宿主设置。
5. 确认云端密钥来自环境或秘密管理服务。

## 滚动顺序

```text
停止创建新会话
-> 等待或关闭现有会话
-> 备份数据库
-> 部署固定源码
-> 安装 editable/wheel
-> evennia migrate
-> evennia check
-> 启动服务
-> 保持会话开关关闭做 smoke test
-> 开启玩家会话
-> 最后开启自主会话
```

推荐先将：

```python
LLMAGENT_CONVERSATION_ENABLED = False
LLMAGENT_CONVERSATION_AUTONOMOUS_ENABLED = False
```

完成迁移和 provider smoke test 后，再分别打开。

## 运行观测

重点监控：

- `ConversationTurnRequest` 的 pending、running、failed 数；
- `model_failure`、`idle_timeout`、`location_changed` 等结束原因；
- 单场 turn 数和生成耗时；
- provider 并发、deadline 和 reasoning-only 返回；
- 是否出现同一 `(session, turn_index)` 的重复尝试；
- 会话终态后是否仍有活跃请求。

本地模型可为会话单独配置：

```python
LLMAGENT_CONVERSATION_MODEL = "your-small-structured-output-model"
LLMAGENT_CONVERSATION_REQUEST_BODY = {
    "chat_template_kwargs": {"enable_thinking": False},
}
```

模型名称必须以云端 `/v1/models` 实际返回值为准。

## 回滚

发生异常时先关闭两个会话开关，这不会删除历史审计数据。若必须回退代码：

1. 停止服务并再次备份；
2. 确认旧代码是否能容忍 `0008` 表存在；
3. 只有在明确不保留 v0.4.3 会话数据时，才评估迁移回 `0007`；
4. 恢复代码后运行 `evennia check` 和旧版本回归；
5. 不要用仓库 reset 代替数据库恢复。

## 发布证据

正式发布记录至少应包含：commit、tag、迁移结果、系统检查、测试数、真实模型 E2E、数据库后端、安装器二次 dry-run、受保护资源哈希和已知限制。静态测试不能写成真实模型已验证。
