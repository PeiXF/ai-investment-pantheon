# AI Investment Pantheon

- 在本项目目录完成开发、测试和研究。
- 模型推理使用项目用户登录的 Codex 会话和该账户的额度。Python 负责证据准备、数值校验、估值复算和底稿存储。项目不得接入独立模型服务、读取模型密钥或在额度不足时切换后端。
- SEC EDGAR 是披露数据来源。验收使用冻结样本或缓存，独立于 Codex 推理。需要查阅现有报告时，使用相同的数据目录。
- Codex 撰稿时用 `codex-prepare --output` 保留材料和研究范围，逐页阅读后保存草稿文件。先用 `codex-validate --prepared ... --draft ...` 预检，修正报出的字段，再用 `codex-save --prepared ... --draft ...` 保存。两条命令沿用准备时的数据库。收到 `stale` 时重新准备证据再续写。
- 处理监测待办时，用 `monitor-status` 查看待办，再用 `codex-prepare --job <编号>` 获取材料并按同一流程预检和保存。由保存事务登记关联底稿和完成状态。
- 修改运行代码后运行离线测试，并重新生成及检查 `skills/pantheon` 和 `skills/ai-buffett`。
