---
name: pantheon
description: 用真实 SEC 申报研究美国上市非金融公司。没有点名大师的公司研究、投资建议或研究更新，默认召开投资委员会：全体大师用同一份证据各自独立写底稿，再由主席汇总共识与分歧；用户点名某位大师时由该大师单独研究。也用于批量筛查证券名单、检查观察名单、查询或更新已保存的研究底稿。当前对话撰写底稿，Python 校验并保存。
---

# AI Investment Pantheon

保持当前工作目录，将路径替换为本 Skill 的实际安装位置后执行 `python3 -I -B "<本 Skill 目录>/scripts/pantheon_cli.py"`。研究在当前对话中完成：单人研究由当前对话撰写底稿；投资委员会由当前对话主持，各位委员的底稿可交给子 agent 独立撰写，主席汇总由当前对话完成。Python 负责采集、校验、估值计算和保存。整套对话流程使用当前登录的 Codex 或 Claude Code 会话推理，无需模型 API Key 或 Agents SDK。保存前按下文「证据复核」核对每条结论是否被所引证据支持。

## 检查、研究和更新

- 用户要研究一家公司、询问投资建议或更新研究，但没有点名大师时，按下文「投资委员会」召开委员会，由全体支持该研究模式的大师各自独立研究、主席汇总。用户说「投资委员会」「几位大师一起看」「比较各位大师的看法」时也召开委员会；点名其中几位时，用 `--members <键名,键名>` 只请这几位。
- 用户点名一位大师时由该大师单独研究，例如「用巴菲特的方法」对应 `buffett`，「用芒格的方法」对应 `munger`，「用马克斯的方法」对应 `marks`。先用 `masters` 查看可选大师的键名、对应 Skill 和支持的研究模式，再在 `codex-prepare`、`codex-validate`、`codex-save`、`show`、`watch`、`screen-review` 和 `monitor` 中加 `--master <键名>`，巴菲特可省略该参数。批量筛查（`screen`、`screen-review`）、观察名单（`watch`）和监测待办（`monitor`、`--job`）按单人流程进行，没有点名大师时为巴菲特。每位大师的单人底稿各自成链；委员会的委员底稿另成一链，与单人底稿互不作为基线。
- 用 `storage` 查实际数据库、SEC 联系配置和个人观察名单的位置。沿用同一数据目录进行查询和更新。遇到持久目录写入权限问题时，使用用户已授权的目录，通过 `--data-dir` 显式指定；在已有底稿时先确认旧库位置再切换。
- 用户要查询或更新旧底稿时，先用 `memos --codex` 列出单人底稿的公司、大师和上次研究模式，用 `memos --backend committee` 列出委员会的委员底稿；已知 CIK 时加 `--cik`。沿用匹配底稿的公司、研究形式和模式：上次是委员会就重开委员会，上次是单人研究就沿用该大师；用户指定新研究范围时按新要求处理。只查询单人底稿时用 `show <CIK> --as-of <截止时间> --mode <模式> --codex`，非默认大师另加 `--master <键名>`；只查询委员会时用 `committee-show <CIK> --as-of <截止时间> --mode <模式> --format markdown`。
- 首次联网前用同一 CLI 执行 `sec-contact --status`。仅当 `needs_choice` 为 true，才用用户的语言提示「默认使用维护者邮箱，多人使用时大量请求会标注同一个联系人。你可以直接填写自己的邮箱，或继续运行、稍后更改」。用客户端提供的选择控件（支持自定义输入时启用）显示「继续运行，稍后更改」和「填写我的邮箱」，允许直接输入邮箱。没有选择控件时用对话接受邮箱或「继续」。收到邮箱后安全地作为单一参数调用 `sec-contact -- <邮箱>`，无需用户再确认。选择继续时调用 `sec-contact --continue`。等待选择后接着完成原研究任务。环境变量优先时说明 `SEC_USER_AGENT` 覆盖本地设置。用户日后要求修改时使用同一个命令；只读旧稿、离线任务无需询问。
- 用户要研究或更新真实公司时，用 `resolve "<公司名称或 Ticker>"` 从 SEC 公司目录确认 CIK，再运行 `sync <CIK>`。更新已有底稿时可以直接使用该底稿的 CIK。中文简称可先提出 Ticker 候选，例如英伟达对应 NVDA，再用 `resolve` 核对。出现多个匹配且证券身份仍有歧义时，请用户选择。
- SEC 请求失败时读取错误中的域名和类别。可用 `doctor --check-sec` 分别验证公司目录和数据 API。若当前执行环境的 DNS 或出站联网权限阻止请求，使用宿主提供的权限流程申请仅访问 `www.sec.gov` 与 `data.sec.gov`，获准后重跑原命令。若仍无法联网，在同一数据库中用 `resolve "<公司名称或 Ticker>" --cached-only` 查已同步的发行人，再用 `filings <CIK> --as-of <截止时间>` 核对可用披露；准备研究时加 `--cached-only`，并在汇报中注明最新已入库申报的日期。仅在匹配的发行人有相关 SEC 证据时续用缓存。没有相关证据时，说明首次同步需要宿主能访问上述域名。
- 带情景文件准备研究时，程序会从 `home.treasury.gov` 补取研究截止时点的 10 年期国债收益率。可用 `doctor --check-treasury` 验证该域名；受限时同样申请仅访问 `home.treasury.gov`，或用 `treasury-sync --as-of <截止时间>` 先行导入。仍无法联网时照常研究，材料的 `market_status` 会写明国债收益率未同步。
- 检查观察名单用 `watch <观察名单.csv> --as-of <截止时间> --codex`，需要刷新 SEC 时加 `--sync-sec`。可以使用 [美国大型上市公司名单](assets/us-large-cap.csv)，或用 `storage` 显示的个人观察名单。
- 批量找研究候选用 `screen <ticker,cik 名单.csv> --as-of <截止时间> --output <结果.json>`，按需加 `--sync-sec`。先核对覆盖、口径缺口和新旧规则导致的入围变化，再研究 `research_slots` 内的公司。`review` 名额先完成指明的补证。用户要求继续深研时，用同一截止时间的 `screen` 模式底稿和 `screen-review <结果.json>` 对照核心论点、反证与首要缺口。有旧底稿且需要按同一截止时点重写时使用 `--revise`。用 `--promotions <取舍.json>` 记录按代码索引的取舍，每家公司包含 `alternative`、`reason`、`if_supported` 和 `if_refuted`。默认最多五家进入深研，证据有限时允许留空。
- 单人研究时调用 `codex-prepare <CIK> --as-of <截止时间> --mode <研究模式> --output <数据目录>/prepared/<CIK>-<研究模式>.json`，数据目录以 `storage` 显示为准，非默认大师的文件名用 `<CIK>-<大师>-<研究模式>.json`。终端只返回摘要、`research_key` 和页数，完整材料写在该文件。商业初筛用 `screen`，护城河用 `moat`，财务用 `financial`，综合研究用 `full`。准备时按研究模式补查 SEC 正文和业绩附件，引用 `research.evidence.passages` 中实际支持论点的段落。用户指明某份已同步申报时加 `--filing <申报号>`。仅当有明确的估值情景文件时加 `--scenarios <文件>`。用户提供报价时写进情景文件顶层的 `quote`（字段同 `scenario-template` 的 `quote_template`）；第三方行情须在 `license` 写明数据授权，报价才作为 `Q-` 证据进入材料。`research.evidence.market_status` 不是 `verified` 时，凡涉及价格的结论写“价格未核实”。每个情景的 `discount_rate_basis` 写风险溢价和它的来源，折现率须等于研究截止时点的 10 年期国债收益率加该溢价；不写时底稿完成度为证据有限。要看价格隐含的预期时，在情景文件加 `expectations`（`scenario`、`base_cash_flow`、`rationale`），有已核实报价时材料带 `X-` 反向 DCF 并加载 market-expectations。`research.evidence.classification` 的 `K-` 是林奇六类，用来选估值方法，不评价企业好坏。大师需要或公司为周期型时，材料另有 `research.evidence.cycle` 的 `P-`：最近财年的利润率和资产回报率在公司自身历史区间中的位置（只比自身历史，不代表行业位置），以及全周期正常化现金。`research.evidence.safety` 的 `S-` 是格雷厄姆的财务安全指标和净流动资产价值，旁列的格雷厄姆标准只作参照。巴菲特完整研究另有 `research.evidence.growth` 的 `G-` 增长历史，加载 growth-runway，底稿的 `growth_runway` 给低、中、高三档增速。估值情景的 `growth_basis`（`memo_id`、`case`、`base_cash_flow`）引用已保存底稿的增长区间，`scenario-template` 会预填最近一份；程序核对现金路径隐含的年增速落在区间内，超出时准备失败，不写时底稿完成度为证据有限。周期型的基期现金不高于 `P-` 的正常化现金，资产型另看 `S-` 的净流动资产价值。
- 返回 `unchanged` 时，通过 `show <CIK> --as-of <同一时间> --mode <同一模式> --codex` 回读旧底稿。返回 `ready` 且 `baseline` 有值时，先用 `show`、`baseline.as_of` 和原模式回读旧版，确认编号，结合 `research.changes` 判断哪些结论需要更新。`baseline` 为空时建立首份底稿。
- 用 `codex-page <该文件> --page N` 从第 1 页依次读到最后一页，每页 `content` 的键是该段在 `instructions` 或 `research` 中的路径。读完全部页之后再撰写，不要跳页，也不要直接整体打印该文件，过长的命令输出会被截断。
- 阅读 `instructions` 和 `research`，按返回的 `draft_version` 撰写 JSON。第三版起需要 `judgment`、`claims`、`business_check` 和所选大师的专属字段，巴菲特为 `owner_earnings` 和 `growth_runway`（只有完整研究填写，其他模式填 null），芒格为 `inversion` 和 `incentives`，马克斯为 `priced_in`、`asymmetry` 和 `cycle_position`，以 `instructions` 为准；第四版另有 `text_figures`。在 `screen`、`moat`、`full` 核查谁付款、为什么继续付、何时会失效。每项用一个可在所引 SEC 段落中定位的原句，并写出能影响深研取舍的待证问题。`screen-review` 要求晋级公司和对照公司都完成商业快筛。
- 巴菲特研究在 `financial` 或 `full` 用 `owner_earnings` 保留同份全年申报的净利润、折旧摊销和股数。用证据说明维护投入和增量营运资金假设。保留已核对的字段，缺项填 `null`。程序复算正常与压力情景。披露的历史购置额可为假设提供参考。披露金额和可比期交给 `claims` 核对。补查事项应能改变结论。
- 只出现在 SEC 正文的数字，例如客户集中度、分部或地区收入的文字说明、在手订单和员工人数，写进 `text_figures`，正文仍不写数字。每项给出 `evidence_id`（本轮 `T-` 段落）、从该段逐字摘取并含该数字的 `quote`（20–300 字符，不取带竖线的表格行）、不含数字的中文 `subject`，以及 `value`、`unit`（percent、percentage_points、basis_points、USD、shares、count）和 `scale`（thousand、million、billion、trillion 或空串）。程序核对摘录与数字后在报告中单列，标准化财务事实仍交给 `claims`。
- 第五版在 `moat`、`financial`、`full` 另有 `research.evidence.segment_facts`，是从申报 XBRL 实例读取的分部、地区、产品和客户集中度数字，编号以 `D-` 开头，`members` 写明维度与成员，空 `members` 是合并数。这些数字放进 `claims`，不写进 `text_figures`。同比、差值和利润率只在维度与成员完全相同的条目间比较；分部或地区营收占合并营收的比例用 `operation` 为 `share`，`comparison_id` 取同一申报、同一期间的合并营收。`unit` 为 `pure` 的集中度照抄小数，报告显示为百分比。
- 在 `financial` 或 `full` 检查 `research.evidence.capital_checks`。比较三年和五年增量资本回报及其披露口径，结合再投资、并购、回购、股数变化和偿债判断最重要的资本配置决定。历史回报受并表、周期、利润率、税和资本变动影响。证据不足时指出下一步要看的申报表项、附注或分部数据。定性推断可引用已核对的 `R-` 条目，金额由程序在报告中展示。
- 看到新增披露时说明哪个旧论点受到影响。用户要求重做旧论点或用第三版补齐旧快筛时，在准备材料时加 `--revise`。
- 用户提供带来源的报价和保守与下行情景时，在 `screen` 模式用同一个情景文件准备和保存。用 `screen-review` 的 `deep_research_queue` 比较价格影响，核对报价证券、时点、压力底线及下一项可改变排序的披露。先查有完整压力边际的候选。晋级仍用 `--promotions` 记录具体取舍。
- 将底稿写成 JSON 文件。先用 `codex-validate --prepared <材料文件> --draft <草稿文件>` 预检，按报出的字段和证据修正。通过后按下文「证据复核」复核，再用 `codex-save --prepared <材料文件> --draft <草稿文件> --review <复核结果>` 保存。两条命令沿用准备时的数据库和研究范围。返回 `stale` 时重新准备和核对证据。用 `show <CIK> --as-of <同一时间> --mode <同一模式> --codex --format markdown` 回读校验后的研究报告。向用户呈现完成度、结论与关键证据。用量归入当前 Codex 对话。
- 接手监测待办时，用 `monitor-status` 查看任务，再用 `codex-prepare --job <编号>` 生成材料，待办已记录主导的大师。按同一流程逐页阅读、预检和保存。保存成功后，程序关联底稿并更新待办状态。

