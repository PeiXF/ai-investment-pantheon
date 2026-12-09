# 开发与打包

## 本地开发

在项目目录创建虚拟环境，安装开发所需的附加依赖并运行测试。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
python -m pip check
python -m pytest -q
python tests/run_offline.py
```

Python 发布包名为 `ai-investment-pantheon`，CLI 名为 `pantheon`，通过 `python -m pantheon` 或安装后的 `pantheon` 命令启动。运行时代码位于 `pantheon/`。只需从本地源码安装 CLI 时，可在虚拟环境中执行 `python -m pip install .`。

受控数据保存在 `tests/fixtures/`，供自动测试。用户示例和 Skill 发行包使用可公开的公司名单。运行生成的数据库、缓存和配置存放在本地。同证据盲评工具和合成样本存放在 [acceptance/](../acceptance/)。

## 真实公司回归集

[`acceptance/real_fixtures.py`](../acceptance/real_fixtures.py) 用固定截止日的真实申报测量选段、目标句子和筛查覆盖率。公司清单在 [`acceptance/real-fixtures.json`](../acceptance/real-fixtures.json)。原始文件存在仓库外，默认路径是 `~/.pantheon/real-fixtures/`，可用 `--store` 另指目录。原始文件按 SHA-256 命名，清单记录请求路径、网址、大小和哈希。

```sh
python acceptance/real_fixtures.py fetch          # 联网，使用与 pantheon sync 相同的 SEC 联系方式
python acceptance/real_fixtures.py check --output work/real-check.json
```

- `fetch` 走正式的 `sync` 和 `filing-text` 路径，经同一限速传输记录每个响应。已在清单里且本地存储完好的文件不再下载，`--refresh` 强制重下，`--only TICKER` 只处理指定公司。每处理完一家就写回清单。
- `check` 不联网，把记录的文件回放进临时数据库，对每家公司的每个模式运行 sync、filing-text 和 codex-prepare。输出段落数和字节数、各模式是否选中集中度、分部和在手订单句子、prepare 的输入字节数和页数，以及筛查指标的 ok、missing、noncomparable 和原因码。完整研究带出的财务安全（S-）和增长历史（G-）也逐项列出状态和原因码：格雷厄姆参照分为达到（met）、未达到（not_met）和年报不足以对照（not_comparable），增长记录列出读者看到的名称。文件缺失或哈希不符时逐项报出。
- 目标句子按正文段落里的关键词识别，不含表格行，只用于测量。回放总用当前代码，所以改选段逻辑前后可在不同提交上对同一批文件运行 `check` 比较。

## 源码结构

| 路径 | 职责 |
| --- | --- |
| [`pantheon/cli.py`](../pantheon/cli.py) | 命令行参数及任务分发 |
| [`pantheon/edgar/`](../pantheon/edgar/) | SEC 申报同步、原文摘录和时点证据 |
| [`pantheon/research/`](../pantheon/research/) | Codex 材料准备、底稿校验及报告生成 |
| [`pantheon/finance/`](../pantheon/finance/) | 股东盈余、资本回报、资本配置、DCF 和价格核查 |
| [`pantheon/screening/`](../pantheon/screening/) | 批量财务筛查和深研队列 |
| [`pantheon/monitoring/`](../pantheon/monitoring/) | 观察名单、定时检测和待研究事件登记 |
| [`pantheon/storage/`](../pantheon/storage/) | SQLite 结构、底稿和运行记录 |
| [`pantheon/skill_resources/masters/`](../pantheon/skill_resources/masters/) | 每位投资大师一个目录，存放主导研究的大师 Skill |
| [`pantheon/skill_resources/specialists/`](../pantheon/skill_resources/specialists/) | 各位大师共用的专业 Skill |

修改应用时从 `pantheon/` 下相应模块入手。插件中研究入口的 `plugins/pantheon/skills/pantheon/runtime/pantheon/` 由 `python3 scripts/build_codex_marketplace.py` 生成，保留相同的包结构，供 Codex 独立运行。用同一脚本加 `--check` 核对发行目录。

## 内置研究 Skill

运行时资源的项目内源目录是 [pantheon/skill_resources/](../pantheon/skill_resources/)，分为三类。`masters/` 下每位投资大师一个目录，存放主导研究的大师 Skill。`specialists/` 下是各位大师都可调用的专业 Skill。`reviewers/` 下是只由研究入口调用的复核 Skill，大师和专业 Skill 都不加载它。Skill、文档、模板和脚本作为包数据进入 wheel 和源码包。每次打开研究或估值时，程序从当前 Python 安装定位资源，与工作目录无关。

```text
pantheon/skill_resources/
├── masters/
│   ├── buffett/              buffett-investing
│   ├── munger/               munger-investing
│   └── marks/                marks-investing
├── specialists/
│   ├── business-moat/
│   ├── financial-forensics/
│   ├── intrinsic-valuation/
│   ├── market-expectations/
│   ├── growth-runway/
│   └── industry-research/
└── reviewers/
    └── evidence-review/
