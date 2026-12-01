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

Python 发布包名为 `ai-investment-pantheon`，CLI 名为 `pantheon`，通过 `python -m pantheon` 或安装后的 `pantheon` 命令启动。运行时代码位于 `pantheon/`。原有的 `pondux`、`buffett` 命令以及 `python -m pondux`、`python -m buffett` 保留供既有调用使用，后两者由 [pondux/](../pondux/) 和 [buffett/](../buffett/) 两个兼容入口提供。只需从本地源码安装 CLI 时，可在虚拟环境中执行 `python -m pip install .`。

受控数据保存在 `tests/fixtures/`，供自动测试。用户示例和 Skill 发行包使用可公开的公司名单。运行生成的数据库、缓存和配置存放在本地。同证据盲评工具和合成样本存放在 [acceptance/](../acceptance/)。

## 真实公司回归集

[`acceptance/real_fixtures.py`](../acceptance/real_fixtures.py) 用固定截止日的真实申报测量选段、目标句子和筛查覆盖率。公司清单在 [`acceptance/real-fixtures.json`](../acceptance/real-fixtures.json)。原始文件存在仓库外，默认路径是 `~/.pantheon/real-fixtures/`，也可以继续读取旧版 `~/.pondux/real-fixtures/` 或 `~/.ai-buffett/real-fixtures/`。原始文件按 SHA-256 命名，清单记录请求路径、网址、大小和哈希。

```sh
python acceptance/real_fixtures.py fetch          # 联网，使用与 pantheon sync 相同的 SEC 联系方式
python acceptance/real_fixtures.py check --output work/real-check.json
```

- `fetch` 走正式的 `sync` 和 `filing-text` 路径，经同一限速传输记录每个响应。已在清单里且本地存储完好的文件不再下载，`--refresh` 强制重下，`--only TICKER` 只处理指定公司。每处理完一家就写回清单。
- `check` 不联网，把记录的文件回放进临时数据库，对每家公司的每个模式运行 sync、filing-text 和 codex-prepare。输出段落数和字节数、各模式是否选中集中度、分部和在手订单句子、prepare 的输入字节数和页数，以及筛查指标的 ok、missing、noncomparable 和原因码。文件缺失或哈希不符时逐项报出。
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

修改应用时从 `pantheon/` 下相应模块入手。`skills/pantheon/runtime/pantheon/` 由 `python3 scripts/build_codex_skill.py` 生成，保留相同的包结构，供 Codex 独立运行。用同一脚本加 `--check` 核对发行目录。

## 内置研究 Skill

运行时资源的项目内源目录是 [pantheon/skill_resources/](../pantheon/skill_resources/)，分为两层。`masters/` 下每位投资大师一个目录，存放主导研究的大师 Skill。`specialists/` 下是各位大师都可调用的专业 Skill。Skill、文档、模板和脚本作为包数据进入 wheel 和源码包。每次打开研究或估值时，程序从当前 Python 安装定位资源，与工作目录无关。

```text
pantheon/skill_resources/
├── masters/
│   ├── buffett/              buffett-investing
│   ├── munger/               预留：查理·芒格
│   ├── fisher/               预留：菲利普·费雪
│   ├── graham/               预留：本杰明·格雷厄姆
│   ├── lynch/                预留：彼得·林奇
│   └── marks/                预留：霍华德·马克斯
└── specialists/
    ├── business-moat/
    ├── financial-forensics/
    └── intrinsic-valuation/
```

| Skill | 源目录 | 版本 | 职责 |
| --- | --- | --- | --- |
| `buffett-investing` | `masters/buffett/` | 0.4.1 | 研究流程、证据核验及底稿模板 |
| `business-moat` | `specialists/business-moat/` | 0.2 | 护城河和反证 |
| `financial-forensics` | `specialists/financial-forensics/` | 0.2 | 财务质量、正常化现金和义务 |
| `intrinsic-valuation` | `specialists/intrinsic-valuation/` | 0.2.1 | DCF 方法和独立计算脚本 |

Skill 名称与源目录的对应关系登记在 `pantheon/skills.py` 的 `SOURCES` 和 `scripts/build_codex_marketplace.py` 的 `METHODS`，测试核对两者一致。安装后的插件仍把每个 Skill 平铺为 `skills/<Skill 名称>/`，`Skills` 同时支持这两种布局。

### 新增投资大师