## 证据复核

- 复核逐条核对底稿中的结论是否被它自己引用的证据支持：只核对，不补证据、不评价观点、不改写结论。单人研究在 `codex-validate` 通过后、`codex-save` 之前复核；委员会在每位委员通过 `committee-validate --member` 之后、`committee-chair` 之前逐位复核。财务定量结论和原文数字由程序核对，不在复核范围内。
- 单人研究运行 `review-prepare --prepared <材料文件> --draft <草稿文件> --isolation <方式>`，委员会运行 `review-prepare --prepared <委员会目录> --member <键名> --isolation <方式>`。程序写出复核材料，只含结论和所引证据，并返回 `brief`、复核结果应写到的 `review` 路径和预检命令。
- 客户端能派子 agent 时（如 Claude Code），用 `--isolation subagent`，为每份底稿另开一个新的子 agent 复核，不复用撰写底稿的子 agent：把返回的 `brief` 交给它，并把其中的 `pantheon` 换成你实际运行的启动命令；不要附上底稿、研究材料或你自己的看法。客户端不能派子 agent 时（如 Codex），用 `--isolation same-chat`，在当前对话里按 `brief` 完成：只读复核材料，按其中的结论和证据逐条判断，不凭撰写时的印象补全。这种复核者已经看过底稿，报告会注明独立性只靠流程约束，向用户汇报时说明这一点。
- 复核员用 `codex-page <复核材料> --page N` 读完全部页，把结果写到 `review` 路径，用 `review-validate --materials <复核材料>` 预检到 `valid`。之后单人研究用 `codex-validate --prepared <材料文件> --draft <草稿文件> --review <复核结果>` 确认，`codex-save` 带上同一个 `--review`；委员会的复核结果固定写在 `reviews/<键名>.json`，`committee-validate --member`、`committee-chair` 和 `committee-save` 会自动读取。
- 判为不支持或证据不相关的结论会让底稿完成度降为证据有限，并列在完成度依据的最前面；委员会主席不能把它写进共识。作者可以按复核理由修改这些结论，例如补引正确的证据或收窄说法，然后重新预检、重新运行 `review-prepare` 并重新复核；底稿一改，旧的复核结果就失效。不要为了通过复核改变结论本身的立场。
- 没有复核也能保存，但报告标明「未经证据复核」。本研究入口始终先复核再保存。

