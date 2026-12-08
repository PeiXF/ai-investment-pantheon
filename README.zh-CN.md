<p align="center">
  <img src="assets/pantheon-logo.png" alt="AI Investment Pantheon 图标" width="148">
</p>
<h1 align="center">AI Investment Pantheon</h1>
<p align="center"><strong>多元投资视角，同一套证据标准。</strong></p>
<p align="center">借鉴沃伦·巴菲特、查理·芒格等投资大师公开研究方法的 AI 投资委员会。<br>以 SEC 披露为证据，以可复算的财务分析为基础。</p>
<p align="center">
  <a href="CHANGELOG.md"><img alt="Version 2.7.0" src="https://img.shields.io/badge/Version-2.7.0-CFA15B"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-142821"></a>
  <a href="#python-cli"><img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-CFA15B"></a>
  <a href="#codex-marketplace"><img alt="Codex" src="https://img.shields.io/badge/Codex-plugin-142821"></a>
  <a href="#claude-code-marketplace"><img alt="Claude Code" src="https://img.shields.io/badge/Claude%20Code-plugin-BB8253"></a>
</p>
<p align="center"><a href="#快速开始"><strong>快速开始</strong></a> · <a href="#投资委员会">投资委员会</a> · <a href="#工作原理">工作原理</a> · <a href="#文档">文档</a></p>
<p align="center"><a href="README.md">English</a> · 简体中文 · <a href="CHANGELOG.md">更新日志</a> · <a href="https://github.com/PeiXF/ai-investment-pantheon/issues">问题反馈</a></p>

---

## 为什么选择 Pantheon？

Pantheon 面向美国非金融上市公司的投资研究。不同于单一投资人格，它让不同投资视角建立在同一份证据之上，分析企业质量、资本配置，并在证据充分时复算情景估值。

| 核心能力 | 研究产出 |
| :--- | :--- |
| 投资委员会 | 独立研究底稿、主席综合判断、明确共识与分歧 |
| 证据驱动 | SEC EDGAR 披露、引证、证据分级与校验 |
| 财务分析 | 护城河、盈利质量、正常化现金流和重大资金义务 |
| 内在价值估算 | DCF、情景与敏感性分析、安全边际 |
| 持久化研究 | 本地底稿、观察名单、批量筛查与监测队列 |

## 快速开始

最简单的方法是让 Agent 帮你装。在 Codex 或 Claude Code 的会话中直接说：

```text
帮我安装这个插件：https://github.com/PeiXF/ai-investment-pantheon
```

Agent 会添加 Marketplace 并安装 `pantheon`，效果与下面的命令相同。它请求执行命令时确认即可，装好后新开会话。

也可以自己安装：根据使用环境选择入口。内置 Python 工具需要 **Python 3.10+**；CLI 从 GitHub 安装还需要 Git。

