# AI Investment Pantheon

[English](README.md) · 简体中文

AI Investment Pantheon 基于 SEC EDGAR 披露研究美国非金融上市公司。它从企业如何持续创造现金出发，分析护城河和资本配置，在证据支持时复算情景估值，并保留研究底稿与观察名单历史。

项目提供 Python CLI、一个 Codex 研究入口和五个研究 Skill。每位投资大师对应一个主导研究的大师 Skill，护城河、财务质量和估值由各位大师共用的专业 Skill 完成。目前有两位大师：一位借鉴伯克希尔股东信中的企业所有者视角，一位依据查理·芒格公开发表的讲演和文字。霍华德·马克斯的位置已经预留。没有点名大师时，各位大师组成投资委员会，用同一份证据各自独立研究，再由主席比较他们的结论和分歧。

AI Investment Pantheon 为独立项目，与沃伦·巴菲特、伯克希尔·哈撒韦及项目研究其公开方法的其他投资人均无关联，未获其认可或授权。研究结果仅供参考，投资判断由使用者自行作出。

本项目原名 Pondux。已安装旧版的用户请参阅[从 Pondux 迁移](#从-pondux-迁移)。

## 安装

已安装 AI Investment Pantheon 的用户可以直接查看[更新到最新版](#更新到最新版)。

| 入口 | 用途 |
| --- | --- |
| [Codex Marketplace](#codex-marketplace) | 在已登录的 Codex 会话中查证据、撰写和更新底稿 |
| [Claude Code Marketplace](#claude-code-marketplace) | 使用五个研究 Skill 和内置 Python 工具 |
| [Python CLI](#python-cli) | 独立运行 SEC 同步、筛查、估值复算与本地存储 |

正式安装来源是 GitHub 仓库 `PeiXF/ai-investment-pantheon`。运行 Python 工具需要 Python 3.10 或更新版本。 [GitHub 发布仓库](https://github.com/PeiXF/ai-investment-pantheon)

### Codex Marketplace

在支持 Marketplace 命令的 Codex CLI 中运行以下命令。

```sh
codex plugin marketplace add PeiXF/ai-investment-pantheon --ref main
codex plugin add pantheon@pantheon
```

也可在 ChatGPT 桌面应用的 Codex 界面中，通过 **Plugins** 添加该 Marketplace 并安装 **AI Investment Pantheon**。可用入口取决于客户端版本和工作区设置。 [Codex 安装、更新和卸载](docs/codex-installation.md)

### Claude Code Marketplace

在终端运行以下命令，然后在新 Claude Code 会话中输入 `/` 查看 `pantheon:` 下的入口。

```sh
claude plugin marketplace add PeiXF/ai-investment-pantheon
claude plugin install pantheon@pantheon
claude plugin list
```

内置 Python 工具可同步 SEC、筛查和复算估值。完整研究底稿由已登录的 Codex 会话撰写。 [Claude Code 插件管理](https://code.claude.com/docs/en/plugins/install)

### Python CLI

在新虚拟环境中从 GitHub 安装。Git 安装需要本机可用的 Git。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install 'git+https://github.com/PeiXF/ai-investment-pantheon.git'
pantheon doctor
pantheon storage
```

Python 包名为 `ai-investment-pantheon`，安装后提供 `pantheon` 命令。从 `pondux` 或 `ai-buffett-agent` 升级时，请使用新的虚拟环境，或在原环境先卸载旧包。AI Investment Pantheon 不再提供旧的 `pondux` 和 `buffett` 命令，请改用 `pantheon`。发布源码或源码快照也支持本地安装。 [开发与本地安装](docs/development.md#本地开发)

## 选择 SEC 联系邮箱

首次在 AI Investment Pantheon 对话中查询真实 SEC 数据时，直接输入自己的邮箱即可保存，也可以选择 **继续运行，稍后更改**，使用维护者的共享联系方式。在交互式终端中，输入邮箱后按回车保存，直接按回车即可继续。AI Investment Pantheon 会在当前数据目录中记住选择。多人共用默认邮箱时，大量请求都会标注维护者为联系人。填写自己的邮箱后，SEC 可以直接联系相应的使用者。所有用户均须遵守 SEC 的访问频率限制。 [SEC 访问说明](https://www.sec.gov/about/developer-resources)

以后可以在对话中说「更改 SEC 联系邮箱」，或在终端运行 `pantheon sec-contact`。`pantheon sec-contact --status` 可查看当前配置来源，输出中会隐去邮箱。脚本运行时会自动继续。已设置的环境变量 `SEC_USER_AGENT` 优先于本地配置。

## 更新到最新版

从 GitHub Marketplace 安装的用户可以刷新原有来源。

### 更新 Codex 插件

在安装 AI Investment Pantheon 的同一台电脑上打开终端。ChatGPT 桌面端的 Codex 用户也可以使用这些命令。

```sh
codex plugin marketplace upgrade pantheon
codex plugin add pantheon@pantheon
codex plugin list --marketplace pantheon --json
```

查看输出中 `pantheon@pantheon` 的 `version`，然后新开一个 Codex 聊天。桌面端如果仍显示旧版，重启应用后再试。如果原先固定了 Git 标签或提交，先将 Marketplace 来源切换到新标签或 `main`。 [Codex 更新说明](docs/codex-installation.md#更新和卸载)

### 更新 Claude Code 插件

```sh
claude plugin marketplace update pantheon
claude plugin update pantheon@pantheon
```

更新后重新启动 Claude Code。要启用自动更新，在 Claude Code 中打开 `/plugin`，在 **Marketplaces** 标签中选择 **AI Investment Pantheon** 并开启自动更新。第三方 Marketplace 默认关闭自动更新。 [Claude Code 更新说明](https://code.claude.com/docs/en/plugins/install#keep-plugins-updated)

### 从 Pondux 迁移

插件和 Marketplace 已更名为 `pantheon`，原有的 `pondux@pondux` 不会自动更新到新名称。请安装 `pantheon@pantheon` 后移除旧条目，研究数据保持不变。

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

Python CLI 用户卸载 `pondux` 后安装 `ai-investment-pantheon`，并把脚本中的 `pondux` 或 `buffett` 改为 `pantheon`。`pantheon storage` 会继续使用 `~/.pondux/`，直到你迁移数据或设置 `PANTHEON_DATA_DIR`。

### 其他安装方式

- **工作区统一安装。** 由管理员同步 GitHub 来源。要立即同步，在 **Admin → Plugins → Marketplaces** 中选择 AI Investment Pantheon 并点击 **Sync now**。 [工作区同步说明](https://learn.chatgpt.com/docs/enterprise/plugin-management#keep-plugins-up-to-date)
- **本地 Marketplace。** 先更新原来的源码目录，再从该来源更新 AI Investment Pantheon。独立 Codex Skill 已停止提供，曾手动复制到 Skill 目录的用户请删除该副本，改用 Marketplace 安装。 [本地安装与更新](docs/codex-installation.md#更新和卸载)

研究底稿保存在独立数据库中。更新后继续使用原数据目录，可用 `storage` 查看实际路径。 [持久数据与恢复研究](docs/usage.md#持久数据与恢复研究)

## 在 Codex 中开展研究

在 ChatGPT 桌面应用中用 `@` 或在 Codex CLI 中用 `/skills` 选择 `pantheon`，输入「研究英伟达，先查 SEC 披露」。以后选同一入口并输入「更新上次的英伟达研究」，即可读取原底稿并同步新增披露。推理使用当前登录账号的 Codex 额度，Python 负责 SEC 取证、校验、估值复算和存储。没有点名大师时召开投资委员会：每位大师用同一份证据独立写底稿，互相看不到；再由主席把各自的研究状态、证据把握、最强反证和改变判断的条件并列比较，说明共识和分歧。Claude Code 用并行的子 agent 撰写委员底稿；Codex 在同一对话中依次撰写，独立性靠流程顺序保证。要由一位大师单独研究，输入「用芒格的方法研究英伟达」。命令行中用 `committee-prepare` 召开委员会，用 `codex-prepare --master munger` 让一位大师研究，用 `pantheon masters` 查看可选的大师。 [投资委员会](docs/usage.md#投资委员会)

| Skill | 角色 | 用途 |
| --- | --- | --- |
| `buffett-investing` | 大师：沃伦·巴菲特 | 公司研究、证据核验、筛查和投资底稿 |
| `munger-investing` | 大师：查理·芒格 | 能力圈与“太难”、反过来想、结合代理声明的激励检验和误判自查 |
| `business-moat` | 专业 | 竞争优势、持续性和反证 |
| `financial-forensics` | 专业 | 盈利质量、正常化现金与重大资金义务 |
| `intrinsic-valuation` | 专业 | 现金流折现、敏感性与安全边际 |

可将材料和草稿保存到本地后续写。先运行 `codex-validate` 检查字段和引证，再运行 `codex-save` 核对证据版本并保存。底稿的每条结论都标明所引证据的等级：一级为 SEC 申报和政府官方数据，二级为公司自行发布的材料（如 8-K 附件中的新闻稿），三级为第三方来源。`pantheon audit` 按大师汇总底稿的完成度和证据等级。 [断点续写与预检](docs/usage.md#断点续写与预检)

## 保存研究结果

新安装默认使用 `~/.pantheon/`，在源码目录直接运行时默认使用项目下的 `.pantheon/`。新目录没有数据时，会继续使用 Pondux 的 `~/.pondux/` 或 AI Buffett 的 `~/.ai-buffett/`。用 `pantheon storage` 查看实际数据位置，或通过 `PANTHEON_DATA_DIR` 和 `--data-dir` 指定持久目录。`PONDUX_*`、`BUFFETT_*` 环境变量仍可用于已有配置。 [升级与数据目录优先级](docs/usage.md#持久数据与恢复研究)

## 使用真实数据

以下命令使用真实 SEC 数据。后两条命令在已下载的源码或发布源码快照根目录使用公开示例名单。

```sh
pantheon resolve NVDA
pantheon sync 1045810
pantheon filings 1045810 --as-of "$(date +%F)"
pantheon screen examples/us-large-cap.csv --as-of "$(date +%F)" --sync-sec --output screening.json --format text
pantheon screen-review screening.json --promotions-template choices.json
```

`screen` 复算有证据的财务指标，`screen-review` 对照快筛底稿记录进入深研的取舍。示例名单是 2026 年 11 月 23 日的美国大型上市公司快照。 [批量筛查](docs/usage.md#批量筛查) · [公开示例名单](examples/us-large-cap.csv)

`monitor` 同步 SEC 并登记研究待办。用 `monitor-status` 查看待办，在已登录的 Codex 会话中用 `codex-prepare --job <编号>` 接手。底稿成功保存后关联到同一待办。 [监测与研究队列](docs/usage.md#定时监测和研究队列)

```sh
pantheon monitor examples/us-large-cap.csv --once
pantheon monitor-status --format text
```

## 目录结构

| 路径 | 内容 |
| --- | --- |
| [pantheon/](pantheon/) | 各位大师共用的 Python 运行时：取证、研究、财务、筛查、监测和存储 |
| [pantheon/skill_resources/masters/](pantheon/skill_resources/masters/) | 每位投资大师一个目录。`buffett/`、`munger/` 分别存放 `buffett-investing` 和 `munger-investing` Skill，`marks/` 为预留目录 |
| [pantheon/skill_resources/specialists/](pantheon/skill_resources/specialists/) | 各位大师共用的专业 Skill：护城河、财务排查和估值 |
| [examples/](examples/) | 公开的美国大型上市公司示例名单 |
| [plugins/pantheon/](plugins/pantheon/) | Codex 和 Claude Code 共用的插件 |
| [tests/](tests/) | 离线自动测试与合成样本 |
| [docs/](docs/) | 使用、开发和打包指南 |
| [acceptance/](acceptance/) | 证据盲评工具、SEC 样本清单及合成样本 |

## 文档

- [Codex 安装说明](docs/codex-installation.md)涵盖 Marketplace 安装、更新与卸载。
- [使用手册](docs/usage.md)涵盖 SEC 同步、Codex 研究、估值和定时监测。
- [开发指南](docs/development.md)涵盖测试、纯净版发布构建和离线安装。
- [更新日志](CHANGELOG.md)记录各版本变更。[安全政策](SECURITY.md)提供私密漏洞报告入口。

## 参与贡献

欢迎反馈问题和提交 PR。合并外部贡献前，请相应权利人授权 AI Investment Pantheon 按 AGPL 或单独约定的商业条款分发该贡献。贡献者保留版权。签署方式见[贡献指南](CONTRIBUTING.md)和[贡献者许可协议](CLA.md)。

## 许可证

Copyright © 2026 Pei Xianfeng.

AI Investment Pantheon 的公开版按 [GNU AGPL v3](LICENSE) 授权，适用版本为 `AGPL-3.0-only`。AGPL 允许遵守其条款的商业使用。需要另行约定许可条款时，可申请[商业授权](COMMERCIAL-LICENSING.md)。[第三方资料说明](THIRD_PARTY_NOTICES.md)列明项目引用的外部资料。
