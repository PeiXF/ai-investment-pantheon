# AI Investment Pantheon

- 在本项目目录完成开发、测试和研究。
- 三条不变原则：能算的放进 Python，不让模型做算术；Skill 之间不能重叠，每位大师只加载自己的 Skill 和共用的专业 Skill；没有证据支撑的判断不写，必须写的要明确标出。
- 证据分三级，每条结论标明来源等级：一级为 SEC 申报和政府官方数据，二级为公司自行发布的材料（如 8-K 附件中的新闻稿、演示材料），三级为第三方来源，接入前先确认并记录数据授权。
- 模型推理使用项目用户当前登录的 Codex 或 Claude Code 会话和该账户的额度。Python 负责证据准备、数值校验、估值复算和底稿存储。项目不得接入独立模型服务、读取模型密钥或在额度不足时切换后端。
- SEC EDGAR 是披露数据来源。验收使用冻结样本或缓存，独立于 Codex 推理。需要查阅现有报告时，使用相同的数据目录。
- 撰稿时用 `codex-prepare --output` 保留材料和研究范围，逐页阅读后保存草稿文件。先用 `codex-validate --prepared ... --draft ...` 预检，修正报出的字段；再用 `review-prepare` 生成证据复核材料，由只读复核材料的复核者写出复核结果并用 `review-validate` 预检；最后用 `codex-save --prepared ... --draft ... --review ...` 保存。这些命令沿用准备时的数据库。收到 `stale` 时重新准备证据再续写。
- 没有点名大师的研究召开投资委员会：`committee-prepare` 为全体委员准备一份共用证据，每位委员只读自己的材料、独立撰写，并用 `committee-validate --member <键名>` 预检，再用 `review-prepare --member <键名>` 逐位做证据复核；全部通过后用 `committee-chair` 生成主席材料，主席汇总用 `committee-validate --chair` 预检，最后用 `committee-save` 一并保存。主席只比较和汇总，不另给研究状态。
- 处理监测待办时，用 `monitor-status` 查看待办，再用 `codex-prepare --job <编号>` 获取材料并按同一流程预检和保存。由保存事务登记关联底稿和完成状态。
- 新增投资大师时按 `docs/development.md` 的「新增投资大师」操作：大师 Skill 放在 `pantheon/skill_resources/masters/<键名>/`，再在 `pantheon/masters.py` 登记。
- 修改运行代码后运行离线测试，并用 `scripts/build_codex_marketplace.py` 重新生成及检查 `plugins/pantheon`。