## 投资委员会

- 运行 `committee-prepare <CIK> --as-of <截止时间> --mode <研究模式>`，没有点名大师时省略 `--members`。程序只准备一份证据，全体委员共用，结论才能比较；每位委员仍只加载自己的大师 Skill 和共用的专业 Skill。有的大师有入会条件，例如马克斯需要已核实报价：没有点名委员时，条件未满足的大师不入会，结果的 `excluded` 写明谁未入会、缺什么和怎样补齐，向用户说明；用户要他参加时用 `--members` 点名，他涉及价格的结论写价格未核实。材料写在返回的 `prepared` 目录，`independent_drafts` 依次列出每位委员的材料文件、页数、底稿路径和 `brief`。`--revise`、`--filing`、`--scenarios` 和 `--cached-only` 的用法与 `codex-prepare` 相同，`--output` 指定材料的上级目录。返回 `unchanged` 时，用结果中的 `show` 命令回读上次的委员会。返回 `ready` 且委员材料的 `baseline` 有值时，该委员结合 `research.changes` 和上次委员会中自己的底稿判断哪些结论需要更新。
- 委员必须独立成稿，看不到其他委员的底稿，避免被先写的观点带偏。客户端能派子 agent 时（如 Claude Code），为每位委员各开一个子 agent 并行撰写：把该委员的 `brief` 交给它，并把其中的 `pantheon` 换成你实际运行的启动命令；不要附上其他委员的材料、底稿或你自己的看法。等每个子 agent 都回报 `valid` 后再进入主席步骤；回报失败时把同一份 `brief` 重新交给新的子 agent。
- 客户端不能派子 agent 时（如 Codex），在当前对话里按 `independent_drafts` 的顺序逐位完成：只用该委员的材料文件，用 `codex-page` 从第 1 页读到最后一页，按其 `instructions` 写底稿，再用 `committee-validate --prepared <目录> --member <键名>` 预检到 `valid`，然后才开始下一位。写后一位时不回看前一位的底稿，也不因后写的委员改动已通过预检的底稿。这种独立性靠流程约束，没有技术隔离，向用户汇报时说明这一点。
- 全部委员通过预检并按「证据复核」完成复核后，运行 `committee-chair --prepared <目录>`。程序复核每份委员底稿和它的证据复核，提取可比字段（研究状态、证据把握、结论、最强反证、改变判断的条件和复核结果）并统计意见分布，写出主席材料。用 `codex-page <主席材料> --page N` 逐页读完，再按其 `instructions` 把主席汇总写到 `drafts/chair.json`，包含 `summary`、`consensus`、`disagreements` 和 `next_evidence`。主席只比较和汇总，不重新研究，不替委员改结论，也不另给委员会研究状态；分歧本身就是结论，委员研究状态不同时必须写出分歧。
- 用 `committee-validate --prepared <目录> --chair` 预检主席汇总，再用 `committee-save --prepared <目录>` 一并保存全部委员底稿和主席汇总。生成主席材料后改动过委员底稿或复核结果时会返回 `stale`，重新运行 `committee-chair` 后按新材料重写汇总；证据变化时重新运行 `committee-prepare`。保存后用 `committee-show <CIK> --as-of <同一时间> --mode <同一模式> --format markdown` 回读，向用户呈现委员会意见是否一致、各位委员的研究状态、结论与最强反证、主要分歧及如何裁决、下一步证据和完成度。需要某位委员的全文时，使用报告「委员底稿」一节的命令。
