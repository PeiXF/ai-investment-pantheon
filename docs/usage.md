# AI Investment Pantheon 使用手册

## 持久数据与恢复研究

默认在 `~/.pantheon/` 保存数据。从源码目录、安装包还是插件运行都用这一处，共用同一个研究库和 SEC 联系方式。开发或测试需要另一个研究库时，用 `PANTHEON_DATA_DIR` 或 `--data-dir` 指定；2.8.0 以前在源码目录运行留下的项目内 `.pantheon/` 也要这样指定才会读取。用 `pantheon storage` 查看实际位置。

指定数据目录时，`--data-dir` 优先于 `PANTHEON_DATA_DIR`。`--db` 只覆盖 SQLite 文件路径。

| 文件 | 内容 |
| --- | --- |
| `research.sqlite3` | SEC 申报索引、标准化财务数据、底稿、引用快照、版本关系及运行记录 |
| `sec-user-agent` | SEC 请求使用的项目名和有效联系邮箱或网址 |
| `watchlist.csv` | 用户按需保存的个人观察名单 |

重开 Codex 后，可以直接说「更新上次的英伟达研究」。本地 `memos --codex` 能找回公司和原研究模式，`sync` 同步该公司的新增申报，`codex-prepare` 比较旧底稿和新证据。同一证据与研究设置会复用原有底稿，证据有变化时保存关联旧版的新底稿。用户未使用应用期间的最新申报可以在下一次同步时补齐；更长的历史区间可用 `sync --archive-since` 检查。

升级时研究库沿用原文件，已有底稿照常读取。数据不在默认位置时，用 `PANTHEON_DATA_DIR` 或 `--data-dir` 指向保存 `research.sqlite3` 的目录。旧版本生成的准备材料若在预检时返回 `stale`，沿用同一数据库和研究范围重新准备。保持数据目录与 Skill 安装位置独立。备份前先退出监测及正在写入的研究进程，再备份整个数据目录。

## 同步正式 SEC 数据

SEC 联系方式依次读取 `SEC_USER_AGENT`、`pantheon storage` 所示的 `sec_contact_file` 和 AI Investment Pantheon 的内置值。`.pantheon/` 已加入 Git 忽略规则。示例使用 Apple 的 CIK。其他公司可先用 `pantheon resolve` 查询代码。观察名单支持含 `ticker,cik` 表头的 UTF-8 CSV。

```sh
pantheon sync 320193
pantheon sync 320193 --archive-since 2018-01-01
pantheon filings 320193 --as-of 2025-01-31
pantheon facts 320193 --as-of 2025-01-31 --tag NetIncomeLoss --unit USD --all-versions
pantheon watch /path/to/watchlist.csv --as-of 2025-01-31
pantheon watch /path/to/watchlist.csv --as-of 2025-01-31 --sync-sec
```

- 默认同步 Submissions 的最近申报。加 `--archive-since` 扫描与日期范围相交的历史分页，导入其中达到起始申报日期的申报。Company Facts 每次抓取都会与已存申报号匹配，便于下次补齐延迟出现的财务事实。未索引观察计数出现在同步结果中。
- 财务观察来自 10-K、10-Q 和相应的 /A，由 Company Facts 提供标准 US GAAP 与 DEI 实体级数值。8-K 和 8-K/A 保留支持条目的分类、接收时间和 SEC 申报索引。Item 2.02 标为业绩公告，正式财务金额与期间以定期报告为准。财务观察保留原始标签、单位、起止日、申报号、来源、披露时点和采集时间。同一期间不同值并存，最近披露排序无法区分时标记 `ambiguous`。
- 日期截止采用美东当日结束。输入带时区的 ISO 8601 时间可精确到盘中。按 SEC 接收时间判断可见性，缺时间时延迟到披露日结束。历史展示依据已入库申报的披露时间。SEC 对同一 accession 的事后数据处理仍可能产生多个值，Company Facts 本身无法恢复这些处理发生的确切历史时刻。
- 时间区间按精确起止日匹配，分别标明时点、单季长度、半年、九个月、年度及其他区间。区间类型由天数范围判定，财政季度标签以公司披露为准。应用保留实际单位，避免自动换汇或把累计值与单季值相加。底稿以同申报、同币种、同期间的经营现金流减披露的购置支出，保留两项观察的出处。同一申报同时提供生产性资产购置和固定资产购置时，使用前者计算，避免重复扣除重叠支出。
- 同步按单进程约每秒 4.8 次请求节流，对暂时错误有限次退避并按需处理 `Retry-After`。多进程并用时，使用方需遵守 SEC 的合计访问频率。SEC 写入采用单次事务。失败排查后重跑原命令即可。
- `watch` 检查当前快照与同模式底稿快照的差异。`latest_periodic_filing` 显示最近一份正式财报申报，`new_earnings_announcements` 从最近三份业绩公告中列出还未纳入底稿的公告。没有底稿时显示最近可见公告。更早的入库公告可用 `filings` 查询。仅显式指定 `--sync-sec` 时才访问 SEC。观察名单始终零模型调用。加 `--format text` 每家公司输出一行摘要，例如「证据有变化，建议更新底稿 · 底稿 #3 · 新申报 2 份」，尚未导入的公司附上 `pantheon sync <CIK>`。
- 首次交互式联网时，输入邮箱保存，或按回车使用维护者的默认邮箱。以后可用 `pantheon sec-contact` 更改，`pantheon sec-contact --status` 显示配置来源。自动化脚本无需应答。公司尚未同步时提示 `pantheon sync <CIK>`。

