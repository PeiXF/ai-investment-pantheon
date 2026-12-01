# Pondux

[English](README.md) · 简体中文

Pondux 基于 SEC EDGAR 披露研究美国非金融上市公司。它从企业如何持续创造现金出发，分析护城河和资本配置，在证据支持时复算情景估值，并保留研究底稿与观察名单历史。

项目提供 Python CLI、一个 Codex 研究入口和四个研究 Skill。研究方法借鉴了伯克希尔股东信中的企业所有者视角。Pondux 为独立项目，与沃伦·巴菲特本人及伯克希尔·哈撒韦无关联，未获其认可或授权。研究结果仅供参考，投资判断由使用者自行作出。

## 安装

已安装 Pondux 的用户可以直接查看[更新到最新版](#更新到最新版)。

| 入口 | 用途 |
| --- | --- |
| [Codex Marketplace](#codex-marketplace) | 在已登录的 Codex 会话中查证据、撰写和更新底稿 |
| [Claude Code Marketplace](#claude-code-marketplace) | 使用四个研究 Skill 和内置 Python 工具 |
| [Python CLI](#python-cli) | 独立运行 SEC 同步、筛查、估值复算与本地存储 |

正式安装来源是 GitHub 仓库 `PeiXF/pondux`。运行 Python 工具需要 Python 3.10 或更新版本。 [GitHub 发布仓库](https://github.com/PeiXF/pondux)

### Codex Marketplace

在支持 Marketplace 命令的 Codex CLI 中运行以下命令。

```sh
codex plugin marketplace add PeiXF/pondux --ref main
codex plugin add pondux@pondux
```

也可在 ChatGPT 桌面应用的 Codex 界面中，通过 **Plugins** 添加该 Marketplace 并安装 **Pondux**。可用入口取决于客户端版本和工作区设置。 [Codex 安装、更新和卸载](docs/codex-installation.md)

### Claude Code Marketplace

在终端运行以下命令，然后在新 Claude Code 会话中输入 `/` 查看 `pondux:` 下的入口。

```sh
claude plugin marketplace add PeiXF/pondux
claude plugin install pondux@pondux
claude plugin list
```

内置 Python 工具可同步 SEC、筛查和复算估值。完整研究底稿由已登录的 Codex 会话撰写。 [Claude Code 插件管理](https://code.claude.com/docs/en/plugins/install)

### Python CLI

在新虚拟环境中从 GitHub 安装。Git 安装需要本机可用的 Git。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install 'git+https://github.com/PeiXF/pondux.git'
pondux doctor
pondux storage
```

从 `ai-buffett-agent` 升级时，请使用新的虚拟环境，或在原环境先卸载旧包再安装 `pondux`。两个包会安装同名的 `buffett` 入口。发布源码或源码快照也支持本地安装。 [开发与本地安装](docs/development.md#本地开发)

## 选择 SEC 联系邮箱

首次在 Pondux 对话中查询真实 SEC 数据时，直接输入自己的邮箱即可保存，也可以选择 **继续运行，稍后更改**，使用维护者的共享联系方式。在交互式终端中，输入邮箱后按回车保存，直接按回车即可继续。Pondux 会在当前数据目录中记住选择。多人共用默认邮箱时，大量请求都会标注维护者为联系人。填写自己的邮箱后，SEC 可以直接联系相应的使用者。所有用户均须遵守 SEC 的访问频率限制。 [SEC 访问说明](https://www.sec.gov/about/developer-resources)

以后可以在对话中说「更改 SEC 联系邮箱」，或在终端运行 `pondux sec-contact`。`pondux sec-contact --status` 可查看当前配置来源，输出中会隐去邮箱。脚本运行时会自动继续。已设置的环境变量 `SEC_USER_AGENT` 优先于本地配置。

## 更新到最新版

从 GitHub Marketplace 安装的用户可以刷新原有来源。

### 更新 Codex 插件

在安装 Pondux 的同一台电脑上打开终端。ChatGPT 桌面端的 Codex 用户也可以使用这些命令。

```sh
codex plugin marketplace upgrade pondux
codex plugin add pondux@pondux
codex plugin list --marketplace pondux --json
```

查看输出中 `pondux@pondux` 的 `version`，然后新开一个 Codex 聊天。桌面端如果仍显示旧版，重启应用后再试。如果原先固定了 Git 标签或提交，先将 Marketplace 来源切换到新标签或 `main`。 [Codex 更新说明](docs/codex-installation.md#更新和卸载)

### 更新 Claude Code 插件

```sh
claude plugin marketplace update pondux
claude plugin update pondux@pondux
```

更新后重新启动 Claude Code。要启用自动更新，在 Claude Code 中打开 `/plugin`，在 **Marketplaces** 标签中选择 **Pondux** 并开启自动更新。第三方 Marketplace 默认关闭自动更新。 [Claude Code 更新说明](https://code.claude.com/docs/en/plugins/install#keep-plugins-updated)

### 其他安装方式

- **工作区统一安装。** 由管理员同步 GitHub 来源。要立即同步，在 **Admin → Plugins → Marketplaces** 中选择 Pondux 并点击 **Sync now**。 [工作区同步说明](https://learn.chatgpt.com/docs/enterprise/plugin-management#keep-plugins-up-to-date)
- **本地 Marketplace 或独立 Codex Skill。** 本地 Marketplace 用户先更新原来的源码目录，再从该来源更新 Pondux。手动安装独立 Skill 的用户用新版的完整 `skills/pondux/` 目录替换原安装目录，然后新开一个 Codex 聊天。 [本地安装与更新](docs/codex-installation.md#更新和卸载)

研究底稿保存在独立数据库中。更新后继续使用原数据目录，可用 `storage` 查看实际路径。 [持久数据与恢复研究](docs/usage.md#持久数据与恢复研究)

## 在 Codex 中开展研究

在 ChatGPT 桌面应用中用 `@` 或在 Codex CLI 中用 `/skills` 选择 `pondux`，输入「研究英伟达，先查 SEC 披露」。以后选同一入口并输入「更新上次的英伟达研究」，即可读取原底稿并同步新增披露。推理使用当前登录账号的 Codex 额度，Python 负责 SEC 取证、校验、估值复算和存储。

| Skill | 用途 |
| --- | --- |
| `buffett-investing` | 公司研究、证据核验、筛查和投资底稿 |
| `business-moat` | 竞争优势、持续性和反证 |
| `financial-forensics` | 盈利质量、正常化现金与重大资金义务 |
| `intrinsic-valuation` | 现金流折现、敏感性与安全边际 |

可将材料和草稿保存到本地后续写。先运行 `codex-validate` 检查字段和引证，再运行 `codex-save` 核对证据版本并保存。 [断点续写与预检](docs/usage.md#断点续写与预检)

## 保存研究结果

新安装默认使用 `~/.pondux/`，在源码目录直接运行时默认使用项目下的 `.pondux/`。既有旧版数据仍可从原目录读取。用 `pondux storage` 查看实际数据位置，或通过 `PONDUX_DATA_DIR` 和 `--data-dir` 指定持久目录。`buffett` 命令和 `BUFFETT_DATA_DIR` 仍可用于旧脚本。 [升级与数据目录优先级](docs/usage.md#持久数据与恢复研究)

## 使用真实数据

以下命令使用真实 SEC 数据。后两条命令在已下载的源码或发布源码快照根目录使用公开示例名单。

```sh
pondux resolve NVDA
pondux sync 1045810
pondux filings 1045810 --as-of "$(date +%F)"
pondux screen examples/us-large-cap.csv --as-of "$(date +%F)" --sync-sec --output screening.json --format text
pondux screen-review screening.json --promotions-template choices.json
```

`screen` 复算有证据的财务指标，`screen-review` 对照快筛底稿记录进入深研的取舍。示例名单是 2026 年 11 月 23 日的美国大型上市公司快照。 [批量筛查](docs/usage.md#批量筛查) · [公开示例名单](examples/us-large-cap.csv)

`monitor` 同步 SEC 并登记研究待办。用 `monitor-status` 查看待办，在已登录的 Codex 会话中用 `codex-prepare --job <编号>` 接手。底稿成功保存后关联到同一待办。 [监测与研究队列](docs/usage.md#定时监测和研究队列)

```sh
pondux monitor examples/us-large-cap.csv --once
pondux monitor-status --format text
```

## 目录结构

| 路径 | 内容 |
| --- | --- |
| [buffett/](buffett/) | Python 取证、研究、财务、筛查、监测和存储运行时 |
| [buffett/skill_resources/](buffett/skill_resources/) | 四个研究 Skill 的方法、模板和计算脚本 |
| [examples/](examples/) | 公开的美国大型上市公司示例名单 |
| [skills/pondux/](skills/pondux/) | 可独立安装的 Codex Skill |
| [plugins/pondux/](plugins/pondux/) | Codex 和 Claude Code 共用的插件 |
| [tests/](tests/) | 离线自动测试与合成样本 |
| [docs/](docs/) | 使用、开发和打包指南 |
| [acceptance/](acceptance/) | 证据盲评工具、SEC 样本清单及合成样本 |

## 文档

- [Codex 安装说明](docs/codex-installation.md)涵盖 Marketplace 和独立 Skill 安装、更新与卸载。
- [使用手册](docs/usage.md)涵盖 SEC 同步、Codex 研究、估值和定时监测。
- [开发指南](docs/development.md)涵盖测试、纯净版发布构建和离线安装。
- [更新日志](CHANGELOG.md)记录各版本变更。[安全政策](SECURITY.md)提供私密漏洞报告入口。

## 参与贡献

欢迎反馈问题和提交 PR。合并外部贡献前，请相应权利人授权 Pondux 按 AGPL 或单独约定的商业条款分发该贡献。贡献者保留版权。签署方式见[贡献指南](CONTRIBUTING.md)和[贡献者许可协议](CLA.md)。

## 许可证

Copyright © 2026 Pei Xianfeng.

Pondux 的公开版按 [GNU AGPL v3](LICENSE) 授权，适用版本为 `AGPL-3.0-only`。AGPL 允许遵守其条款的商业使用。需要另行约定许可条款时，可申请[商业授权](COMMERCIAL-LICENSING.md)。[第三方资料说明](THIRD_PARTY_NOTICES.md)列明项目引用的外部资料。
