# 在 Codex 安装 AI Investment Pantheon

[English](../README.md#codex-marketplace)

AI Investment Pantheon 的 Marketplace 与插件名称均为 `pantheon`，安装标识为 `pantheon@pantheon`。插件包含 `pantheon` 研究入口，`buffett-investing`、`munger-investing`、`marks-investing` 三个大师 Skill，`business-moat`、`financial-forensics`、`intrinsic-valuation`、`market-expectations`、`growth-runway` 五个专业 Skill，以及研究入口复核步骤使用的 `evidence-review`。发布源码包含安装文件。安装后使用自己的 Codex 账号开展研究。

## Codex CLI

需要支持 `codex plugin add` 和 `codex plugin marketplace add` 的客户端。运行研究 Agent 需要 Python 3.10 或更新版本，以及已登录的 Codex 会话。使用 Git 来源需要 Git 和仓库访问权限。 [官方 CLI 命令](https://learn.chatgpt.com/docs/developer-commands?surface=cli#codex-plugin)

### 从 GitHub 安装

从 `PeiXF/ai-investment-pantheon` 安装。若要固定到已发布的标签，在 `--ref` 后填写相应的 Git 标签。

```sh
codex plugin marketplace add PeiXF/ai-investment-pantheon --ref main
codex plugin add pantheon@pantheon
```

使用 `codex plugin list --marketplace pantheon --json` 查看插件条目，或用 `codex plugin marketplace list` 查看已注册的来源。交互式 CLI 中也可输入 `/plugins`。

### 从本地目录安装

解压或下载发布源码后，在包含 `.agents/plugins/marketplace.json` 的目录运行。`"$(pwd)"` 会保留路径中的空格，也可直接填写带引号的源码绝对路径。 [构建本地发布候选](development.md#构建纯净版发布候选)

```sh
codex plugin marketplace add "$(pwd)"
codex plugin add pantheon@pantheon
```

## Codex 桌面应用

在 ChatGPT 桌面应用中切到 Codex。如果客户端提供 **Add Marketplace**，输入 `https://github.com/PeiXF/ai-investment-pantheon` 和分支或 Git ref，再选择 **AI Investment Pantheon** 安装。使用本地发布源码时，打开本地源码根目录并重启应用，再从侧栏 **Plugins** 安装。Marketplace 的可用来源由工作区设置决定。 [官方本地插件文档](https://developers.openai.com/plugins/build/plugins#install-a-local-plugin-manually)

## 首次使用

新开一个 Codex 会话。在桌面输入 `@` 打开选择器，在 CLI 输入 `/skills` 或 `$`。选择 **AI Investment Pantheon** 插件的 `pantheon` 研究入口后，可输入「研究英伟达，先查 SEC 披露并说明最重要的反证」。没有点名大师时，入口会召开投资委员会，由各位大师独立研究后再由主席汇总。要只用芒格的方法，输入「用芒格的方法研究英伟达」。也可以从同一插件选择五个研究 Skill。 [技能选择器说明](https://learn.chatgpt.com/docs/skills-and-plugins)

首次请求真实 SEC 数据时，可直接使用 AI Investment Pantheon 的内置 SEC 联系方式。想看看别的公司也可以要求检查美国大型上市公司名单。以后可以选择同一研究入口并输入「更新上次的英伟达研究」。登录的 Codex 会话使用当前账户额度研究，Python 负责 SEC 证据、估值复算、底稿校验和保存。

新安装默认把研究底稿、证据和运行历史保存在 `~/.pantheon/research.sqlite3`。已有数据可能继续使用旧路径。用 `storage` 查看实际位置，也可用 `PANTHEON_DATA_DIR` 选择可写的持久路径。 [存储与恢复说明](usage.md#持久数据与恢复研究)

### SEC 连接排查

在运行研究的同一环境中执行 `pantheon doctor --check-sec`。从插件源码运行时，用 `python3 -I -B plugins/pantheon/skills/pantheon/scripts/pantheon_cli.py doctor --check-sec`。命令分别报告 `www.sec.gov` 的公司目录和 `data.sec.gov` 的数据 API。若宿主限制联网，通过其权限设置授权访问这两个 HTTPS 域名，再运行原命令。带估值情景研究时还会访问 `home.treasury.gov` 下载国债收益率，用 `pantheon doctor --check-treasury` 单独验证。已同步的公司可以在同一研究库中用 `resolve AMZN --cached-only` 离线查找，缓存可用时按已入库申报日期继续研究。

## 更新和卸载

**本地来源。** 在原目录更新源码快照或 Git 工作副本后，再运行 `codex plugin add pantheon@pantheon`。桌面应用重启后可读取更新的本地来源。用 CLI 更新前需在 CLI 注册该目录。打开新 Codex 会话使用更新后的版本。

**Git 来源。** 要获取已配置分支或 ref 的最新内容，依次运行以下命令，再打开新会话。若原来固定在一个版本标签，要升级到其他标签，需注册新 ref。

```sh
codex plugin marketplace upgrade pantheon
codex plugin add pantheon@pantheon
```

**从旧插件升级。** 原 `pondux@pondux` 和更早的 `ai-buffett@ai-buffett` 与 AI Investment Pantheon 使用不同的安装标识。按本页命令注册 `pantheon` 并安装，然后可移除旧插件和旧 Marketplace。先运行 `storage` 确认底稿所在的目录。既有研究库由持久存储配置管理，切换插件时继续使用原数据目录即可。独立 Skill 已停止提供，曾手动复制到 `~/.agents/skills/` 的旧版 Skill 可直接删除。

**卸载。** 桌面应用可在 **Plugins** 的插件详情中选择 **Uninstall plugin**。使用 CLI 可先卸载插件，再移除已注册的 Marketplace。研究库单独存放于数据目录。 [官方插件管理说明](https://learn.chatgpt.com/docs/plugins#remove-a-plugin)

```sh
codex plugin remove pantheon@pantheon
codex plugin marketplace remove pantheon
```

## 从本地源码验证

要生成和核对 Marketplace 安装包，从项目根目录运行以下命令。

```sh
python3 scripts/build_codex_marketplace.py
python3 -I -B plugins/pantheon/skills/pantheon/scripts/pantheon_cli.py doctor
python3 scripts/build_codex_marketplace.py --check
python3 scripts/smoke_codex_marketplace.py
```

发布构建会生成安装目录，Codex 安装器直接复制该目录。隔离测试调用本机 CLI 检查 Skill 发现，并从安装路径运行合成估值。真实模型的自动选择、账户权限和桌面交互需要在对应会话中验证。 [定时监测和研究队列](usage.md#定时监测和研究队列)