## 批量筛查

将候选名单存成 UTF-8 CSV，至少两列 `ticker,cik`。名单顺序决定同发行人多类别证券的代表，证券代码冲突、重复项与逐行原因写入报告。可添加 `industry` 作审阅背景，添加 `predecessor_cik,predecessor_through,predecessor_source` 时，先从申报正文确认发行人承继及前身最后可用财年末。应用核对来源是否是关联发行人在截止前已入库的 SEC 申报，并在每个财年保留实际 CIK。前身数据不会代替继承人缺失的当前财务比率。

```sh
pantheon screen examples/us-large-cap.csv --as-of 2026-11-23 --sync-sec \
  --universe-source '已保存的名单快照' --output screening.json
pantheon screen-review screening.json
```

- `screen` 默认读本地数据库，`--sync-sec` 才同步财报。报告保存名单及证据哈希、截止时点、每行筛选原因、全年口径和原始观察。缺数据、口径不适用、超出范围以及未过门槛各有状态。跨年资本开支或权益定义不一致时需要补证。报告使用 SEC 当前发行人元数据核对代码，历史证券身份依赖操作者提供的名单与承继证据。承继证据使用已入库的 SEC 申报正文链接或已缓存的申报附件链接。
- 默认要求最近三个完整可比财年至少两年历史现金差为正、三年 ROIC 中位数至少 10%、保守净债务 / EBITDA 不高于 3 倍、最新财年距研究日不超过 550 天。可用 `--years 5` 复核跨期回报。排序优先现金流连续性、ROIC 下四分位数和中位数，再看杠杆。披露标签缺失时保留缺项，低或非正的资本分母单列核查。正回报与低估值仍需分别研究。
- 默认至多 30 个快筛和补证名额，边界复核至多占三个名额。`stability` 用本次同一批审计后的指标并跑旧规则和新规则，可以复核入围、落选和排名变化。旧规则对照不等于原历史报告的数据快照。
- 排序和门槛只用保守口径：净债务不含租赁、现金不含短期投资、FCF 不扣股权激励。`evidence.supplementary` 另列补充口径，只供展示和口径敏感性提示：`net_debt_with_leases`（加融资租赁和经营租赁负债，方法名写明实际计入的租赁；债务取自合并债务标签时不重复加融资租赁）及其对未调整 EBITDA 的倍数，`net_debt_less_investments`（按 ShortTermInvestments、MarketableSecuritiesCurrent、AvailableForSaleSecuritiesDebtSecuritiesCurrent 的顺序取一项短期投资并记录标签），各年的 `roic_yN_pct_less_investments` 和 `fcf_after_sbc_yN`（扣除现金流量表的 ShareBasedCompensation）。缺标签时这些字段记为 missing，不按零计算，也不影响 `data_as_of`。
- 补充口径让杠杆、FCF 正年数或 ROIC 中位数门槛的结论翻转时，结果行的 `basis_sensitivity` 列出门槛、口径、数值和说明，例如含租赁的净债务 / EBITDA 超过 3 倍而保守口径没有超过。状态和排名不受影响。`metric_coverage` 汇总整批公司每项指标（含补充口径）的 ok、missing、noncomparable 计数和原因码分布。
- 直接标签缺失时，流动负债可用同一份年报的两个日期精确对账。缺少营业利润标签时，可用税前利润与营业外项目复算，并与同一份年报各年度列的营收减经营费用核对。只有可唯一归属、精确对平的组合才用于补缺。对账的日期、分项和来源见 `details.reconciliations`。来源重叠、受限现金口径无法拆开或只能依赖估计舍入时，仍留待核查。
- `screen-review` 对照同一截止时点现有的 `screen` 底稿，默认读取 Codex 底稿，也可用 `--backend <历史来源>` 查看旧来源的底稿。晋级与对照公司都要查清付款方和赚钱方式、客户继续购买的原因、失效路径和可观察信号，并写明会改变研究取舍的待证问题。每项机制引用可在 SEC 摘录中定位的短句。程序检查引用与摘录，机制解释仍需人工对照原文。`needs_business_check` 可通过 `--revise` 在同一截止时点修订旧稿或补证。
- `screen-review` 的 `deep_research_queue` 按 `--limit` 列出优先复核的证券。每家候选保留排价格前后的顺序及 `price_priority`。先放全部压力情景后安全边际仍达 20% 的候选，再放正边际较薄的候选，然后是待核报价或估值、压力下失去价格空间、保守价值本身未提供空间的候选。同档有可比压力边际时按边际排序，其余保留原快筛顺序。排序只影响已经达到同一时点业务和证据要求的候选。
- 先用 `screen-review screening.json --promotions-template choices.json` 生成待填文件：按深研顺序列出可晋级的公司，每家留空 `alternative`、`reason`、`if_supported`、`if_refuted`，边界复核公司另有 `review_resolution`；终端结果的 `promotions_template` 写明各字段含义和可选的对照公司。不晋级的公司直接从文件删除，字段没填完时会逐项报出。文件已存在时不覆盖。
- `--promotions choices.json` 接收按代码索引的取舍记录，每家包含 `alternative`（本轮未晋级且有同截止时点的有据底稿）、`reason`、`if_supported` 和 `if_refuted`。已财务入围但分到 `review` 名额的公司，晋级时还须给 `review_resolution`，字段为 `text` 和 `citations`。仍缺财务证据的公司应补证并重跑筛查。默认深研最多五家，允许零家晋级。`screen` 和 `screen-review` 都无需模型调用。

