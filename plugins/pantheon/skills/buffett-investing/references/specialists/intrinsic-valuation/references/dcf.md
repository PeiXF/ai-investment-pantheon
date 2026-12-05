# 现金流折现方法

巴菲特对内在价值的公开定义见《An Owner's Manual》的 *Intrinsic Value*，安全边际与价格的讨论见 1992 年信的 *Common Stock Investments*。以下情景、计算口径和验收步骤是本项目研究方法。 [An Owner's Manual](https://www.berkshirehathaway.com/owners.html) · [伯克希尔 1992 年股东信](https://www.berkshirehathaway.com/letters/1992.html)

0. **写明折现率出处。** 无风险利率取研究截止时点已公布的最近一个交易日的 10 年期美国国债平价收益率（`Y-` 条目，数据来自美国财政部，百分比除以 100 后使用）。风险溢价在情景的 `discount_rate_basis` 写成 `{"equity_risk_premium": 0.05, "source": "出处"}`，出处写明数据集或文献及其日期。程序核对 `discount_rate` 恰为两者之和；FCFF 用加权平均资本成本时，把债务成本和权重带来的差额并入风险溢价并在出处中说明。 [财政部每日国债收益率](https://home.treasury.gov/treasury-daily-interest-rate-xml-feed)
1. **选择并保持现金口径。** 企业自由现金流（FCFF）以税后经营收益为起点，计入可加回的非现金项、全部必要再投资和营运资金变化，以加权平均资本成本（WACC）折现。普通股自由现金流（FCFE）反映与普通股归属一致的税、融资成本、偿债及净举债，用权益资本成本折现。按估值币种保持名义或实际口径一致。说明折现率的依据和适用范围。 [FCFF 方法](https://pages.stern.nyu.edu/~adamodar/New_Home_Page/lectures/fcff.html) · [FCFE 方法](https://pages.stern.nyu.edu/~adamodar/New_Home_Page/lectures/fcfe.html)
2. **建立可解释的现金路径。** 预测期增速取自 growth-runway 交付的增长区间，在情景的 `growth_basis` 写明所引底稿、档位和基期现金，程序核对现金路径的年增速落在区间内。从财务交付确认正常化起点，逐年解释收入、盈利能力、税与现金转化，以及维护和新增资本支出和营运资金。用可核实的竞争证据约束超额回报的持续期、利润率收敛与维持投入。证据只支持方向时，保留定性限制或明确条件，避免将现有优势直接换成默认年数或百分点。将增长和支持它的投入一起建模，并核对维护成本及风险是否已进入现金路径。经营情景应反映有依据的经营或风险差异。金融企业及特殊资产需要适配方法。
3. **核对终值。** 默认计算时点为年末。持续经营的稳态终值在第 N 年末为 `第 N+1 年稳态现金 ÷ (折现率 − 长期增长率)`，然后折现到估值日。长期增长率须低于折现率。稳态现金应反映可持续利润、资本强度和长期再投资。有限期限业务可在最后一年加入明确的净处置或清算现金。报告预测期现金现值和终值现值。若终值主导结果或两种利率接近，收窄结论，展示对相关假设的依赖。 [终值方法](https://pages.stern.nyu.edu/adamodar/New_Home_Page/littlebook/terminalvalue.htm)
4. **从现值得到可比每股价值。** 企业经营价值按适用情况加可单独计价的非经营资产，扣债务、优先股、非控股权益及尚未入模的重大净义务。用估值日可辩护的普通股稀释口径换算，避免把同一可转债或股权激励同时当作负债和稀释。直接折现普通股现金时，融资及其他普通股价值来源在该口径内明确处理。缺少权益桥接或股数时停在可支持的总值。 [价值口径](https://pages.stern.nyu.edu/~adamodar/New_Home_Page/lectures/approach.html)
5. **比较价格并检验假设。** 价格和每股价值要对应同一证券和币种。记录时间、类型和一手出处，用户报价只作指明来源的条件。先说明保守值如何选定。保守值大于零时，安全边际为 `(保守每股价值 − 价格) ÷ 保守每股价值`。指定情景中的差幅只对应该情景。敏感性在同一显性现金路径下变动折现率和稳态增长率，另列会实质改变现金或投入的经营情景。缺可信报价时保留价值结果，缺可信价值时保留待补证据。

## 本地复算

可用 Python 3 标准库脚本 [`calculate_dcf.py`](../scripts/calculate_dcf.py)读入单个已论证情景的 JSON，写出拆分的现值、可用的每股价值和可选敏感性。脚本的第一笔现金距估值日整一年，后续按整年递进。首期不足一年或采用其他时点时，用能处理实际时距的计算工具。环境无法执行随附脚本时，用现有计算工具分别复核显性期现值、终值现值和权益桥接。利率和金额先保留计算精度，汇报时再舍入。

```sh
python3 /path/to/intrinsic-valuation/scripts/calculate_dcf.py < scenario.json
```

下例为合成数据。总量和股数都用百万作为单位，价格是每股。利率输入小数，`0.10` 表示 10%。

```json
{
  "status": "可用于估值",
  "cash_flow_type": "FCFF",
  "annual_cash_flows": [100, 110],
  "discount_rate": 0.10,
  "terminal": {"type": "perpetuity", "base_cash_flow": 110, "growth_rate": 0.02},
  "equity_adjustments": [40, -150, -10],
  "share_count": 50,
  "comparison_price": 20,
  "sensitivity": {"discount_rates": [0.09, 0.10, 0.11], "growth_rates": [0.01, 0.02, 0.03]}
}
```

- `terminal.base_cash_flow` 是第 N 年的稳态现金基础。脚本先用增长率推到第 N+1 年。有限期限可填 `{"type":"finite","net_proceeds":0}`，金额表示最后一年未计入年度现金的净处置收支。
- `equity_adjustments` 仅用于 FCFF，每项的证据、符号和用途保留在备忘录。省略该字段时只算企业经营价值，显式传空数组表示已经核实无需调整。FCFE 输出普通股权总值。
- `share_count` 与 `comparison_price` 按可用程度填写。普通股剩余现值为零或负时，保留剩余值并留空每股价值及价差，进一步说明偿债和股权处置情景。其他情况下价格差幅对应这一情景，采用保守情景及有效报价后才作为安全边际。持续经营的敏感性表用 `null` 标记折现率不高于增长率或普通股剩余现值不为正的每股组合。脚本的数值字符串保留六位小数供复算，报告按证据质量取精度。