1. 在 `masters/<大师>/` 下编写该大师的 `SKILL.md`，`name` 用 `<大师>-investing` 形式，并按需添加 `references/`、`assets/`、`scripts/` 和 `agents/`。删除目录中的 `.gitkeep`。
2. 在 `pantheon/skills.py` 的 `VERSIONS` 与 `SOURCES`、`scripts/build_codex_marketplace.py` 的 `METHODS` 中登记该 Skill。
3. 目前研究模式 `MODES` 和 Codex 材料准备由 `buffett-investing` 主导。新大师要独立主导研究时，还需扩展研究模式的大师选择。
4. 重新生成独立 Skill 和 Marketplace，运行自动测试。

这些方法源于原 AI Buffett 0.4.1 插件发行包。仓库保留每个研究方法的一份源文件，市场安装包和独立 Skill 由该目录生成。

Marketplace 构建使用 `pantheon/skills.py` 的 `PLUGIN_VERSION` 生成三份插件清单。测试核对插件版本与 `pyproject.toml` 中的 Python 包版本一致。构建也会从专业 Skill 原件生成主 Skill 的 `references/specialists/`，供只能读取主 Skill 目录的会话调用。

DCF 计算器的 SHA‑256 为 `5e5acb916b2194dd3238ae3b12c372e5eecb3a0597618a8675768e38a3894379`。升级计算器或研究方法时，更新对应版本检查，运行 `pantheon doctor` 和自动测试，验证既有底稿及估值输入可读取。

`pantheon --skills /path/to/skills doctor` 可覆盖内置资源。优先级为命令行参数、`PANTHEON_SKILL_ROOT`、`PONDUX_SKILL_ROOT`、`BUFFETT_SKILL_ROOT`。同版本的 `pondux` 和 `ai-buffett` 插件目录也可用作兼容资源目录。覆盖路径须为可信目录，因为 DCF 会执行其中的计算脚本。

## Codex 和 Claude Code Marketplace 分发

Marketplace 名称和插件名均为 `pantheon`，插件标识为 `pantheon@pantheon`。Codex 的 [.agents/plugins/marketplace.json](../.agents/plugins/marketplace.json) 与 Claude Code 的 [.claude-plugin/marketplace.json](../.claude-plugin/marketplace.json) 都指向 [plugins/pantheon/](../plugins/pantheon/)。生成器同时写入该目录下的 `plugin.json`、`.codex-plugin/plugin.json` 和 `.claude-plugin/plugin.json`。Claude Code 从插件根目录的 `skills/` 发现各 Skill。各研究 Skill 的方法版本独立于 Marketplace 发行版本。

修改方法、运行时或 Agent 入口时，编辑 `pantheon/skill_resources/`、`pantheon/` 或 `.agents/skills/pantheon-local/SKILL.md` 中的源文件。独立 Skill 和 Marketplace 的 Agent 入口共用同一生成逻辑。Marketplace 的四个方法 Skill 各自保留说明、参考资料、模板和脚本，从 `masters/` 和 `specialists/` 平铺生成到 `plugins/pantheon/skills/`。`buffett-investing` 可读取相邻的专业 Skill。打包的 Agent 从自己的 `runtime/` 读取同版方法，其中的方法入口使用 `WORKFLOW.md`，避免被客户端重复注册。

```sh
python3 scripts/build_codex_skill.py
python3 scripts/build_codex_marketplace.py
python3 scripts/build_codex_skill.py --check
python3 scripts/build_codex_marketplace.py --check
python3 -m pytest -q
python3 tests/run_offline.py
python3 scripts/smoke_codex_marketplace.py
claude plugin validate . --strict
claude plugin validate ./plugins/pantheon --strict
```

开发工作目录中的旧 `skills/ai-buffett/` 可用 `python3 scripts/build_codex_skill.py --legacy` 重新生成，在该命令加 `--check` 核对。公开发布候选包含 `skills/pantheon/`。

隔离的 Codex CLI 冒烟脚本使用临时用户目录和工作目录，验证本地目录与临时 Git 仓库的注册、安装、发现、更新和卸载，并在安装缓存中运行合成 DCF。Claude Code 的两条验证命令检查 Marketplace 和插件的清单与入口。离线检查覆盖路由文档、资源及 Python 的研究模式。 [Codex 安装说明](codex-installation.md) · [Claude Code 安装说明](../README.zh-CN.md#claude-code-marketplace)

## 构建纯净版发布候选

在项目根目录运行以下命令。输出目录需为新路径。

```sh
python3 -B scripts/build_release.py --output dist/pantheon-release
```

构建按公开文件清单复制源码、文档、配置、离线测试和样本，重新生成两套 Marketplace 和独立 Skill，并检查候选内容。用户数据库、凭据、缓存、日志、内部发布审查和验收运行输出留在本地。检查将公开的 Git 历史仍需在最终拟发布的仓库进行。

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