## 定时监测和研究队列

用观察名单启动监测。可选的 `status` 列接受 `active` 和 `paused`。采集按发行人 CIK 去重，暂停、冲突和无效行在运行输出中可见。

```sh
pantheon monitor examples/us-large-cap.csv --once
pantheon monitor-status --format text
```

省略 `--once` 可持续检查，用 `--interval-seconds` 调整间隔。也可由 macOS LaunchAgent 定期调用 `--once`。监测同步 SEC、对照最近的完整 Codex 底稿筛选事件，并按证据去重登记待研究任务。年报和修订进入筛选，新季报按可比指标变化或证据缺口判断。出现 8-K 业绩公告时根据可用附件选择研究方向，也识别配置的重大合同、收购、融资、会计口径及管理层变化。

`monitor-status` 显示检查记录、候选事件和待研究任务。在已登录的 Codex 会话中用 `codex-prepare --job <编号>` 接手。程序从队列恢复公司、截止时点、模式和事件申报，默认把材料写入数据目录的 `prepared/job-<编号>.json`。材料的研究内容会说明触发事件。

```sh
pantheon codex-prepare --job 1 --output prepared/job-1.json
pantheon codex-validate --prepared prepared/job-1.json --draft draft.json
pantheon codex-save --prepared prepared/job-1.json --draft draft.json
pantheon monitor-status --format text
```

示例将材料写到指定文件。使用自定义数据目录时，各命令沿用同一路径。队列按申报事件或新增财务证据去重。预检及检查失败的草稿保留待办。成功保存时，底稿和完成状态在同一事务写入。重复提交已完成的任务会返回原底稿编号。准备结果若含 `reusable_memo_id`，可从原底稿复用，通过 `codex-save --prepared` 关联待办，无需重写草稿。

## 更新研究底稿

在 Codex 会话中选择 `pantheon` 更新已有公司。本地项目可使用 `$pantheon-local`。程序负责准备证据和校验保存，模型推理使用当前登录账户的 Codex 额度。

```sh
pantheon codex-prepare 320193 --as-of 2025-01-31 --mode financial --output prepared/320193-financial.json
pantheon codex-page prepared/320193-financial.json --page 1
pantheon show 320193 --as-of 2025-01-31 --mode financial --format markdown
```

