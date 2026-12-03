# 开发路线：下一阶段 Skill

依据《AI Investment Pantheon：下一阶段 Skill 设计》（2026-12-02，基于 `main` 的 `93b0217`，版本 2.1.0）。本文记录实施顺序、已定的决策和每一步的完成标准，随开发进度更新。

## 每一步的流程

每一步单独开分支、单独发版，版本号升一个次版本。

1. 开工前定下这一步的待决问题。
2. 从 `main` 开分支 `feat/<主题>`。
3. 先写离线样本和测试。
4. 写 Python 模块，并在证据模型中登记：新编号前缀、证据等级、`available_at`、`EVIDENCE_COLLECTIONS`。
5. 写 Skill 正文，在 `pantheon/skills.py` 的 `VERSIONS`、`scripts/build_codex_marketplace.py` 的 `METHODS` 和 `pantheon/masters.py` 中登记；改研究入口和盲评评分项。
6. 更新 CHANGELOG、`docs/development.md` 和本文；README 的版本徽章随版本号一起改。
7. 验证：`python -m pytest -q`、`python tests/run_offline.py`、`python scripts/build_codex_marketplace.py` 及 `--check`、`claude plugin validate`；改到选段逻辑时加跑 `acceptance/real_fixtures.py check`。
8. 审阅后提交、开 PR，合并后发版。

## 已定的决策

| 决策 | 结论 | 定于 |
| --- | --- | --- |
| 复核判为“不支持”时 | 允许保存，完成度降为“证据有限”，该结论列入首要缺口，不进入委员会共识；修改后可重新复核 | 2026-12-02 |
| Codex 委员会改用独立的 `codex exec` | 不在第 1 步做，列为第 8 步；第 1 步只在复核记录中写明运行方式 | 2026-12-02 |
| README 冲突 | 以带版本徽章的版本为准 | 2026-12-02 |
| 报价的证据等级 | 第三方行情一律三级，须在 `license` 写明数据授权；超过 7 天标为过期、不能引用 | 2026-12-03 |
| 国债收益率的公布时点 | 以美东当日日终计，按日期截止的研究可用当天曲线，盘中截止只用前一交易日 | 2026-12-03 |

## 实施顺序

设计文档第 3 步的部分内容依赖第 4、5 步才有的交付，下表已把这些内容移到交付就绪的那一步。

| 步 | 版本 | 内容 | 相对设计的调整 | 状态 |
| --- | --- | --- | --- | --- |
| 1 | 2.2.0 | `evidence-review` 0.1、单人和委员会的复核命令、底稿 `evidence_review` 字段、研究入口接入；统一 README、AGENTS.md 和入口对登录会话的说法 | 复核记录写明运行方式（独立子 agent 或同一对话）；未复核的底稿记为“未经证据复核”但不降级 | 已完成，待提交；用模型跑一次错配验收集待做 |
| 2 | 2.3.0 | `Q-` 报价和 `Y-` 国债收益率进证据包，`doctor` 检查财政部域名 | 只在带情景文件的研究中加入市场数据；报价须记录数据授权才进证据包，没有授权的报价只按原规则参与价格排序；财政部文档中的 XML 地址返回 404，改用利率页面提供下载的年度文件 | 已完成，待提交 |
| 3 | 2.4.0 | `classification.py`、`expectations.py`、`market-expectations` 0.1、`intrinsic-valuation` 0.3 | 估值只改折现率出处和按类别选方法，周期型和资产型先标“待补”；市场预期只与历史增长比较 | 待开始 |
| 4 | 2.5.0 | `cycle.py`、`Master.requires` 与按证据加载的通用条件、`marks-investing` 0.1 及盲评评分项 | 马克斯暂不加载 `industry-research` | 待开始 |
| 5 | 2.6.0 | `safety.py`、`growth.py`、`financial-forensics` 0.3、`growth-runway` 0.1、`business-moat` 0.3 | 另加 `intrinsic-valuation` 0.4（增长区间取自 `growth-runway`，资产型用净流动资产价值，周期型用全周期正常化）和 `market-expectations` 0.1.1（与增长区间比较） | 待开始 |
| 6 | 2.7.0 | 按公司类别调度：`masters.py` 增加按类别追加的资源，入口读取 `research.classification` | 复用第 4 步的加载条件 | 待开始 |
| 7 | 2.8.0 | `edgar/frames.py`、`finance/peers.py`、`industry-research` 0.1、`market-expectations` 0.2 | 芒格和马克斯从这一步开始加载 `industry-research` | 待开始 |
| 8 | 待定 | Codex 委员会隔离：每位委员和每次复核各用一次独立的 `codex exec` 运行 | 由第 1 步的决策移入 | 待开始 |

### 各步完成标准

1. 合成的错配引证样本（数字方向不符、段落讲的是另一个分部、把计划写成已实现等）都被识别；现有测试全部通过。
2. 离线样本测试通过，报价过期时价格相关字段正确降级。
3. 同一组输入下，反向 DCF 和正向 DCF 能互相还原；3 家真实公司的分类结果经人工核对。
4. 没有报价时马克斯不进默认委员会；有报价时三个专属字段通过预检和复核。
5. 估值用的增长区间全部来自 `growth-runway` 的交付。
6. `test_masters.py` 覆盖六类公司各自的加载组合。
7. 同行名单每家都有来源；基准概率的样本包含后来退市的公司。
8. 由 Codex 对话在终端发起独立运行，Python 仍不调用模型。开工前先验证三件事：受限环境中能否启动 `codex exec`、额度用量、失败重试。用复核记录中的运行方式比较同一对话与独立运行的复核结果。

## 待决问题

- [ ] 股权风险溢价由用户在情景文件里声明，还是项目提供一个有出处的默认值？（第 3 步前；暂定：情景文件声明并写明出处，不设默认值）
- [ ] 林奇分类阈值直接采用书中区间，还是先用 SEC 横截面数据校准？（第 3 步前；暂定：书中区间写成可配置常量，结果中写明所用阈值，第 7 步再校准）
- [ ] 没有报价时，马克斯是完全不入会，还是入会但只写 `asymmetry` 和 `cycle_position`？（第 4 步前）
- [ ] 三级证据先接哪一类，例如专利、招聘、用户评价，以及授权怎么记录？（external-evidence 前）

## 之后

- `portfolio-review`：持仓导入完成后做，由马克斯负责。
- `external-evidence`：数据授权确定后做。