```

| Skill | 源目录 | 版本 | 职责 |
| --- | --- | --- | --- |
| `buffett-investing` | `masters/buffett/` | 0.4.6 | 研究流程、证据核验及底稿模板 |
| `munger-investing` | `masters/munger/` | 0.2 | 能力圈与“太难”、反向检验、激励检验和误判自查 |
| `marks-investing` | `masters/marks/` | 0.2 | 第二层思维与价格已反映的预期、风险即永久损失、上下行不对称，以及公司和行业的周期位置 |
| `business-moat` | `specialists/business-moat/` | 0.4 | 护城河和反证，用同行对比（`N-`）检验优势是否带来超额回报，不给增长率 |
| `financial-forensics` | `specialists/financial-forensics/` | 0.3.1 | 财务质量、正常化现金和义务，以及财务安全指标（`S-`）和净流动资产价值 |
| `intrinsic-valuation` | `specialists/intrinsic-valuation/` | 0.4.1 | DCF 方法、折现率和增长的出处、按公司类别选方法（周期型的审慎和基准情景不高于全周期正常化现金，资产型另看净流动资产价值）和独立计算脚本 |
| `market-expectations` | `specialists/market-expectations/` | 0.2 | 读反向 DCF，比较价格隐含的预期与历史增长、增长区间和同规模公司的基准概率（`B-`）；只在有已核实报价时加载 |
| `growth-runway` | `specialists/growth-runway/` | 0.1 | 读增长历史（`G-`），给增长来源、再投资回报、最先失效的条件和低、中、高三档增速 |
| `industry-research` | `specialists/industry-research/` | 0.1 | 读同行对比（`N-`），给公司在同行中的位置、差距的来源和行业所处的周期位置 |
| `evidence-review` | `reviewers/evidence-review/` | 0.1 | 逐条核对结论是否被所引证据支持，只在研究入口的复核步骤使用 |

Skill 名称与源目录的对应关系由 `pantheon/skills.py` 的 `SOURCES` 按大师注册表生成，`scripts/build_codex_marketplace.py` 的 `METHODS` 另列一份，测试核对两者一致。安装后的插件仍把每个 Skill 平铺为 `skills/<Skill 名称>/`，`Skills` 同时支持这两种布局。构建只把 `specialists/` 下的专业 Skill 复制进各大师 Skill 的 `references/specialists/`，复核 Skill 不随大师分发。

### 大师与共享平台

[`pantheon/masters.py`](../pantheon/masters.py) 是大师注册表。各位大师共用以下部分，新增大师时无需改动：

- SEC 取证、证据快照、筛查和估值复算。
- 底稿的通用字段 `status`、`findings`、`next_evidence`、`judgment`、`claims`、`business_check` 和 `text_figures`，以及它们的校验和报告。
- `business-moat`、`financial-forensics`、`intrinsic-valuation`、`market-expectations`、`growth-runway` 和 `industry-research` 六个专业 Skill，由各大师按模式加载。
- 每次研究都有的财务安全指标（`S-`，[`finance/safety.py`](../pantheon/finance/safety.py)）：流动比率、营运资金与长期债务之比、利息保障倍数、盈利稳定性、股息记录和净流动资产价值，有已核实报价时另有市值与净流动资产价值之比（三级，带报价的数据授权）。每条记录旁列格雷厄姆的标准和它针对的投资者，只作参照，不作结论：前四项是《聪明的投资者》第四版修订本（1973）第 14 章给防御型投资者的选股标准，价格不高于净流动资产价值三分之二是给积极型投资者的廉价股标准（1973 年版中的章节待核对）。出处只写书名、版次和章节，不引原话，页码待补。

每位大师在注册表中声明自己的部分：

- `key` 和 `name`：命令中用的键名和显示名称。`key` 同时是 `masters/<key>/` 的目录名。
- `skill`：主导研究的大师 Skill。
- `modes`：支持的研究模式及每种模式加载的方法资源，可以包括专业 Skill。每位大师都须支持 `full`。
- `evidence`：该大师在部分模式下额外采集的证据。目前支持 `proxy`，即最近一份最终代理声明（DEF 14A）中讲考核指标、长期与年度激励、持股与追回要求和关联交易的段落；芒格在 `financial` 和 `full` 模式使用。SEC 同步会登记 DEF 14A，但只有声明了 `proxy` 的大师才会下载、解析和引用它。另一项是 `cycle`，即 [`finance/cycle.py`](../pantheon/finance/cycle.py) 复算的周期位置（`P-`，一级）：最近一个财年的营业利润率（未申报营业利润时用税前利润率）和同一利润除以平均总资产的回报率，在公司自身最多十个连续财年区间中的位置，按区间三等分给出高位、中位、低位或无波动，连续财年不足五年时为 missing；马克斯在 `screen` 和 `full` 模式使用。周期位置只比较公司自身历史，可以引用但不算实质支持。同一组 `P-` 另有全周期正常化现金：最多十个连续财年（经营现金流 − 资本开支）÷ 收入的平均值乘以最近财年收入。公司归为周期型时，不论大师是否声明 `cycle`，材料都带这组记录供估值使用（见下文 `additions`）。第三项是 `growth`，即 [`finance/growth.py`](../pantheon/finance/growth.py) 复算的增长历史（`G-`，一级）：收入的复合增长和最近 3 年、5 年的增速，毛利率、营业利润率、研发费用率和销售管理费用率的走势，增量资本回报乘以再投资率的可持续增长代理，以及快速增长和稳定增长型在有已核实报价时的 PEG（三级）；巴菲特在 `full` 模式使用，快速增长和稳定增长型公司的研究不论大师和模式都带这组记录。`S-` 和 `G-` 同样可以引用但不算实质支持。第四项是 `peers`，即 [`finance/peers.py`](../pantheon/finance/peers.py) 复算的同行对比（`N-`，一级），见下文「同行对比」；巴菲特和芒格在 `moat`、`full` 模式使用，马克斯在 `full` 模式使用，`screen` 不采集。
- `requires`：该大师加入默认投资委员会前，本次证据须满足的条件，取自 [`research/conditions.py`](../pantheon/research/conditions.py) 的通用条件表，例如 `verified_quote`（有已核实报价）。条件不满足时该大师不进入默认委员会，`committee-prepare` 的结果在 `excluded` 中写明缺什么、怎样补齐；用户点名时仍可单独研究或用 `--members` 加入。同一张条件表也决定按证据加载的资源，见 `additions`。
- `additions`：按条件追加的资源，在所有大师共用的 `ADDITIONS` 之后应用。每项 `Addition` 写明条件（`when`，满足任一即可）、适用的研究模式，以及追加的专业 Skill 资源（并入该模式的计划）和额外证据。条件表除 `verified_quote`、`reverse_dcf` 外，还有每个公司类别的 `class:<键名>`，取自 `K-` 记录。共用的 `ADDITIONS` 目前有四项：有反向 DCF 时加载 `market-expectations`；资产型、困境反转型和周期型在 `screen`、`moat` 模式追加 `financial-forensics` 的方法和 `references/financial-review.md`，不加载估值交接模板；周期型和周期性未确认（`cycle_unconfirmed`，利润率波幅达到提示线而收入降幅未达周期型门槛）带 `cycle`；快速增长和稳定增长型带 `growth`。`growth-runway` 只由声明了它的大师加载（巴菲特的 `full`），因为只有巴菲特的底稿有增长区间字段。真正追加了内容的项记在底稿设置的 `dispatch`，并出现在 `codex-prepare` 和 `committee-prepare` 的摘要中；按类别追加的方法另在材料说明中写明只解读证据、不交付未加载的交接模板。类别无法判断（`K-` 为 missing）时不追加。
- `sections`：该大师在通用字段之外要求的底稿专属字段。每项说明如何向模型提出要求、如何校验、缺失时记入哪些完成度缺口，以及在报告中如何显示。巴菲特的 `owner_earnings`（股东盈余）是带计算的专属字段。只需文字论证加证据引用的字段，可用 `qualitative_section` 直接声明，例如芒格的 `inversion`（反向检验）和 `incentives`（激励检验）。马克斯的 `priced_in`（价格已反映的预期）、`asymmetry`（上下行不对称）和 `cycle_position`（周期位置）由 [`research/marks.py`](../pantheon/research/marks.py) 校验：价格判断须引用已求解的 `X-` 反向 DCF，没有时填 null 并写价格未核实；不对称在没有已核实报价时只能是无法判断；周期位置须引用 `P-` 并与其位置一致，有带行业位置的 `N-` 同行对比时还须引用它；有 status 为 ok 的 `S-` 时，不对称须至少引用一条。巴菲特的 `growth_runway`（增长区间）由 [`research/runway.py`](../pantheon/research/runway.py) 校验：低、中、高三档年增速在 -0.5 至 1 之间且依次不降，须引用 status 为 ok 的 `G-` 和至少一条实质证据。以后的估值情景在情景文件的 `growth_basis` 引用保存后的区间，程序核对现金路径隐含的年增速落在所选底稿的区间内。

底稿、研究链、基线和监测待办都按大师分开保存。数据库第 7 版在 `research_attempt`、`memo` 和 `research_job` 中加入 `master` 列，升级前的研究记为巴菲特。命令行的 `codex-prepare`、`codex-validate`、`codex-save`、`show`、`memos`、`watch`、`screen-review` 和 `monitor` 支持 `--master`，省略时为巴菲特，原有用法和底稿格式不变。`pantheon masters` 列出已登记的大师。

Skill 的路由不重叠：没有点名大师的公司研究和投资建议由研究入口 `pantheon` 召开投资委员会，大师 Skill 的描述限定为用户点名该大师时使用，触发语互不相同。[`tests/test_masters.py`](../tests/test_masters.py) 核对这几条。

### 投资委员会

[`pantheon/research/committee.py`](../pantheon/research/committee.py) 让几位大师用同一份证据各自研究同一家公司，再由主席比较。没有点名大师的研究默认召开委员会，委员为全体支持该模式、且本次证据满足其 `requires` 的大师，也可以用 `--members` 指定至少两位。入会条件在取得报价和国债收益率之后、采集其他额外证据之前判定，委员会清单记录最终委员，之后按清单重建证据不会因此过期。

- **共用证据。** [`workflow.build_panel`](../pantheon/research/workflow.py) 只构建一次证据：采集任一委员要求的额外证据（例如芒格的代理声明），按最长的委员说明分配正文段落预算，使每位委员的材料都不超过上限。没有要求代理声明的委员只收到一条说明，告诉它这些段落是共用证据，不加载其他大师的方法。每位委员的说明、专属字段和指纹各自独立，设置中记录 `committee` 委员名单，单人研究的说明和证据不变。
- **独立撰写。** `committee-prepare` 写出委员会清单 `committee.json` 和每位委员一份材料，并给出可直接交给子 agent 的 `brief`。材料放在按 `research_key` 命名的 `run-<前缀>/` 目录，证据或基线变化后换新目录，旧底稿不会混进新一轮。委员底稿按单人底稿的同一套规则校验（`memo_document`），委员材料不能用 `codex-validate` 或 `codex-save` 处理。
- **主席汇总。** `committee-chair` 在全部委员通过后，从各份底稿提取可比字段：经完成度校正的研究状态、证据把握、结论、最强反证、改变判断的条件和首要缺口，并统计意见分布。主席材料的键由委员会 `research_key` 和每份委员底稿的摘要算出，之后改动任何委员底稿，预检和保存都会返回过期。主席汇总的 `consensus` 和 `disagreements` 只能引用相应委员底稿引用过的证据；委员研究状态不同时，至少要有一条分歧，并涵盖每种研究状态的委员。主席不另给委员会研究状态，一致与否由程序判定。
- **存储。** 数据库第 8 版新增 `committee` 和 `committee_member` 两张表。委员底稿存入 `memo`，`backend` 为 `committee`，不进入任何大师的单人研究链、监测基线、快筛对照和 `audit` 汇总；下一次同样委员组成的委员会以上次委员会为基线，每位委员以自己在上次委员会中的底稿为基线。`committee-save` 在同一事务里重新核对证据、全部委员底稿和主席汇总后一并保存。
- **报告。** `committee-show --format markdown` 并列显示委员意见、主席汇总、共识、分歧及下一步证据，并给出查看每位委员全文的命令。委员底稿的报告标出所属委员会，后续命令指向委员会。

Claude Code 能为每位委员开一个子 agent 并行撰写，委员之间看不到彼此的底稿。Codex 在同一对话里依次撰写，独立性靠流程约束：按顺序写、每位预检通过后再写下一位、不回看也不改动已通过的底稿，没有技术隔离。主席材料与委员底稿绑定，能发现生成主席材料之后对委员底稿的改动。监测待办、批量筛查和观察名单暂不支持委员会。

### 证据复核

[`pantheon/research/review.py`](../pantheon/research/review.py) 在底稿通过预检后、保存或交给主席之前，核对每条结论是否被它自己引用的证据支持。复核 Skill 只核对，不判断：不补证据、不评价观点、不改写结论。

- **范围。** `statements()` 抽出核心论点、最强反证、新披露的影响、有引用的研究发现、商业快筛三项，以及大师专属字段。专属字段由 `Section.statements` 声明：文字论证字段默认整段作为一条结论，巴菲特的 `owner_earnings` 复核维护投入和增量营运资金两条假设理由。`claims` 和 `text_figures` 已由程序复算或定位，不在范围内。
- **材料。** `review-prepare` 只给复核者结论和所引证据（去掉下载来源，附证据等级），不给底稿其余部分、大师名称或其他委员的内容。`review_key` 由研究范围、底稿摘要和复核方式算出；`isolation` 记为 `subagent`（只读复核材料的独立子 agent）或 `same-chat`（撰写底稿的同一对话）。
- **校验。** 每条结论恰好一项判定；支持和部分支持必须给出该结论自己引用的证据，有原文时摘录须能在原文中逐字定位，没有原文的财务条目 `quote` 为 null。`review-validate` 只按材料校验，供复核者自检；`codex-validate`、`codex-save` 和委员会命令按数据库重建的底稿再校验一次，底稿或证据改动后旧复核失效。
- **后果。** 判为不支持或证据不相关的结论使完成度降为证据有限，排在完成度依据最前面，研究状态随之校正。委员会主席材料附各委员的复核结果和 `supported` 证据；共识不能引用任何所列委员只为未获支持的结论引用的证据。主席材料的键包含复核结果的摘要。没有复核的底稿记为 `{"status": "missing"}`，报告标明未经复核，完成度不变；研究入口始终先复核再保存。
- **验收。** [`acceptance/evidence_review.py`](../acceptance/evidence_review.py) 用 [合成错配样本](../acceptance/evidence/evidence-review/mismatch-cases.json) 生成复核材料，交给一个新的复核者，再按预期判定打分：八类错配都要被识别，两个对照样本要判为支持。

```sh
python3 acceptance/evidence_review.py prepare --output work/review-cases.json --review work/review.json
python3 acceptance/evidence_review.py score work/review-cases.json work/review.json
```

### 证据分级与审计

[`pantheon/research/evidence.py`](../pantheon/research/evidence.py) 的 `tier()` 为每条证据定级：一级为 SEC 申报和政府官方数据，包括程序据此算出的 `C-`、`R-` 条目和代理声明；二级为公司自行发布的材料，即 8-K 附件中的新闻稿和演示材料，这类 `T-` 段落带 `tier: 2`；三级为第三方来源，记录须带 `license`，否则拒绝使用。给模型的说明同时列出这些规则。

市场数据放在证据包的 `market` 集合，只在带情景文件的研究中出现（[`pantheon/research/market.py`](../pantheon/research/market.py)）：`Y-` 是财政部 10 年期国债平价收益率，一级，由 [`pantheon/edgar/treasury.py`](../pantheon/edgar/treasury.py) 导入数据库第 9 版新增的 `treasury_yield` 表；`Q-` 是记录了数据授权的报价，三级。两类记录都带 `value`、`unit`、`method`、`status`、`code`、`reason`、`available_at` 和来源；超过七天的记录标 `stale` 并设 `ambiguous: true`，校验时不能被引用。它们可被引用，但不算实质证据：核心论点和反证仍须引用财务观察、复算数据或申报原文。离线测试用 [`tests/fixtures/treasury/`](../tests/fixtures/treasury/) 中截取的 2024 年真实年度文件。

### 同行对比

同行名单在研究前单独保存，研究时只读名单、按截止时点取数（[`research/peers.py`](../pantheon/research/peers.py)、[`edgar/industry.py`](../pantheon/edgar/industry.py)、[`finance/peers.py`](../pantheon/finance/peers.py)）。

- **点名对手。** `peers-prepare` 从截止时点最新一份年报的原件里挑出最可能点名竞争对手的段落（竞争小标题下的段落和含 “compete with”“competitors include” 等用语的段落，最多 8 段），写成材料文件。Agent 读这些段落，列出每家对手和它所在段落的 `T-` 编号。`peers-save` 先核对名称确实出现在所注段落，不符时返回 `invalid`，不下载任何东西；年报或段落变了返回 `stale`。名称按 SEC 公司目录解析成 CIK：去掉 Inc.、Corp. 等法律形式后唯一匹配的公司，否则用目录本身的代码、全名和前缀匹配；有歧义时由 Agent 填核实过的 CIK。私营、境外或目录里没有的对手保留在名单上，标无 SEC 数据。
- **同 SIC 同行。** 从 SEC 按 4 位 SIC 列出的公司中，只取规模相当、仍在申报的候选：XBRL frames 年收入在公司最近财年收入的 1/10 到 10 倍之间（`SIZE_RATIO`），数值期末不早于公司期末 400 天以上（`STALE_DAYS`）。再按收入之比最接近 1（按对数差）取最多 10 家，点名对手不占名额；合格候选不足 5 家时放宽到同一 3 位 SIC 的 10 个代码。frames 取公司财年中点所在的日历年，没有数值的公司用上一年。frames 给的是各公司最后一次申报的数值，可能含截止后的重述，只用来排序。SIC 名单和 frames 按美东日期缓存在数据库第 10 版新增的 `sec_listing` 表。
- **保存。** 每家点名对手和同 SIC 同行逐家同步 SEC 申报，失败的记下原因。名单存入同版新增的 `peer_set` 表，按公司、截止时点和年报编号查找；研究截止时点的最新年报变了，就要重新保存名单。
- **比较。** 研究时 `N-` 只读名单，各家数值都用 `facts_at` 按研究截止时点读取：每家取期末日与公司最近财年期末最接近的财年（相同时取较新的），相差超过 92 天的标出，超过 400 天的（多为已停止申报）只列名单、不参与比较，记为 `stale_period`。截止前没有提交过 10-K 的同行（多为按 20-F 申报、用 IFRS 的境外发行人）记为 `no_10k`，有 10-K 但没有可用年度收入的记为 `no_annual_revenue`，都只列名单。指标为收入 3 年复合增长、利润率（营业利润，未申报时用税前利润）、毛利率和资产回报率。汇总记录给公司值、同行中位数、区间和排名，名单内收入份额（注明名单不等于行业），以及行业位置：各同行最近财年利润率在其自身历史区间位置的中位数，按周期位置的门槛分高位、中位、低位。有数据的同行少于 3 家时只列名单不比较。没有名单时 `N-` 只有一条 missing 记录，写明先运行 `peers-prepare` 和 `peers-save`。`N-` 可以引用但不算实质支持。

公司类别和价格隐含的预期是程序算出的派生证据。`classification` 集合的 `K-` 由 [`pantheon/finance/classification.py`](../pantheon/finance/classification.py) 从时点一致的年度 SEC 数据算出：增长分档看最近 6 个财年，周期型看最多 10 个财年的利润率波幅和收入降幅；利润率波幅不低于 20 个百分点而收入降幅未达门槛时，`notices` 写明周期性未确认，条件表的 `cycle_unconfirmed` 由此成立。门槛集中在 `THRESHOLDS`，每条记录都带上所用门槛和书中区间，以便日后用 SEC 横截面校准后替换。`expectations` 集合的 `X-` 由 [`pantheon/finance/expectations.py`](../pantheon/finance/expectations.py) 用二分法反解 DCF，模型与随附 DCF 脚本相同，测试用正向脚本复算核对反解结果。`base_rates` 集合的 `B-` 由 [`pantheon/finance/base_rates.py`](../pantheon/finance/base_rates.py) 读随版本附带的全市场基准表（见下节），把 `X-` 的隐含增速与同规模公司的窗口比较，证据等级和授权跟随 `X-`。这些记录可被引用但不算实质证据；`K-` 状态为 `missing`、`X-` 和 `B-` 状态不是 `ok` 时不能支持核心论点或反证。估值的折现率出处由 [`pantheon/finance/valuation.py`](../pantheon/finance/valuation.py) 的 `attach_risk_free` 核对，`valuation_gaps` 把缺出处和尚未接入的方法写进底稿的完成度依据。按类别选方法的对照表在 `intrinsic-valuation` 的 `references/method-by-class.md`。

保存底稿时，[`pantheon/research/audit.py`](../pantheon/research/audit.py) 统计每条结论（论点、反证、发现、商业快筛、定量结论、原文数字和大师专属字段）所引证据的等级，写入底稿的 `evidence_audit`。核心论点只有二级证据支持时，完成度为证据有限。报告在每条结论后标出证据等级，并单列「证据分级」。`pantheon audit` 按大师汇总已保存底稿的完成度、一级证据占比、缺少一级证据的结论、经证据复核的底稿数和复核不支持的结论，可用于长期跟踪研究质量。

### 全市场基准表

基准概率（`B-`）读随版本附带的 [`pantheon/finance/base_rate_table.py`](../pantheon/finance/base_rate_table.py)，研究时不下载。这个模块由 [`scripts/build_base_rates.py`](../scripts/build_base_rates.py) 生成，不要手改；采集在 [`pantheon/edgar/market.py`](../pantheon/edgar/market.py)，样本、窗口和门槛测量在 [`pantheon/finance/market_sample.py`](../pantheon/finance/market_sample.py)。

- **数据。** XBRL frames 中 2011 年起每个日历年的收入（与研究相同的收入科目）、营业利润、税前利润、净利润和各公司的营业地址；季度 XBRL 申报索引中的年报（10-K、10-KT 及其修订）；SEC 按 SIC 6000–6799 列出的公司名单。三者按纽约日期缓存在单独的数据库，默认 `~/.pantheon/base-rates-cache.sqlite3`；中途因网络失败时，同一天重跑只补下载缺的部分。XBRL 约从 2011 年才覆盖全部公司，所以 10 年期限最早是 2021 年结束的窗口。
- **样本。** frames 营业地址在美国、不在金融类 SIC 名单内，且该财年结束后 270 天内交了原始 10-K 或 10-KT 的公司年份。最后一条排除上市前的年份：frames 也收录注册声明和上市后年报里的比较数据，不排除就只会数到活到上市的公司。
- **窗口。** 从起始年到 5 或 10 年后，收入优先取首末年都申报的同一科目，没有时各取第一个并记为拼接。末年有收入的记名义复合增长；末年之后没有再交原始 10-K 的记为期间退出；仍在申报但读不到收入的单列，不计入比例。按起始年收入在 5000 万、2.5 亿、10 亿、50 亿和 250 亿美元处分 6 档，每版中窗口少于 100 个的档并入相邻档。
- **版本。** Y 版含 Y 年及以前结束的窗口，纽约时间 Y+1 年 10 月 1 日起可用，此时标为 Y 年的财年都已申报。研究按截止日取当时可用的最新一版，回溯研究不会读到之后的窗口。
- **林奇门槛。** 同一样本中 2020 年起结束的公司年份按研究的分类方法测量，结果写入模块的 `CALIBRATION`：增长 7% 和 16%、利润率波幅 10 个百分点和 20 个百分点提示线、收入降幅 10% 各落在第几分位，以及按规模分档的结果。门槛本身仍在 `classification.THRESHOLDS`，改不改由维护者看过测量结果再定。

每次发版前在能访问 SEC 的环境重建一次（约 120 MB、670 次请求，批量下载前先征得用户同意），检查摘要后随版本提交生成的模块：

```sh
python3 scripts/build_base_rates.py --plan
python3 scripts/build_base_rates.py --summary base-rates-summary.md
```

### 盲评对照

[`acceptance/blind_review.py`](../acceptance/blind_review.py) 把同一位大师的两份底稿匿名配对，由评审者按固定证据包打分，用于比较方法或提示词的改动。

```sh
python3 acceptance/blind_review.py prepare <清单.json> --blind work/pair.json --key work/key.json
python3 acceptance/blind_review.py archive <research.sqlite3> <底稿编号> <底稿编号> --blind work/pair.json --key work/key.json
python3 acceptance/blind_review.py score work/pair.json work/grades.json --key work/key.json
```

- 清单含 `case_id`、`as_of`、`task`、固定的 `sources` 和两份底稿，可选 `master`，省略时为巴菲特。`archive` 只接受同一发行人、同一大师、同一模式和相同截止时点的两份已存底稿，证据包带上资本配置核查和每条证据的等级。
- 评分标准由大师注册表推出：经营机制、最强反证、研究状态与下一步是通用维度，每个大师专属字段再加一个维度。巴菲特为股东盈余，共四个维度；芒格为反向检验和激励检验，共五个维度；马克斯为价格已反映的预期、上下行不对称和周期位置，共六个维度。证据包保留派生记录（公司类别、反向 DCF、周期位置、财务安全、增长历史和同行对比）的全部字段。盲评包列出该大师的维度和关键错误代码，`unsupported_<字段>` 表示该专属判断缺少支持。
- 每个维度 0–2 分，给 2 分须引用证据包中的编号。通过要求平均每个维度至少 1.5 分（四个维度为 6 分，五个维度为 8 分，六个维度为 9 分）、没有 0 分且没有关键错误。

### 新增投资大师

1. 在 `pantheon/skill_resources/masters/<key>/` 下编写该大师的 `SKILL.md`，`name` 用 `<key>-investing` 形式，并按需添加 `references/`、`assets/`、`scripts/` 和 `agents/`。删除目录中的 `.gitkeep`。
2. 在 `pantheon/skills.py` 的 `VERSIONS` 中登记该 Skill 的方法版本，在 `scripts/build_codex_marketplace.py` 的 `METHODS` 中登记源目录。大师排在专业 Skill 之前。
3. 在 `pantheon/masters.py` 中定义该大师的 `Master`，写明 `modes` 和 `sections`，再加入 `MASTERS`。
4. 大师 Skill 的 `description` 限定为用户点名该大师时使用，并写明两个只属于该大师的触发语，与正文「视为进入」一行一致。新大师自动加入默认的投资委员会；声明了 `requires` 的大师只在本次证据满足条件时加入。
5. 重新生成 Marketplace，运行自动测试。[`tests/test_masters.py`](../tests/test_masters.py) 会核对注册表与 Skill 目录、底稿字段和路由是否一致，并按六类公司逐一核对每位大师在每个模式加载的 Skill 和证据：基础计划直接读注册表，测试只写明各类公司追加什么，新大师不用改测试。

这些方法源于原 AI Buffett 0.4.1 插件发行包。仓库保留每个研究方法的一份源文件，Marketplace 安装包由该目录生成。

Marketplace 构建使用 `pantheon/skills.py` 的 `PLUGIN_VERSION` 生成三份插件清单。测试核对插件版本与 `pyproject.toml` 中的 Python 包版本一致。构建也会从专业 Skill 原件生成主 Skill 的 `references/specialists/`，供只能读取主 Skill 目录的会话调用。

DCF 计算器的 SHA‑256 为 `5e5acb916b2194dd3238ae3b12c372e5eecb3a0597618a8675768e38a3894379`。升级计算器或研究方法时，更新对应版本检查，运行 `pantheon doctor` 和自动测试，验证既有底稿及估值输入可读取。

`pantheon --skills /path/to/skills doctor` 可覆盖内置资源。命令行参数优先于 `PANTHEON_SKILL_ROOT`。指向插件目录时，其 `plugin.json` 须为同版本的 `pantheon`。覆盖路径须为可信目录，因为 DCF 会执行其中的计算脚本。

后续开发的顺序、已定决策和各步完成标准见 [开发路线](roadmap.md)。

### 待扩展

以下能力需要先扩展证据模型或接入新的官方数据，暂未实现：

- 费雪式的闲聊调研，作为“外部证据”能力接入，属三级证据，须先确认数据授权。
- 组合的相关性和回撤：作为辅助指标，主指标仍是永久亏损风险。
- 宏观数据：只作为估值输入，例如无风险利率和通胀，取自政府官方数据，不单独做宏观预测。

## Codex 和 Claude Code Marketplace 分发

Marketplace 名称和插件名均为 `pantheon`，插件标识为 `pantheon@pantheon`。Codex 的 [.agents/plugins/marketplace.json](../.agents/plugins/marketplace.json) 与 Claude Code 的 [.claude-plugin/marketplace.json](../.claude-plugin/marketplace.json) 都指向 [plugins/pantheon/](../plugins/pantheon/)。生成器同时写入该目录下的 `plugin.json`、`.codex-plugin/plugin.json` 和 `.claude-plugin/plugin.json`。Claude Code 从插件根目录的 `skills/` 发现各 Skill。各研究 Skill 的方法版本独立于 Marketplace 发行版本。

修改方法、运行时或 Agent 入口时，编辑 `pantheon/skill_resources/`、`pantheon/` 或 `.agents/skills/pantheon-local/SKILL.md` 中的源文件。研究入口 `pantheon` 由该文件生成，并附带自己的 Python 运行时。Marketplace 的六个方法 Skill 各自保留说明、参考资料、模板和脚本，从 `masters/`、`specialists/` 和 `reviewers/` 平铺生成到 `plugins/pantheon/skills/`。每个大师 Skill 都可读取相邻的专业 Skill，并附带一份同版本副本。打包的 Agent 从自己的 `runtime/` 读取同版方法，其中的方法入口使用 `WORKFLOW.md`，避免被客户端重复注册。

```sh
python3 scripts/build_codex_marketplace.py
python3 scripts/build_codex_marketplace.py --check
python3 -m pytest -q
python3 tests/run_offline.py
python3 scripts/smoke_codex_marketplace.py
claude plugin validate . --strict
claude plugin validate ./plugins/pantheon --strict
```

隔离的 Codex CLI 冒烟脚本使用临时用户目录和工作目录，验证本地目录与临时 Git 仓库的注册、安装、发现、更新和卸载，并在安装缓存中运行合成 DCF。Claude Code 的两条验证命令检查 Marketplace 和插件的清单与入口。离线检查覆盖路由文档、资源及 Python 的研究模式。

离线测试不联网，看不出 SEC 线上格式的变化。发布前按[全市场基准表](#全市场基准表)重建基准表，并在能联网的环境运行 `pantheon doctor --check-sec`，六个 SEC 接口都要为 `ok`；类别为 `format` 的项目先修解析器再发布。测试和离线演示始终使用临时数据目录，不读写 `~/.pantheon`。 [Codex 安装说明](codex-installation.md) · [Claude Code 安装说明](../README.zh-CN.md#claude-code-marketplace)

## 构建纯净版发布候选

在项目根目录运行以下命令。输出目录需为新路径。

```sh
python3 -B scripts/build_release.py --output dist/pantheon-release
```

构建按公开文件清单复制源码、文档、配置、离线测试和样本，重新生成两套 Marketplace，并检查候选内容。用户数据库、凭据、缓存、日志、内部发布审查和验收运行输出留在本地。检查将公开的 Git 历史仍需在最终拟发布的仓库进行。

在发布候选根目录可独立检查本地安装。

```sh
cd dist/pantheon-release
codex plugin marketplace add "$(pwd)"
codex plugin add pantheon@pantheon
claude plugin marketplace add "$(pwd)"
claude plugin install pantheon@pantheon
```

正式地址统一为 `PeiXF/ai-investment-pantheon`。候选发布后，换到独立的用户环境，从同一分支或标签复验 Codex、Claude Code 和 Python CLI 的远程安装。 [GitHub 发布仓库](https://github.com/PeiXF/ai-investment-pantheon)

## 构建 Python 分发文件

在项目根目录运行以下命令，为发布源码和 Python 分发文件分别指定新的输出目录。

```sh
python -m pip install build
python3 -B scripts/build_release.py --output dist/pantheon-package-source --packages dist/packages
```

脚本在临时副本中构建 wheel 和源码包，并清除源码包归档中的本机所有者信息。源码包包含两个 Marketplace、开发测试和公开示例名单。CI 检查解压后的安装包，再在隔离虚拟环境安装 wheel，从源码目录之外运行 `pantheon doctor` 和估值复算，验证内置方法与计算器。 [CI 工作流](../.github/workflows/ci.yml)

### 无网环境安装

在联网的同类目标平台上，用与目标机相同的 Python 版本预先构建项目和依赖 wheel。

```sh
python -m pip wheel --wheel-dir wheelhouse .
```

将 `wheelhouse/` 转移到目标环境，然后安装到该环境的 Python 虚拟环境。实际更新 SEC 数据时需要联网。

```sh
python -m pip install --no-index --find-links wheelhouse pantheon
pantheon doctor
```