- 命令行的单人研究默认由巴菲特主导；在对话中没有点名大师时会召开投资委员会，见[投资委员会](#投资委员会)。`pantheon masters` 列出已登记的大师、对应 Skill 和支持的模式。要换一位大师，在 `codex-prepare`、`codex-validate`、`codex-save` 和 `show` 中加 `--master <键名>`，例如用 `--master munger` 按芒格的方法研究，底稿另需反向检验和激励检验两个字段，`financial` 和 `full` 模式还会采集并引用最近一份代理声明（DEF 14A）中关于薪酬考核与关联交易的段落，可先用 `filing-text --master munger` 预取；用 `--master marks` 按马克斯的方法研究，底稿另需价格已反映的预期、上下行不对称和周期位置三个字段，材料另有公司自身的周期位置（`P-`），没有已核实报价时价格判断写价格未核实，研究状态不超过等待；用 `--output` 写出的材料会记住大师，`--prepared` 续写时无需再指定。每位大师的底稿各自成链，同一公司不同大师的研究互不作为基线。`memos` 列出每份底稿所属的大师，`watch`、`screen-review` 和 `monitor` 也可用 `--master` 对照或登记该大师的研究。
- `screen` 侧重业务和近期结果，`moat` 侧重竞争与客户，`financial` 侧重现金流、义务和资本配置，`full` 综合覆盖。各模式按优先级最多装入 16、24、24、36 段，材料上限为 300 kB。配置 SEC 联系信息后，准备时可补取已入库申报正文。用 `--cached-only` 仅用已有缓存，用 `--filing <申报号>` 优先读取指定的已入库申报，用 `filing-text --refresh` 更新正文缓存。
- 选档按经济期间区分年报和更新的季报。同一期间的年报修订若明确只补 Part III，业务证据以原始 10-K 为主。实质性修订或范围不明的修订保留为候选证据。截止时点之后才披露的申报不会进入研究。
- 底稿保存证据快照、此前底稿编号、财务变更、方法指纹、估值假设和 DCF 结果。准备时返回 `unchanged` 即可回读已有底稿。需要在同一证据上修订判断时，准备和保存均使用 `--revise`，并沿用相同的 `--filing`、情景文件和数据路径。
- 论点、反证、证伪条件和优先证据缺口使用结构化字段。披露金额、同比、差值和利润率通过 `claims` 引证并由程序复算。证据有限时仍可保存 `partial` 状态。比较类论断写入的结果只有与程序复算相符才可按引用值归档。
- 只出现在申报正文里的数字用 `text_figures`，带可逐字定位的原文摘录、数字、单位、量级和符号。负数在 `value` 中用 ASCII 负号，摘录保留能验证符号的内容。符号不明时将该数字留作待核。程序核对正文原值，报告单列该数字及引用。
- 报告在每条结论后用方括号标出所引证据的等级：一级为 SEC 申报和政府官方数据，二级为公司自行发布的材料（如 8-K 附件中的新闻稿），三级为第三方来源。「证据分级」一节列出引用数量和缺少一级证据的结论；核心论点只有二级证据时，完成度为证据有限。`pantheon audit` 按大师汇总已保存底稿的完成度和证据等级，可加 `--master`、`--cik` 和 `--format text`。
- `show --format markdown` 以美东时间显示截止日。旧版底稿仍可读取，非 Codex 来源的旧稿可用 `memos --backend <历史来源>` 和 `show --backend <历史来源>` 查询。存档状态用 `usage` 查询。实际推理额度由 Codex 账户显示。
- `moat`、`financial`、`full` 采集正文时，另取最近年报和其后最近季报的 XBRL 实例文件，读取分部、地区、产品或服务和客户集中度维度下的营收、营业利润、毛利、集中度占比、长期资产、折旧摊销和剩余履约义务，以及同一申报的合并营收。实例先按主文件名推断（`*_htm.xml`），找不到再读申报索引，每份申报通常多一到两次请求，走同样的限速。含 DOCTYPE 或实体声明的文件拒绝解析，typedMember 和白名单外的维度跳过，同一概念同一 context 的重复值去重。`filing-text` 结果的 `dimensions` 列出每份实例的来源、事实数和状态：`loaded` 已读取，`absent` 是 SEC 显示没有实例，`rejected` 是未通过安全检查；后两种不会重复请求，`--refresh` 会重试。连接失败列在 `dimensions.unavailable`，下次自动重试。数据库为第 5 版，新增 `dimension_instance` 和 `dimension_fact` 两张表，打开旧库时自动迁移。
- 第五版底稿的证据新增 `segment_facts`，取年报的本财年和上一财年、季报的本季和上年同季，编号以 `D-` 开头，`members` 写明维度与成员，可见时点沿用所属申报。这些数字走 `claims`：同比、差值和利润率只能在维度与成员完全相同的条目间计算；新增 `share` 计算分部、地区或产品营收占同一申报、同一期间合并营收的比例。单位为 `pure` 的集中度在报告中显示为百分比，成员名转成可读标签，例如 `CustomerAMember` 显示为 Customer A。第五版底稿字段与第四版相同，旧底稿照常回读。
- Codex 对话读取材料时用 `codex-prepare ... --output <文件>` 写出完整材料，终端只显示摘要和页数，再用 `codex-page <文件> --page N` 逐页读取。每页不超过约 16 kB，避免 Codex 截断过长的命令输出。

### 断点续写与预检

`codex-prepare --output` 生成的材料文件包含数据库路径、公司、截止时间、模式、申报范围和 `research_key`。退出后可从这个文件继续分页读取，并把 Codex 撰写的草稿单独保存为 JSON。准备、续接、回读时沿用数据目录和原估值情景文件。如用自定义研究方法，也沿用准备时的 `--skills`。

```sh
pantheon codex-validate --prepared prepared/320193-financial.json --draft draft.json
pantheon review-prepare --prepared prepared/320193-financial.json --draft draft.json --isolation subagent
pantheon review-validate --materials prepared/320193-financial-review.json
pantheon codex-validate --prepared prepared/320193-financial.json --draft draft.json --review draft-review.json
pantheon codex-save --prepared prepared/320193-financial.json --draft draft.json --review draft-review.json
```

- `valid` 表示草稿通过预检，`unchanged` 表示可以回读已保存的同一证据底稿。
- `invalid` 返回 `issues`，含草稿字段路径、可定位的证据编号和说明。路径中的数组下标从零开始。修正相应字段后可用原材料重试。
- `stale` 表示待处理的证据、情景或旧底稿已经变化。用同一研究范围重新准备，阅读变化后更新草稿。

预检以只读方式打开 SQLite，失效或草稿错误的退出码为 1。

### 证据复核

预检通过后，由另一位复核者逐条核对结论是否被它自己引用的证据支持。复核覆盖核心论点、最强反证、新披露的影响、研究发现、商业快筛和大师专属字段；财务定量结论和原文数字已由程序复算或定位，不在范围内。

- `review-prepare` 从通过预检的底稿抽出结论，附上每条结论所引证据的原文或数值，写出复核材料（默认为研究材料同目录的 `<文件名>-review.json`），并返回交给复核员的 `brief`、复核结果路径（默认为底稿同目录的 `<底稿名>-review.json`）和预检命令。复核材料不含底稿其余部分，也不含大师名称。`--isolation` 记录复核方式：`subagent` 是只读复核材料的独立子 agent，`same-chat` 是撰写底稿的同一对话，报告会注明后者的独立性只靠流程约束。
- 复核结果为 `{"review_key", "isolation", "verdicts"}`，每条结论一项判定：支持、部分支持、不支持或证据不相关，附理由；支持和部分支持还要给出所依据的证据和从中逐字摘取的原句。`review-validate --materials <复核材料>` 不读数据库，只核对格式、覆盖面和摘录，供复核员自检。
- `codex-validate` 和 `codex-save` 加 `--review` 时，程序按当前证据和底稿重新抽取结论，核对 `review_key` 和每条判定。`review_key` 由研究范围、底稿内容和复核方式算出，底稿改动后旧复核失效，需要重新复核。
- 判为不支持或证据不相关的结论把底稿完成度降为证据有限，排在完成度依据的最前面；研究状态随之按完成度校正。不带 `--review` 也能保存，报告标明「未经证据复核」，`audit` 分别统计经复核的底稿和复核不支持的结论。保存仍在事务内重新检查版本和草稿。`--draft` 省略时从标准输入读取。早期材料文件可沿用原有的显式 CIK、截止时点和 `--research-key` 调用方式，或重新准备后使用 `--prepared`。

### 股东盈余

`financial` 和 `full` 取同份全年申报的净利润与折旧摊销，加减有据的税后终止经营调整，再扣除维护投入和所需新增营运资金。报告显示盈利基期、每项来源和用于两种情景的共同股数分母。同一盈利基期可以测试投入上升，也可以用更早的可比低盈利年度测试。维护投入和增量营运资金按有来源的经营假设填写。来源不足时保留已经核对的利润、折旧、股数或历史现金桥，把缺项标成待核查。估值情景需另外提供适用的输入。

### 新增投入资本回报与资本配置

`financial` 和 `full` 底稿用相隔三年和五年的财年端点计算历史增量回报代理值。分子是营业利润按当年报告有效税率估算的税后经营利润之差。分母是年末投入资本之差，投入资本以股东权益加有息债务减现金及现金等价物近似。要求中间财年连续并核对可比口径。端点资本非正、资本增量非正或太小、税前收益或税费不可比时，保留已核对的数据并列出缺口。低资本的核查门槛为有同口径营收的端点低于营收的 2%，小变动门槛为资本增量低于两端较大资本的 10%。这些阈值是应用的研究规则。税率、利润率、融资及并购变化是解读历史结果时需核对的因素。

资本配置并排展示最多五个财年的经营现金流、披露资产购置、收购、回购和分红。有来源时也展示另列业务款、投资、发股、举债和还债。各项保留实际标签和申报。缺披露留空，明确披露零金额则显示零。回购结合同一申报的加权平均稀释股数比较来研究，跨期回购效果还取决于回购价格、股份发行和股权奖励。股数、资本支出与并购付款各保留其披露口径。

研究输入的 `capital_checks` 提供可引用的程序复算摘要。JSON 底稿的 `capital_review` 保留具体金额、历史期间、口径、来源及复查原因。它可用于讨论管理层如何配置资金和还有多少可投资空间。公司整体代理值与单笔投资回报需分别论证。

### 估值

`pantheon value` 用原版脚本复算单个 JSON 情景。它支持 FCFF、FCFE、年末折现、永续或有限终值、股数和适用的比较价格与敏感性。输入小数按原精度送入脚本，输出沿用脚本的六位小数文本。底稿里的 `numeric_input_json` 可直接保存为文件再传给 `pantheon value`。

`pantheon codex-prepare --scenarios <输入文件>` 接收操作方为实际发行人提供的情景。文件需要 `currency`、`basis` 和 `scenarios`。每个情景标为「仅限指定情景」，并注明情景假设及财务观察键。引用的观察须在研究时点已经披露且可唯一核对。比较价为用户输入，需注明来源和时点。现金流、股数、净义务、折现率和终值假设由操作方审核。完整底稿同时保留原插件脚本的 SHA-256。

`pantheon scenario-template <CIK> --as-of <日期> --output <新文件>` 只读本地数据库，按截止时点证据生成情景文件骨架。`basis` 预填最近财年的经营现金流、资本开支、最近可见的流通股数，以及保守口径净债务的债务和现金组成；每行取研究时会解析到的那个版本，带 `role` 和 `evidence_id`，遇到更新或冲突的版本就不预填并写进 `template.gaps`。估值依据可以引用任何已披露的 USD、股数或每股观察，不限于研究证据里的标签。生成审慎、基准两个情景，`share_count` 已填，`assumptions`、`annual_cash_flows`（长度即预测年数）、`discount_rate` 和终值假设留空。已有核对完整的股东盈余底稿时，基准情景的 `cash_flow_candidates` 列出正常情形金额、底稿编号和证据编号，只作参考。`quote_template` 按报价字段留空，`quote_rules` 写明最长有效 7 个日历日等规则；需要价格排序时另补下行情景并填写 `priority`。输出文件已存在时不会覆盖。留空的字段在 `codex-prepare` 时逐项报出，程序不代填假设。

存在指定比较价时，报告还显示终值占比，以及折现率上调 0.5 个百分点、永续增长率下调 0.5 个百分点的逐项复算。若价值落到比较价或以下，报告会指出该情景的价格优势消失。

### 价格参与深研排序

在估值文件加入 `priority`，为同一证券提供两种指定情景和一份统一报价。以下价格和链接为格式示例。

```json
{
  "conservative_scenario": "保守情景",
  "downside_scenario": "下行情景",
  "quote": {
    "cik": "0001045810",
    "ticker": "NVDA",
    "currency": "USD",
    "price": "100.00",
    "kind": "close",
    "as_of": "2026-11-23",
    "source": "https://example.invalid/historical-quote"
  }
}
```

- `basis` 包含可核对的经营现金或利润，以及同底稿时点可用的普通股数。两种情景使用该股数和同一预测期限、现金流类型及终值类型。下行情景要体现较弱现金路径。用实际美元和股数填写情景，指定公司的股份口径由提供方与复核者查证。
- 报价是操作方提供的记录。应用校验 CIK、代码、USD、时间和 HTTPS 来源格式，同股类、实际成交及拆股口径由操作者复核。`close` 可用交易日期，按美东日终计入可用证据。`intraday` 需要带时区的时点。相距研究截止超过七个美东日历日的报价标为过期，晚于截止的输入会被拒绝。
- 两个情景都做折现率上调 0.5 个百分点的压力测试。永续终值另做增速下调及两项同时变动。用下行值与全部压力值中最低的每股价值计算安全边际，即 `(价值 − 报价) / 价值`。普通股权益落为非正时判为压力下价格优势消失。压力资料不全的候选留待补证。20% 和七天是本应用的研究规则。
- 将同一情景文件传给 `screen` 模式的 `codex-prepare` 和 `codex-save`，再对同截止时点的筛查文件运行 `screen-review`。每家公司使用自己的情景和报价。`--promotions` 继续由操作者明确记录选择及对照理由。

### 报价和国债收益率进证据包

带 `--scenarios` 准备研究时，证据包多出 `market` 和 `market_status` 两项，说明报价和 10 年期国债收益率能否使用。不带情景文件的研究没有这两项，指纹不会随每日行情变化。

- **报价（`Q-`，三级）。** 报价可以写在情景文件顶层的 `quote`，也可以只写在 `priority.quote`；两处都写时须是同一份报价。第三方行情须在 `license` 写明数据授权，例如数据商的条款名称和授权范围，报价才作为 `Q-` 证据进入证据包。没有 `license` 的报价只按原规则参与价格排序，`market_status.quote` 为 `unlicensed`。相距研究截止超过七个美东日历日的报价标为过期（`stale`），不能引用，涉及价格的结论写“价格未核实”。
- **10 年期国债收益率（`Y-`，一级）。** 取美国财政部每日国债平价收益率曲线中研究截止前已公布的最近一个交易日，以美东当日日终为公布时点。`codex-prepare` 和 `committee-prepare` 发现本地没有七天内的数据时，会从 `home.treasury.gov` 下载截止年份的年度文件；`--cached-only` 或离线时照常研究，`market_status.treasury_10y` 写明 `missing` 或 `stale`。也可以先手动导入：

```sh
pantheon treasury-sync --as-of 2025-01-31
pantheon treasury-sync --year 2024 --year 2025
pantheon doctor --check-treasury
```

财政部文档中的 XML 数据源地址在接入时返回 404，程序改用利率页面提供下载的年度 XML 文件，内容格式相同。请求只带通用客户端名称，不带联系方式。

### 折现率和增长的出处、价格隐含的预期、公司类别和财务安全

- **折现率出处。** 情景文件的每个情景可写 `discount_rate_basis`：`{"equity_risk_premium": "0.0614", "source": "风险溢价的来源"}`。准备材料时程序取研究截止时点的 10 年期国债收益率（`Y-`），核对 `discount_rate` 是否等于收益率加风险溢价，不等时直接报错并写出应有的数值。不写 `discount_rate_basis`，或本地没有可用的国债收益率时，估值照常复算，底稿完成度降为“证据有限”，并写明是哪个情景的折现率缺出处。程序不代填风险溢价。
- **增长出处。** 巴菲特的完整研究（`--mode full`）材料带增长历史（`G-`）并加载 `growth-runway`（其他研究只在公司为快速增长或稳定增长型时带 `G-`，不写增长区间），底稿的 `growth_runway` 给低、中、高三档预测期年增速及各自依据。保存后，情景文件的每个情景可写 `growth_basis`：`{"memo_id": 底稿编号, "case": "low、mid 或 high", "base_cash_flow": "预测期第一年之前的基期现金"}`。程序从基期现金和预测期末年现金算出年增速，核对它落在所引底稿的区间内（容差 0.05 个百分点），底稿须是同一家公司、研究截止不晚于本次研究；不符时准备材料直接报错。不写 `growth_basis` 时估值照算，底稿完成度降为“证据有限”。`scenario-template` 会预填最近一份带增长区间的底稿编号，审慎情景取 low，基准情景取 mid，基期现金由操作方填写。
- **价格隐含的预期（`X-`）。** 情景文件顶层可加 `expectations`：`{"scenario": "情景名", "base_cash_flow": "90000000", "rationale": "基期现金取自哪里"}`。所选情景须有永续终值和股数，FCFF 情景还须有 `equity_adjustments`。有已核实报价时，程序沿用 DCF 脚本的年末时点反向求解价格隐含的预测期增速、历史增速须延续的年数和按历史增速的隐含回报，并给出折现率 ±1 个百分点、终值增速 ±0.5 个百分点的敏感性；材料随之加载 `market-expectations` 专业 Skill。报价未核实时只记录 `price_unverified`，不加载该 Skill。所选情景引用了增长区间时，记录另写价格隐含的增速低于、落在还是高于该区间。
- **基准概率（`B-`）。** 反向 DCF 解出增速后，材料另带一条 `B-`：与公司最近财年收入同一规模档的美国非金融 10-K 公司，在与反向 DCF 预测年数相同的窗口（5 年或 10 年）里，收入名义复合增长达到价格隐含增速的比例。窗口分达到、未达到和期间退出三种结果，比例同时给全部样本和只算存续公司两个口径，另给隐含增速在存续公司中的分位和存续公司增长的分布。数据来自随版本附带的全市场表 `pantheon/finance/base_rate_table.py`，研究时不下载；按研究截止日选用当时已全部申报的一版，每年 10 月 1 日起（纽约时间）可用上一年结束的窗口。规模档按最近财年收入在 5000 万、2.5 亿、10 亿、50 亿和 250 亿美元处划分，窗口少于 100 个的档与相邻档合并。反向 DCF 解出的是现金增长，只有利润率不变时才与收入增长可比，记录写明这一点和样本的局限。没有随附基准表、反向 DCF 没有解出增速、预测年数不是 5 或 10 年、截止时没有全年收入或还没有完整窗口时，记录为 missing 并写明原因。`B-` 的证据等级和数据授权跟随 `X-`：报价来自第三方时同为三级。
- **公司类别（`K-`）。** 每次研究都按林奇六类给公司归类：用连续财年的净利润复合增长（首末年利润不全为正时用收入）分缓慢增长、稳定增长、快速增长，用最多 10 个财年的营业利润率（未申报营业利润时用税前利润率）波幅和收入最大降幅判断周期型（增长分档看最近 6 个财年；利润率波幅不低于 20 个百分点而收入降幅不够时写明周期性未确认，材料照样带 `P-`），用近两年亏损后转盈判断困境反转，有已核实报价时用账面净资产与市值之比判断资产型。收入取最近一段连续财年所用的收入科目，公司换过科目时不会只读到旧科目。结果写明所用门槛和书中区间，只用于选择估值方法和调度研究资源。周期型不再按增长分档，测得的增速只作参考。按类别调度：资产型、困境反转型和周期型在 `screen`、`moat` 模式追加 `financial-forensics` 的方法（不加载估值交接模板），周期型带 `P-`，快速增长和稳定增长型带 `G-` 增长历史，三位大师相同；`growth-runway` 仍只在巴菲特的完整研究加载。`codex-prepare` 和 `committee-prepare` 的摘要用 `classification` 写明类别，用 `dispatch` 列出按条件追加了什么；类别无法判断时不追加。周期型公司的估值情景须在 `growth_basis` 写明基期现金：审慎和基准情景（增长取低档、中档）不能高于 `P-` 的全周期正常化现金，否则准备失败；乐观情景（高档）可以高于，报告标明景气假设。资产型公司须有可用的净流动资产价值（`S-`）。缺基期现金或净流动资产价值时估值照算，底稿完成度为“证据有限”。
- **周期位置（`P-`）。** 需要它的大师（目前是马克斯）的材料另有两条记录：最近一个财年的营业利润率（未申报营业利润时用税前利润率），以及同一利润除以期初期末平均总资产，各自在公司自身最多十个连续财年区间中的位置。`range_position` 为 0 表示历史最低、1 表示历史最高，按区间三等分给出高位、中位、低位，历史数值没有波动时为无波动；连续财年不足五年或最近财年缺数据时为 missing。这两条只比较公司自身历史，行业所处位置看同行对比（`N-`）。同一组记录另有全周期正常化现金：最多十个连续财年的（经营现金流 − 资本开支）÷ 收入取平均，乘以最近财年收入。公司归为周期型或周期性未确认时，材料不论哪位大师都带这组记录。
- **财务安全（`S-`）。** 每次研究都有：流动比率、营运资金与长期债务之比、利息保障倍数、盈利稳定性、股息记录和净流动资产价值；有已核实报价时另有市值与净流动资产价值之比（三级）。旁列格雷厄姆的标准和它针对的投资者（前四项给防御型投资者，净流动资产价值三分之二给积极型投资者），只作参照。马克斯的上下行不对称在有可用的 `S-` 时须至少引用一条。

### 同行对比

`moat` 和 `full` 研究的材料带同行对比（`N-`）：公司与年报点名的竞争对手、同 SIC 且收入在公司 1/10 到 10 倍之间的公司在同一财年的收入增长、利润率、毛利率和资产回报率，以及行业所处的周期位置。同行名单在准备材料前保存一次，截止时点的最新年报不变就不必重做：

```sh
pantheon peers-prepare 320193 --as-of 2025-01-31
# 读 output 文件里的竞争段落，按其中说明把点名对手写到 named_file
pantheon peers-save --prepared <output> --named <named_file>
```

`peers-prepare` 只读最新年报的竞争段落，联网时会先缓存年报原文，`--cached-only` 只用本地缓存。点名对手文件列出年报点名的每家对手和它所在段落的编号，程序核对名称确实出现在该段落。`peers-save` 会从 SEC 下载公司目录、同 SIC 公司名单和 XBRL frames 年收入，并同步最多 10 家同 SIC 同行和全部点名对手的申报，运行前在对话里征得用户同意。frames 的收入只用来挑选同行；对比数值按研究截止时点从各家申报读取。按 20-F 申报的境外对手没有 10-K 的 us-gaap 数据，最近财年与公司相差超过 400 天的同行（多为已停止申报）不在同一时期，两类都只列名单、不参与比较。没有名单时研究照常进行，`N-` 写明同行对比缺失，马克斯的周期位置写行业位置待补。

## 投资委员会

在对话中研究一家公司或询问投资建议而没有点名大师时，`pantheon` 研究入口会召开投资委员会：全体支持该研究模式的大师用同一份证据各自独立写底稿，再由主席比较。点名一位大师时仍由该大师单独研究；点名几位时只请这几位组成委员会。命令行中 `codex-prepare` 的默认仍是巴菲特单人研究，委员会使用下面这组命令。

```sh
pantheon committee-prepare 320193 --as-of 2025-01-31 --mode full
pantheon codex-page <prepared>/buffett.json --page 1
pantheon committee-validate --prepared <prepared> --member buffett
pantheon review-prepare --prepared <prepared> --member buffett --isolation subagent
pantheon review-validate --materials <prepared>/review-buffett.json
pantheon committee-validate --prepared <prepared> --member buffett
pantheon committee-chair --prepared <prepared>
pantheon committee-validate --prepared <prepared> --chair
pantheon committee-save --prepared <prepared>
pantheon committee-show 320193 --as-of 2025-01-31 --mode full --format markdown
```

- `committee-prepare` 默认把材料写到 `<数据目录>/prepared/<CIK>-committee-<模式>/run-<research_key 前缀>/`，返回值中的 `prepared` 就是这个目录。目录里有委员会清单 `committee.json` 和每位委员一份材料 `<键名>.json`；委员把底稿写到 `drafts/<键名>.json`，主席写到 `drafts/chair.json`。`independent_drafts` 列出每位委员的材料、页数、底稿路径和可直接交给子 agent 的 `brief`。`--members buffett,munger` 指定委员，至少两位；不写 `--members` 时，有入会条件的大师只在条件满足时加入，例如马克斯需要已核实报价（情景文件顶层的 `quote`，记录数据授权，且早于研究截止不超过 7 天），结果的 `excluded` 写明谁未入会、缺什么和怎样补齐，用 `--members` 点名时照常加入；`--revise`、`--filing`、`--scenarios`、`--cached-only` 与 `codex-prepare` 相同。证据和上次委员会都没有变化时返回 `unchanged`。
- 所有委员读同一份证据：任一委员需要的额外证据（例如芒格在 `financial`、`full` 模式采集的代理声明）对全体委员可见，各委员仍按自己的方法和专属字段撰写，校验规则与单人底稿相同。委员材料只能用 `committee-validate` 预检，不能用 `codex-save` 单独保存。
- Claude Code 可为每位委员开一个子 agent 并行撰写，委员之间看不到彼此的底稿。Codex 在同一对话中依次撰写，独立性靠流程约束：按顺序逐位撰写，每位预检通过后再写下一位，不回看也不改动已通过的底稿。
- 每位委员通过预检后逐位做证据复核：`review-prepare --member <键名>` 写出 `review-<键名>.json`，复核结果写到 `reviews/<键名>.json`，规则与单人底稿相同。`committee-validate --member`、`committee-chair` 和 `committee-save` 自动读取复核结果；复核结果与委员底稿不符时该委员预检不通过。Claude Code 为每份底稿另开一个子 agent 复核，Codex 在同一对话里复核。
- `committee-chair` 在全部委员底稿通过后写出主席材料 `chair.json`，其中有程序提取的可比字段：经完成度校正的研究状态、证据把握、结论、最强反证、改变判断的条件和首要缺口，以及研究状态和证据把握的分布。主席汇总包含 `summary`、`consensus`（至少两位委员共同支持的判断）、`disagreements`（至少两位委员的立场、分歧来源和如何裁决）和 `next_evidence`，只能引用相应委员已经引用过的证据；共识还不能引用只由复核判为不支持或证据不相关的结论引用的证据。委员研究状态不同时必须写出分歧。生成主席材料后改动委员底稿或复核结果，预检和保存会返回过期，需要重新运行 `committee-chair`。
- `committee-save` 重新核对证据、全部委员底稿和主席汇总，在一个事务里保存。委员会的完成度由委员底稿决定，任一委员证据有限时为证据有限。委员底稿另成一链，不作为单人研究、监测和快筛对照的基线；用 `memos --backend committee` 列出，用 `show <CIK> --as-of <时间> --mode <模式> --master <键名> --backend committee --format markdown` 查看全文。监测待办、批量筛查和观察名单仍按单人流程进行。

## v1.0 范围与验收

覆盖以 10-K 和 10-Q 披露的美国上市非金融公司。当前用 SEC 现行元数据判断交易所与 SIC 范围，历史上市身份和分类须另核。模式化取证覆盖有限数量的 SEC 申报正文和 8-K 附件，行业与竞品资料、市场报价和缺失的附注仍需按问题补证。金融、保险、REIT、外国发行人专用表单及复杂控股结构需要进一步适配。

`tests/test_research_quality.py` 用合成的财报与业绩公告回放完整研究。验收检查证伪条件、新披露与旧论点的关系、错误指标拒收、截止时间隔离，以及证据不足的降级报告。

离线端到端演示用冻结的合成申报和标准库运行 Codex 保存入口。它验证修订前后同一 USD 单季度收入为 205,000,000 与 195,000,000、两个条件情景分别为每股 35.383492 和 50.842975 USD，以及底稿的复用与版本关联。

数据接入依据见 [SEC EDGAR 接口](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) 和 [SEC 开发者访问规范](https://www.sec.gov/about/developer-resources)。工程和打包说明见 [开发指南](development.md)。