| [Codex](#codex-marketplace) | [Claude Code](#claude-code-marketplace) | [Python CLI](#python-cli) |
| :--- | :--- | :--- |
| 对话式研究和底稿 | 大师与专业 Skill | SEC 数据、筛查和估值 |

### Codex Marketplace

```sh
codex plugin marketplace add PeiXF/ai-investment-pantheon --ref main
codex plugin add pantheon@pantheon
```

请使用支持 Marketplace 命令的 Codex CLI。ChatGPT 桌面端也可通过 **Plugins** 安装，具体取决于客户端版本和工作区设置。[详细安装指南](docs/codex-installation.md)

### Claude Code Marketplace

```sh
claude plugin marketplace add PeiXF/ai-investment-pantheon
claude plugin install pantheon@pantheon
claude plugin list
```

新开会话后输入 `/` 查找 `pantheon:` 入口。内置 Python 工具负责 SEC 同步、筛查、估值和底稿校验；已登录的 Claude Code 会话撰写和复核底稿，委员会委员和证据复核员由子 Agent 执行。[插件管理](https://code.claude.com/docs/en/plugins/install)

### Python CLI

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install 'git+https://github.com/PeiXF/ai-investment-pantheon.git'
pantheon doctor
pantheon storage
```

[本地开发与安装](docs/development.md#本地开发) · [SEC 邮箱配置](#选择-sec-联系邮箱) · [更新与迁移](#更新到最新版)

## 开始第一次研究

在 ChatGPT 桌面端输入 `@`，或在 Codex CLI 输入 `/skills`，选择 `pantheon`。试试以下指令：

```text
研究英伟达，先查 SEC 披露。
```

```text
用芒格的方法研究英伟达。
```

```text
更新上次的英伟达研究。
```

第一条默认召开投资委员会，第二条指定单个大师，第三条复用历史研究。Codex 推理使用当前登录账户的额度。[使用手册](docs/usage.md)

## 投资委员会

| 投资视角 | 研究重点 | 状态 |
| :--- | :--- | :--- |
| **沃伦·巴菲特** | 企业所有者视角、现金创造与资本配置 | 已支持 |
| **查理·芒格** | 能力圈、逆向思考、激励和误判 | 已支持 |
| **霍华德·马克斯** | 第二层思维、风险即永久损失、上下行不对称和公司自身的周期位置 | 已支持；有已核实报价时加入默认委员会 |

大师 Skill 借鉴公开投资方法，并非投资人本人。各位大师按研究模式调用以下共享专业 Skill：

| Skill | 职责 |
| :--- | :--- |
| [`business-moat`](pantheon/skill_resources/specialists/) | 护城河、竞争优势的持续性与反证 |
| [`financial-forensics`](pantheon/skill_resources/specialists/) | 盈利质量、正常化现金与重大资金义务 |
| [`intrinsic-valuation`](pantheon/skill_resources/specialists/) | DCF、敏感性和安全边际 |
| [`market-expectations`](pantheon/skill_resources/specialists/) | 价格隐含的预期，与历史增长和增长区间对照 |
| [`growth-runway`](pantheon/skill_resources/specialists/) | 增长来源、再投资回报和交给估值的三档增速 |

[大师 Skill](pantheon/skill_resources/masters/) · [投资委员会工作流](docs/usage.md#投资委员会)

## 工作原理

```mermaid
flowchart TD
    A[研究请求] --> B[共享 SEC 证据]
    B --> C[巴菲特大师]
    B --> D[芒格大师]
    B --> M[马克斯大师]
    C --> R[证据复核]
    D --> R
    M --> R
    R --> E[主席综合判断]
    E --> F[校验研究底稿]
    F --> G[本地研究历史]
```

不指定大师时，委员会比较独立底稿、证据把握、最强反证和改变判断的条件。Claude Code 通过并行子 Agent 执行；Codex 在同一会话中依次执行，独立性依赖流程顺序。主席汇总前，由另一位复核者逐条核对结论是否被所引证据支持；不被支持的结论会降低底稿完成度，也不能进入共识。Python 负责取证、校验、估值复算和保存。结论标注所引用证据的等级：SEC 申报及政府数据、公司自行发布材料、第三方资料。

[断点续写与预检](docs/usage.md#断点续写与预检) · [持久数据与研究恢复](docs/usage.md#持久数据与恢复研究)

## 文档

| 文档 | 内容 |
| :--- | :--- |
| [安装指南](docs/codex-installation.md) | Codex 安装、更新、卸载 |
| [使用手册](docs/usage.md) | 研究、估值、存储、筛查和监测 |
| [开发指南](docs/development.md) | 测试、本地开发、纯净版构建和离线安装 |
| [更新日志](CHANGELOG.md) | 版本历史 |
| [安全政策](SECURITY.md) | 私密漏洞报告 |
| [贡献指南](CONTRIBUTING.md) | 贡献流程与 CLA |

### 选择 SEC 联系邮箱

首次访问真实 SEC 数据时，可填写自己的邮箱，或使用维护者共享联系方式继续。选择将保存至当前数据目录。填写个人邮箱可以让 SEC 识别相应请求的联系人；所有用户均须遵守访问限制。在交互式终端直接回车可使用共享联系人；脚本模式不弹出提示。`SEC_USER_AGENT` 优先于本地配置。

```sh
pantheon sec-contact
pantheon sec-contact --status
```

[SEC 访问说明](https://www.sec.gov/about/developer-resources)

### 更新到最新版

在 Codex 或 Claude Code 的会话中，也可以直接说：

```text
帮我把 pantheon 插件更新到最新版
```

<details>
<summary><strong>Codex 更新命令</strong></summary>

```sh
codex plugin marketplace upgrade pantheon
codex plugin add pantheon@pantheon
codex plugin list --marketplace pantheon --json
```

核对版本后新开聊天，必要时重启桌面端。若 Marketplace 固定在旧标签或提交，先切换到新标签或 `main`。

</details>

<details>
<summary><strong>Claude Code 更新命令</strong></summary>

```sh
claude plugin marketplace update pantheon
claude plugin update pantheon@pantheon
```

更新后重启 Claude Code。可在 `/plugin` 的 **Marketplaces** 中开启自动更新；第三方 Marketplace 默认关闭自动更新。

</details>

[Codex 更新与卸载](docs/codex-installation.md#更新和卸载) · [Claude Code 更新](https://code.claude.com/docs/en/plugins/install#keep-plugins-updated)

工作区统一安装由管理员同步 Marketplace；本地 Marketplace 用户先更新原始源码目录。旧独立 Codex Skill 应移除。更新时保留原数据目录。

### 从 Pondux 迁移

<details>
<summary><strong>已有用户迁移命令</strong></summary>

插件和 Marketplace 已更名为 `pantheon`，旧版 `pondux@pondux` 不会自动迁移至新名称。

```sh
codex plugin marketplace add PeiXF/ai-investment-pantheon --ref main
codex plugin add pantheon@pantheon
codex plugin remove pondux@pondux
codex plugin marketplace remove pondux
```

```sh
claude plugin marketplace add PeiXF/ai-investment-pantheon
claude plugin install pantheon@pantheon
claude plugin uninstall pondux@pondux
claude plugin marketplace remove pondux
```

CLI 用户使用新虚拟环境或先卸载旧包 `pondux` 或 `ai-buffett-agent`，将脚本中的 `pondux`、`buffett` 更换为 `pantheon`。

</details>

新安装默认使用 `~/.pantheon/`，源码目录直接运行使用 `.pantheon/`。新目录无数据时，可继续使用 `~/.pondux/` 或 `~/.ai-buffett/`。用 `pantheon storage` 核对路径，或通过 `PANTHEON_DATA_DIR`、`--data-dir` 指定数据目录；旧 `PONDUX_*`、`BUFFETT_*` 环境变量仍可使用。[数据恢复](docs/usage.md#持久数据与恢复研究)

<details>
<summary><strong>进阶 CLI 示例：真实 SEC 数据、批量筛查与监测</strong></summary>

```sh
pantheon resolve NVDA
pantheon sync 1045810
pantheon filings 1045810 --as-of "$(date +%F)"
pantheon masters
pantheon audit
```

以下命令在源码或发布快照根目录运行：

```sh
pantheon screen examples/us-large-cap.csv --as-of "$(date +%F)" --sync-sec --output screening.json --format text
pantheon screen-review screening.json --promotions-template choices.json
pantheon monitor examples/us-large-cap.csv --once
pantheon monitor-status --format text
```

[示例名单](examples/us-large-cap.csv) 是 2026 年 11 月 23 日的快照。`committee-prepare` 召开委员会；`codex-prepare --master munger` 指定大师；`codex-prepare --job <id>` 接手研究待办；`codex-validate` 检查字段和引证，`codex-save` 核对证据版本后保存。

[批量筛查](docs/usage.md#批量筛查) · [监测与研究队列](docs/usage.md#定时监测和研究队列)

</details>

<details>
<summary><strong>仓库目录结构</strong></summary>

| 路径 | 内容 |
| :--- | :--- |
| [pantheon/](pantheon/) | 共享 Python 运行时 |
| [pantheon/skill_resources/masters/](pantheon/skill_resources/masters/) | 巴菲特、芒格和马克斯大师 Skill |
| [pantheon/skill_resources/specialists/](pantheon/skill_resources/specialists/) | 共享专业 Skill |
| [plugins/pantheon/](plugins/pantheon/) | Codex 与 Claude Code 插件 |
| [examples/](examples/) | 公开示例名单 |
| [tests/](tests/) | 离线测试及合成样本 |
| [acceptance/](acceptance/) | 证据盲评工具、样本清单 |
| [docs/](docs/) | 文档 |

</details>

## 贡献与许可证

欢迎反馈问题与提交 PR。请参阅[贡献指南](CONTRIBUTING.md)，了解如何按 MIT 许可证提交改动。

Copyright © 2026 Pei Xianfeng。本版本按 [MIT 许可证](LICENSE)发布，此前发布的版本继续适用各自附带的许可证。请参阅[第三方资料说明](THIRD_PARTY_NOTICES.md)。

> AI Investment Pantheon 为独立项目，与其研究公开投资方法的投资人及机构无关联，未获其认可或授权。研究结果仅供参考，不构成个性化投资建议。投资决策由使用者自行负责。
