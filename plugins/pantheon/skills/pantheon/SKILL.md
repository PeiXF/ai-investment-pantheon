---
name: pantheon
description: 在 Codex 对话中用真实 SEC 申报研究美国上市非金融公司、批量筛查证券名单、检查观察名单、查询或更新已保存的研究底稿。当前对话撰写底稿，Python 校验并保存。
---

# AI Investment Pantheon

保持当前工作目录，将路径替换为本 Skill 的实际安装位置后执行 `python3 -I -B "<本 Skill 目录>/scripts/pantheon_cli.py"`。当前 Codex 对话是唯一的研究 Agent，直接依据返回的方法和证据写底稿。Python 负责采集、校验、估值计算和保存。整套对话流程使用当前登录会话推理，无需模型 API Key 或 Agents SDK。

## 检查、研究和更新

- 研究由一位投资大师主导，默认是巴菲特（`buffett`）。用户点名其他大师时，例如「用芒格的方法」对应 `munger`，先用 `masters` 查看可选大师的键名、对应 Skill 和支持的研究模式，再在 `codex-prepare`、`codex-validate`、`codex-save`、`show`、`watch`、`screen-review` 和 `monitor` 中加 `--master <键名>`。未点名时省略该参数。每位大师的底稿各自成链，不以其他大师的底稿作为基线。
- 用 `storage` 查实际数据库、SEC 联系配置和个人观察名单的位置。沿用同一数据目录进行查询和更新。遇到持久目录写入权限问题时，使用用户已授权的目录，通过 `--data-dir` 显式指定；在已有底稿时先确认旧库位置再切换。
- 用户要查询或更新旧底稿时，先用 `memos --codex` 列出本地公司、大师和上次研究模式；已知 CIK 时加 `--cik`。沿用匹配底稿的公司、大师和模式，用户指定新研究范围时按新要求处理。只查询时用 `show <CIK> --as-of <截止时间> --mode <模式> --codex`，非默认大师另加 `--master <键名>`。
- 首次联网前用同一 CLI 执行 `sec-contact --status`。仅当 `needs_choice` 为 true，才用用户的语言提示「默认使用维护者邮箱，多人使用时大量请求会标注同一个联系人。你可以直接填写自己的邮箱，或继续运行、稍后更改」。用客户端提供的选择控件（支持自定义输入时启用）显示「继续运行，稍后更改」和「填写我的邮箱」，允许直接输入邮箱。没有选择控件时用对话接受邮箱或「继续」。收到邮箱后安全地作为单一参数调用 `sec-contact -- <邮箱>`，无需用户再确认。选择继续时调用 `sec-contact --continue`。等待选择后接着完成原研究任务。环境变量优先时说明 `SEC_USER_AGENT` 覆盖本地设置。用户日后要求修改时使用同一个命令；只读旧稿、离线任务无需询问。
- 用户要研究或更新真实公司时，用 `resolve "<公司名称或 Ticker>"` 从 SEC 公司目录确认 CIK，再运行 `sync <CIK>`。更新已有底稿时可以直接使用该底稿的 CIK。中文简称可先提出 Ticker 候选，例如英伟达对应 NVDA，再用 `resolve` 核对。出现多个匹配且证券身份仍有歧义时，请用户选择。真实同步失败时说明数据截至已入库披露的时间。
- 检查观察名单用 `watch <观察名单.csv> --as-of <截止时间> --codex`，需要刷新 SEC 时加 `--sync-sec`。可以使用 [美国大型上市公司名单](assets/us-large-cap.csv)，或用 `storage` 显示的个人观察名单。
- 批量找研究候选用 `screen <ticker,cik 名单.csv> --as-of <截止时间> --output <结果.json>`，按需加 `--sync-sec`。先核对覆盖、口径缺口和新旧规则导致的入围变化，再研究 `research_slots` 内的公司。`review` 名额先完成指明的补证。用户要求继续深研时，用同一截止时间的 `screen` 模式底稿和 `screen-review <结果.json>` 对照核心论点、反证与首要缺口。有旧底稿且需要按同一截止时点重写时使用 `--revise`。用 `--promotions <取舍.json>` 记录按代码索引的取舍，每家公司包含 `alternative`、`reason`、`if_supported` 和 `if_refuted`。默认最多五家进入深研，证据有限时允许留空。
- 调用 `codex-prepare <CIK> --as-of <截止时间> --mode <研究模式> --output <数据目录>/prepared/<CIK>-<研究模式>.json`，数据目录以 `storage` 显示为准，非默认大师的文件名用 `<CIK>-<大师>-<研究模式>.json`。终端只返回摘要、`research_key` 和页数，完整材料写在该文件。商业初筛用 `screen`，护城河用 `moat`，财务用 `financial`，综合研究用 `full`。准备时按研究模式补查 SEC 正文和业绩附件，引用 `research.evidence.passages` 中实际支持论点的段落。用户指明某份已同步申报时加 `--filing <申报号>`。仅当有明确的估值情景文件时加 `--scenarios <文件>`。
- 返回 `unchanged` 时，通过 `show <CIK> --as-of <同一时间> --mode <同一模式> --codex` 回读旧底稿。返回 `ready` 且 `baseline` 有值时，先用 `show`、`baseline.as_of` 和原模式回读旧版，确认编号，结合 `research.changes` 判断哪些结论需要更新。`baseline` 为空时建立首份底稿。
- 用 `codex-page <该文件> --page N` 从第 1 页依次读到最后一页，每页 `content` 的键是该段在 `instructions` 或 `research` 中的路径。读完全部页之后再撰写，不要跳页，也不要直接整体打印该文件，过长的命令输出会被截断。
- 阅读 `instructions` 和 `research`，按返回的 `draft_version` 撰写 JSON。第三版起需要 `judgment`、`claims`、`business_check` 和所选大师的专属字段，巴菲特为 `owner_earnings`，芒格为 `inversion` 和 `incentives`，以 `instructions` 为准；第四版另有 `text_figures`。在 `screen`、`moat`、`full` 核查谁付款、为什么继续付、何时会失效。每项用一个可在所引 SEC 段落中定位的原句，并写出能影响深研取舍的待证问题。`screen-review` 要求晋级公司和对照公司都完成商业快筛。
- 巴菲特研究在 `financial` 或 `full` 用 `owner_earnings` 保留同份全年申报的净利润、折旧摊销和股数。用证据说明维护投入和增量营运资金假设。保留已核对的字段，缺项填 `null`。程序复算正常与压力情景。披露的历史购置额可为假设提供参考。披露金额和可比期交给 `claims` 核对。补查事项应能改变结论。
- 只出现在 SEC 正文的数字，例如客户集中度、分部或地区收入的文字说明、在手订单和员工人数，写进 `text_figures`，正文仍不写数字。每项给出 `evidence_id`（本轮 `T-` 段落）、从该段逐字摘取并含该数字的 `quote`（20–300 字符，不取带竖线的表格行）、不含数字的中文 `subject`，以及 `value`、`unit`（percent、percentage_points、basis_points、USD、shares、count）和 `scale`（thousand、million、billion、trillion 或空串）。程序核对摘录与数字后在报告中单列，标准化财务事实仍交给 `claims`。
- 第五版在 `moat`、`financial`、`full` 另有 `research.evidence.segment_facts`，是从申报 XBRL 实例读取的分部、地区、产品和客户集中度数字，编号以 `D-` 开头，`members` 写明维度与成员，空 `members` 是合并数。这些数字放进 `claims`，不写进 `text_figures`。同比、差值和利润率只在维度与成员完全相同的条目间比较；分部或地区营收占合并营收的比例用 `operation` 为 `share`，`comparison_id` 取同一申报、同一期间的合并营收。`unit` 为 `pure` 的集中度照抄小数，报告显示为百分比。
- 在 `financial` 或 `full` 检查 `research.evidence.capital_checks`。比较三年和五年增量资本回报及其披露口径，结合再投资、并购、回购、股数变化和偿债判断最重要的资本配置决定。历史回报受并表、周期、利润率、税和资本变动影响。证据不足时指出下一步要看的申报表项、附注或分部数据。定性推断可引用已核对的 `R-` 条目，金额由程序在报告中展示。
- 看到新增披露时说明哪个旧论点受到影响。用户要求重做旧论点或用第三版补齐旧快筛时，在准备材料时加 `--revise`。
- 用户提供带来源的报价和保守与下行情景时，在 `screen` 模式用同一个情景文件准备和保存。用 `screen-review` 的 `deep_research_queue` 比较价格影响，核对报价证券、时点、压力底线及下一项可改变排序的披露。先查有完整压力边际的候选。晋级仍用 `--promotions` 记录具体取舍。
- 将底稿写成 JSON 文件。先用 `codex-validate --prepared <材料文件> --draft <草稿文件>` 预检，按报出的字段和证据修正。再用 `codex-save --prepared <材料文件> --draft <草稿文件>` 保存。两条命令沿用准备时的数据库和研究范围。返回 `stale` 时重新准备和核对证据。用 `show <CIK> --as-of <同一时间> --mode <同一模式> --codex --format markdown` 回读校验后的研究报告。向用户呈现完成度、结论与关键证据。用量归入当前 Codex 对话。
- 接手监测待办时，用 `monitor-status` 查看任务，再用 `codex-prepare --job <编号>` 生成材料，待办已记录主导的大师。按同一流程逐页阅读、预检和保存。保存成功后，程序关联底稿并更新待办状态。
