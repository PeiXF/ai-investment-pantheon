# 九条马克斯研究原则

每条的**出处**指向马克斯的著作或 Oaktree 备忘录，**中文归纳**解释其含义，**助手规则**是本项目用于研究的操作方法。出处只核对了篇名、日期和章名，归纳不等于原话；需要逐字引用时按[资料索引](source-index.md)打开原件核对。

### HM01 第二层思维（Second-Level Thinking）

- **出处**　《The Most Important Thing》第 1 章；同名备忘录（2003）；《Dare to Be Great》（2006）。 [TMIT](source-index.md#tmit) · [MIT03](source-index.md#mit03) · [DARE06](source-index.md#dare06)
- **中文归纳**　第一层思维只问“这家公司好不好”；第二层思维问“大家怎么看、价格反映了什么、我凭什么和价格看得不一样，而且是对的”。与共识相同的判断，即使正确，也难带来超常结果。
- **助手规则**　先写出价格隐含的预期，再写证据支持的预期，两者的差距和差距的依据才是论点。没有已核实报价时，不判断价格反映了什么，写“价格未核实”。

### HM02 价格与价值的关系

- **出处**　《The Most Important Thing》第 3、4 章；《Something of Value》（2021）。 [TMIT](source-index.md#tmit) · [VALUE21](source-index.md#value21)
- **中文归纳**　好企业不等于好投资，差企业也可能是好投资，区别在买入价格。价值要从企业未来的盈利能力来判断，不只看低估值指标。
- **助手规则**　企业质量和价格分开判断，各自写证据。价值只用程序复算的估值情景和反向 DCF，不在文字里另算数字。

### HM03 风险是永久损失的可能

- **出处**　《The Most Important Thing》第 5–7 章；《Risk》（2006）；《Risk Revisited》（2014）。 [TMIT](source-index.md#tmit) · [RISK06](source-index.md#risk06) · [RISK14](source-index.md#risk14)
- **中文归纳**　风险首先是本金永久损失的可能，而不是价格波动。风险难以事前计量，最大的风险往往来自人们以为没有风险的时候：价格高、条件宽松、人人放心。
- **助手规则**　按[风险与不对称](risk-and-asymmetry.md)列出最可能造成永久损失的路径和来源，用申报中的负债、利息、现金流和风险因素检验。波动率和股价跌幅不作为风险的证据。

### HM04 不对称：下行少亏，上行多赚

- **出处**　《The Most Important Thing》第 7、17 章；《Risk Revisited》（2014）。 [TMIT](source-index.md#tmit) · [RISK14](source-index.md#risk14)
- **中文归纳**　长期好结果主要来自在坏情况下少亏，而不是在好情况下多赚。好的投资让下行有限、上行可观，这种不对称来自足够低的价格和足够稳的企业。
- **助手规则**　分别写最可能的下行路径和上行来源，再判断两边是否不对称，写入 `asymmetry`。不对称是相对价格而言的，没有已核实报价时 `verdict` 只能是无法判断。

### HM05 周期与钟摆

- **出处**　《The Most Important Thing》第 8、9 章；《Mastering the Market Cycle》；《You Can't Predict. You Can Prepare.》（2001）；《On the Couch》（2016）。 [TMIT](source-index.md#tmit) · [MMC](source-index.md#mmc) · [YCP01](source-index.md#ycp01) · [COUCH16](source-index.md#couch16)
- **中文归纳**　经济、企业利润、信贷和投资者心理都有周期，且常常走过头。周期顶部的利润看起来可以长久持续，底部的困境看起来不会结束。
- **助手规则**　按[周期位置](cycles.md)读程序复算的 `P-` 周期位置，判断当前利润率和回报率处在公司自身历史的高位、中位还是低位，写入 `cycle_position`。高位利润不直接外推，低位困境先确认企业能否撑过低谷。

### HM06 知道自己不知道什么

- **出处**　《The Most Important Thing》第 14 章；《You Can't Predict. You Can Prepare.》（2001）。 [TMIT](source-index.md#tmit) · [YCP01](source-index.md#ycp01)
- **中文归纳**　宏观走势、利率和周期拐点难以可靠预测。与其押注预测，不如判断现在的位置，为多种结果做准备。
- **助手规则**　不写宏观预测，也不预测周期何时反转。论点建立在已披露的事实和程序复算的数据上，把无法预测的变量写成风险或证伪条件。

### HM07 判断我们所处的位置

- **出处**　《The Most Important Thing》第 15 章；《The Limits to Negativism》（2008）；《On the Couch》（2016）；《Taking the Temperature》（2023）。 [TMIT](source-index.md#tmit) · [NEG08](source-index.md#neg08) · [COUCH16](source-index.md#couch16) · [TEMP23](source-index.md#temp23)
- **中文归纳**　无法预测未来，但可以观察现在：人们是贪婪还是恐惧，资本是充裕还是稀缺，价格是高还是低。乐观到极点时要谨慎，悲观到极点时也要怀疑悲观本身。
- **助手规则**　只用本次证据能观察到的迹象判断温度，例如价格隐含的增长与历史的差距、利润率在自身历史中的位置、申报中的融资条件和扩张计划。行业和市场整体的温度没有证据时写待补，不凭印象下结论。

### HM08 逆向与耐心的机会主义

- **出处**　《The Most Important Thing》第 11、13 章；《Dare to Be Great》（2006）；《The Limits to Negativism》（2008）。 [TMIT](source-index.md#tmit) · [DARE06](source-index.md#dare06) · [NEG08](source-index.md#neg08)
- **中文归纳**　好机会往往出现在多数人回避的时候，但逆向本身不是理由：只有当共识错了、而且价格已经反映了过度的悲观时，逆向才有价值。没有好机会时，等待也是一种选择。
- **助手规则**　只有证据显示价格的悲观程度超过企业实际情况时，才把逆向作为论点。价格未核实或证据不足时，研究状态给等待或无法判断，并写明需要等待的价格、证据或事件。

### HM09 环境改变时重新校准

- **出处**　《Sea Change》（2022）。 [SEA22](source-index.md#sea22)
- **中文归纳**　利率等宏观环境的长期转变会改变资产的合理价格和可行的替代回报，过去一个时期的经验不一定适用于下一个时期。
- **助手规则**　机会成本用研究截止时点的 10 年期国债收益率（`Y-`）和情景文件声明的风险溢价，不用过去的平均利率。不对利率走势作预测。
