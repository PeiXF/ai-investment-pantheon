# Pondux

English · [简体中文](README.zh-CN.md)

Pondux researches US-listed non-financial companies using SEC EDGAR disclosures. It examines how a business generates cash, evaluates competitive advantages and capital allocation, calculates scenario valuations when the evidence supports them, and keeps local research memo and watchlist history.

The project includes a Python CLI, a Codex research entry, and four research skills. Its research methods draw on the business-owner perspective in Berkshire Hathaway shareholder letters. Pondux is independent of Warren Buffett and Berkshire Hathaway and has no affiliation with or endorsement from either. Research outputs are for informational use. Users are responsible for their investment decisions.

## Installation

If you already have Pondux, see [Update to the latest version](#update-to-the-latest-version).

| Install in | Use it for |
| --- | --- |
| [Codex Marketplace](#codex-marketplace) | Check evidence, write memos, and update research in a signed-in Codex session |
| [Claude Code Marketplace](#claude-code-marketplace) | Use the four research skills and bundled Python tools |
| [Python CLI](#python-cli) | Run SEC synchronization, screening, valuation, and storage independently |

The release source is the `PeiXF/pondux` GitHub repository. The Python tools require Python 3.10 or later. [GitHub release repository](https://github.com/PeiXF/pondux)

### Codex Marketplace

Run these commands in a Codex CLI that supports Marketplace commands.

```sh
codex plugin marketplace add PeiXF/pondux --ref main
codex plugin add pondux@pondux
```

In Codex in the ChatGPT desktop app, you can also add the marketplace from **Plugins** and install **Pondux**. Availability depends on the client version and workspace settings. [Codex installation, updates, and removal](docs/codex-installation.md)

### Claude Code Marketplace

Run these commands in a terminal. In a new Claude Code session, type `/` to find entries under `pondux:`.

```sh
claude plugin marketplace add PeiXF/pondux
claude plugin install pondux@pondux
claude plugin list
```

The bundled Python tools synchronize SEC disclosures, screen companies, and calculate valuations. Use a signed-in Codex session to write and save a full research memo. [Claude Code plugin management](https://code.claude.com/docs/en/plugins/install)

### Python CLI

Install from GitHub in a fresh virtual environment. This installation requires Git.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install 'git+https://github.com/PeiXF/pondux.git'
pondux doctor
pondux storage
```

When upgrading from `ai-buffett-agent`, use a fresh virtual environment or uninstall the old package before installing `pondux` in the same environment. Both packages install the `buffett` command. You can also install from the released source or a source snapshot. [Development and local installation](docs/development.md#本地开发)

## Choose your SEC contact

On your first live SEC lookup in Pondux chat, enter your email or select **Continue and change later** to use the maintainer’s shared contact. In an interactive terminal, type your email and press Enter to save it, or press Enter on an empty line to continue. Pondux remembers your choice in the active data directory. When many installations use the default, all of that traffic lists the maintainer as its contact. Your own email identifies your requests to the SEC. All users are subject to the SEC’s fair-access limits. [SEC access guidance](https://www.sec.gov/about/developer-resources)

To change it later, ask Pondux to change your SEC email or run `pondux sec-contact` in a terminal. `pondux sec-contact --status` shows the active source without printing the address. Scripts run without a prompt. An existing `SEC_USER_AGENT` overrides the local contact file.

## Update to the latest version

If you installed Pondux from a GitHub marketplace, refresh the marketplace you already use.

### Update the Codex plugin

Open a terminal on the same computer where you installed Pondux. These commands also work for Codex users in the ChatGPT desktop app.

```sh
codex plugin marketplace upgrade pondux
codex plugin add pondux@pondux
codex plugin list --marketplace pondux --json
```

Check the reported `version` for `pondux@pondux`, then start a new Codex chat. If the desktop app still shows the old version, restart it and try again. If your marketplace is pinned to a Git tag or commit, switch its source to the new tag or to `main` first. [Codex update instructions](docs/codex-installation.md#更新和卸载)

### Update the Claude Code plugin

```sh
claude plugin marketplace update pondux
claude plugin update pondux@pondux
```

Restart Claude Code after the update. To enable automatic updates, open `/plugin`, select **Pondux** on the **Marketplaces** tab, and turn on auto-update. Third-party marketplaces have auto-update off by default. [Claude Code update instructions](https://code.claude.com/docs/en/plugins/install#keep-plugins-updated)

### Other installation methods

- **Workspace-managed installation.** Your workspace admin syncs the GitHub source. To sync immediately, the admin can select Pondux under **Admin → Plugins → Marketplaces** and choose **Sync now**. [Workspace sync instructions](https://learn.chatgpt.com/docs/enterprise/plugin-management#keep-plugins-up-to-date)
- **Local marketplace or standalone Codex Skill.** For a local marketplace, update the original source directory, then update Pondux from that source. For a manually installed Skill, replace the installed directory with the complete new `skills/pondux/` directory and start a new Codex chat. [Local installation and updates](docs/codex-installation.md#更新和卸载)

Research memos are stored in a separate database. Keep using the same data directory after an update. Run `storage` to find its location. [Persistent data and research recovery](docs/usage.md#持久数据与恢复研究)

## Run a research session in Codex

Use `@` in the ChatGPT desktop app or `/skills` in the Codex CLI to select `pondux`, then ask “Research NVIDIA using SEC filings.” To reuse a memo and sync new disclosures, select the same entry and ask “Update my last NVIDIA memo.” The signed-in Codex session uses your account allowance. Python fetches SEC evidence, validates data, recalculates valuations, and saves the memo.

| Skill | Purpose |
| --- | --- |
| `buffett-investing` | Company research, evidence checks, screening, and investment memos |
| `business-moat` | Competitive advantages, durability, and evidence against the thesis |
| `financial-forensics` | Earnings quality, normalized cash, and material obligations |
| `intrinsic-valuation` | Discounted cash flow, sensitivity, and margin of safety |

You can save prepared materials and drafts to resume later. Run `codex-validate` to check fields and citations, then `codex-save` to check the evidence version and save. [Resuming and validating research](docs/usage.md#断点续写与预检)

## Research storage

New installations default to `~/.pondux/`. Direct runs from the source tree default to `.pondux/` in that tree. Existing data is still available from its previous location. Run `pondux storage` to see the active path, or use `PONDUX_DATA_DIR` or `--data-dir` to select a persistent directory. The `buffett` command and `BUFFETT_DATA_DIR` remain available for existing scripts. [Upgrading and data directory precedence](docs/usage.md#持久数据与恢复研究)

## Work with live data

The commands below access live SEC data. Run the final two from the root of a downloaded source tree or release snapshot to use the public sample list.

```sh
pondux resolve NVDA
pondux sync 1045810
pondux filings 1045810 --as-of "$(date +%F)"
pondux screen examples/us-large-cap.csv --as-of "$(date +%F)" --sync-sec --output screening.json --format text
pondux screen-review screening.json --promotions-template choices.json
```

`screen` computes financial measures from available evidence. `screen-review` records which companies move to deeper research and why. The sample is a snapshot of large US-listed companies as of November 23, 2026. [Batch screening](docs/usage.md#批量筛查) · [Public sample list](examples/us-large-cap.csv)

`monitor` syncs SEC disclosures and queues research tasks. Run `monitor-status` to see the queue. In a signed-in Codex session, use `codex-prepare --job <id>` to take a task. Saving its memo links it to the task. [Monitoring and the research queue](docs/usage.md#定时监测和研究队列)

```sh
pondux monitor examples/us-large-cap.csv --once
pondux monitor-status --format text
```

## Repository layout

| Path | Contents |
| --- | --- |
| [buffett/](buffett/) | Python runtime for evidence, research, financial analysis, screening, monitoring, and storage |
| [buffett/skill_resources/](buffett/skill_resources/) | Methods, templates, and calculators for four research skills |
| [examples/](examples/) | Public sample list of large US-listed companies |
| [skills/pondux/](skills/pondux/) | Standalone Codex skill |
| [plugins/pondux/](plugins/pondux/) | Shared Codex and Claude Code plugin |
| [tests/](tests/) | Offline tests and synthetic fixtures |
| [docs/](docs/) | Usage, development, and packaging guides |
| [acceptance/](acceptance/) | Blind review tooling, SEC fixture manifests, and synthetic samples |

## Documentation

- [Codex installation guide](docs/codex-installation.md) covers Marketplace and standalone skill installation, updates, and removal.
- [Usage guide](docs/usage.md) covers SEC synchronization, Codex research, valuation, and monitoring.
- [Development guide](docs/development.md) covers tests, clean release builds, and offline installation.
- [Changelog](CHANGELOG.md) covers version history. See the [security policy](SECURITY.md) for private vulnerability reporting.

## Contributing

We welcome bug reports and pull requests. Before merging an external contribution, we ask its rights holder to grant Pondux permission to distribute it under the AGPL and separate commercial terms. The contributor retains copyright. See the [contribution and signing instructions](CONTRIBUTING.md) and the [Contributor License Agreement](CLA.md).

## License

Copyright © 2026 Pei Xianfeng.

The public edition of Pondux is licensed under the [GNU Affero General Public License, version 3 only](LICENSE) (`AGPL-3.0-only`). The AGPL permits commercial use under its terms. A [separate commercial license](COMMERCIAL-LICENSING.md) is available by written agreement. See [third-party references](THIRD_PARTY_NOTICES.md) for the materials cited by the project.
