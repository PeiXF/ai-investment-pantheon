# AI Investment Pantheon

English · [简体中文](README.zh-CN.md)

AI Investment Pantheon researches US-listed non-financial companies using SEC EDGAR disclosures. It examines how a business generates cash, evaluates competitive advantages and capital allocation, calculates scenario valuations when the evidence supports them, and keeps local research memo and watchlist history.

The project includes a Python CLI, a Codex research entry, and five research skills. Each great investor is represented by a master skill that leads the research, and shared specialist skills handle moats, financial quality, and valuation. Two masters are available: one follows the business-owner perspective in Berkshire Hathaway shareholder letters, and the other follows Charlie Munger’s published talks and writings. A place is reserved for a future master modeled on Howard Marks. Unless you name a master, the masters sit as an investment committee: each one researches the company independently on the same evidence, and a chair compares their conclusions and disagreements.

AI Investment Pantheon is independent of Warren Buffett, Berkshire Hathaway, and the other investors whose published methods it studies, and has no affiliation with or endorsement from any of them. Research outputs are for informational use. Users are responsible for their investment decisions.

AI Investment Pantheon was formerly named Pondux. Existing users can follow [Migrate from Pondux](#migrate-from-pondux).

## Installation

If you already have AI Investment Pantheon, see [Update to the latest version](#update-to-the-latest-version).

| Install in | Use it for |
| --- | --- |
| [Codex Marketplace](#codex-marketplace) | Check evidence, write memos, and update research in a signed-in Codex session |
| [Claude Code Marketplace](#claude-code-marketplace) | Use the five research skills and bundled Python tools |
| [Python CLI](#python-cli) | Run SEC synchronization, screening, valuation, and storage independently |

The release source is the `PeiXF/ai-investment-pantheon` GitHub repository. The Python tools require Python 3.10 or later. [GitHub release repository](https://github.com/PeiXF/ai-investment-pantheon)

### Codex Marketplace

Run these commands in a Codex CLI that supports Marketplace commands.

```sh
codex plugin marketplace add PeiXF/ai-investment-pantheon --ref main
codex plugin add pantheon@pantheon
```

In Codex in the ChatGPT desktop app, you can also add the marketplace from **Plugins** and install **AI Investment Pantheon**. Availability depends on the client version and workspace settings. [Codex installation, updates, and removal](docs/codex-installation.md)

### Claude Code Marketplace

Run these commands in a terminal. In a new Claude Code session, type `/` to find entries under `pantheon:`.

```sh
claude plugin marketplace add PeiXF/ai-investment-pantheon
claude plugin install pantheon@pantheon
claude plugin list
```

The bundled Python tools synchronize SEC disclosures, screen companies, and calculate valuations. Use a signed-in Codex session to write and save a full research memo. [Claude Code plugin management](https://code.claude.com/docs/en/plugins/install)

### Python CLI

Install from GitHub in a fresh virtual environment. This installation requires Git.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install 'git+https://github.com/PeiXF/ai-investment-pantheon.git'
pantheon doctor
pantheon storage
```

The Python package is named `ai-investment-pantheon` and installs the `pantheon` command. When upgrading from `pondux` or `ai-buffett-agent`, use a fresh virtual environment or uninstall the old package first. The old `pondux` and `buffett` commands are not part of AI Investment Pantheon; use `pantheon` instead. You can also install from the released source or a source snapshot. [Development and local installation](docs/development.md#本地开发)

## Choose your SEC contact

On your first live SEC lookup in AI Investment Pantheon chat, enter your email or select **Continue and change later** to use the maintainer’s shared contact. In an interactive terminal, type your email and press Enter to save it, or press Enter on an empty line to continue. AI Investment Pantheon remembers your choice in the active data directory. When many installations use the default, all of that traffic lists the maintainer as its contact. Your own email identifies your requests to the SEC. All users are subject to the SEC’s fair-access limits. [SEC access guidance](https://www.sec.gov/about/developer-resources)

To change it later, ask AI Investment Pantheon to change your SEC email or run `pantheon sec-contact` in a terminal. `pantheon sec-contact --status` shows the active source without printing the address. Scripts run without a prompt. An existing `SEC_USER_AGENT` overrides the local contact file.

## Update to the latest version

If you installed AI Investment Pantheon from a GitHub marketplace, refresh the marketplace you already use.

### Update the Codex plugin

Open a terminal on the same computer where you installed AI Investment Pantheon. These commands also work for Codex users in the ChatGPT desktop app.

```sh
codex plugin marketplace upgrade pantheon
codex plugin add pantheon@pantheon
codex plugin list --marketplace pantheon --json
```

Check the reported `version` for `pantheon@pantheon`, then start a new Codex chat. If the desktop app still shows the old version, restart it and try again. If your marketplace is pinned to a Git tag or commit, switch its source to the new tag or to `main` first. [Codex update instructions](docs/codex-installation.md#更新和卸载)

### Update the Claude Code plugin

```sh
claude plugin marketplace update pantheon
claude plugin update pantheon@pantheon
```

Restart Claude Code after the update. To enable automatic updates, open `/plugin`, select **AI Investment Pantheon** on the **Marketplaces** tab, and turn on auto-update. Third-party marketplaces have auto-update off by default. [Claude Code update instructions](https://code.claude.com/docs/en/plugins/install#keep-plugins-updated)

### Migrate from Pondux

The plugin and marketplace are now named `pantheon`, so `pondux@pondux` does not update to the new name on its own. Install `pantheon@pantheon`, then remove the old entries. Your research data stays in place.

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

For the Python CLI, uninstall `pondux`, install `ai-investment-pantheon`, and replace `pondux` or `buffett` with `pantheon` in your scripts. `pantheon storage` continues to use `~/.pondux/` until you move the data or set `PANTHEON_DATA_DIR`.

### Other installation methods

- **Workspace-managed installation.** Your workspace admin syncs the GitHub source. To sync immediately, the admin can select AI Investment Pantheon under **Admin → Plugins → Marketplaces** and choose **Sync now**. [Workspace sync instructions](https://learn.chatgpt.com/docs/enterprise/plugin-management#keep-plugins-up-to-date)
- **Local marketplace.** Update the original source directory, then update AI Investment Pantheon from that source. The standalone Codex Skill is no longer provided. If you copied it into your skills folder, delete that copy and install from a marketplace instead. [Local installation and updates](docs/codex-installation.md#更新和卸载)

Research memos are stored in a separate database. Keep using the same data directory after an update. Run `storage` to find its location. [Persistent data and research recovery](docs/usage.md#持久数据与恢复研究)

## Run a research session in Codex

Use `@` in the ChatGPT desktop app or `/skills` in the Codex CLI to select `pantheon`, then ask “Research NVIDIA using SEC filings.” To reuse a memo and sync new disclosures, select the same entry and ask “Update my last NVIDIA memo.” The signed-in Codex session uses your account allowance. Python fetches SEC evidence, validates data, recalculates valuations, and saves the memo. Unless you name a master, the request goes to an investment committee: every master writes its own memo from one shared evidence package without seeing the others, then a chair sets their research status, confidence, strongest counterevidence, and what would change their view side by side and explains where they agree and disagree. Claude Code writes the members’ memos in parallel subagents; Codex writes them one after another in the same chat, so their independence there relies on the order of the steps. To have a single master research, ask “Research NVIDIA the way Charlie Munger would.” On the command line, `committee-prepare` convenes a committee, `codex-prepare --master munger` runs one master, and `pantheon masters` lists the available masters. [Investment committee](docs/usage.md#投资委员会)

| Skill | Role | Purpose |
| --- | --- | --- |
| `buffett-investing` | Master: Warren Buffett | Company research, evidence checks, screening, and investment memos |
| `munger-investing` | Master: Charlie Munger | Circle of competence and the “too hard” pile, inversion, incentives read from proxy statements, and misjudgment checks |
| `business-moat` | Specialist | Competitive advantages, durability, and evidence against the thesis |
| `financial-forensics` | Specialist | Earnings quality, normalized cash, and material obligations |
| `intrinsic-valuation` | Specialist | Discounted cash flow, sensitivity, and margin of safety |

You can save prepared materials and drafts to resume later. Run `codex-validate` to check fields and citations, then `codex-save` to check the evidence version and save. Each conclusion in a memo shows the tier of the evidence it cites: tier 1 for SEC filings and official government data, tier 2 for material the company publishes itself, such as 8-K press releases, and tier 3 for third-party sources. Run `pantheon audit` to summarize memo quality and evidence tiers by master. [Resuming and validating research](docs/usage.md#断点续写与预检)

## Research storage

New installations default to `~/.pantheon/`. Direct runs from the source tree default to `.pantheon/` in that tree. Data saved by Pondux in `~/.pondux/` or by AI Buffett in `~/.ai-buffett/` is still used when the new directory has none. Run `pantheon storage` to see the active path, or use `PANTHEON_DATA_DIR` or `--data-dir` to select a persistent directory. The `PONDUX_*` and `BUFFETT_*` variables remain available for existing configurations. [Upgrading and data directory precedence](docs/usage.md#持久数据与恢复研究)

## Work with live data

The commands below access live SEC data. Run the final two from the root of a downloaded source tree or release snapshot to use the public sample list.

```sh
pantheon resolve NVDA
pantheon sync 1045810
pantheon filings 1045810 --as-of "$(date +%F)"
pantheon screen examples/us-large-cap.csv --as-of "$(date +%F)" --sync-sec --output screening.json --format text
pantheon screen-review screening.json --promotions-template choices.json
```

`screen` computes financial measures from available evidence. `screen-review` records which companies move to deeper research and why. The sample is a snapshot of large US-listed companies as of November 23, 2026. [Batch screening](docs/usage.md#批量筛查) · [Public sample list](examples/us-large-cap.csv)

`monitor` syncs SEC disclosures and queues research tasks. Run `monitor-status` to see the queue. In a signed-in Codex session, use `codex-prepare --job <id>` to take a task. Saving its memo links it to the task. [Monitoring and the research queue](docs/usage.md#定时监测和研究队列)

```sh
pantheon monitor examples/us-large-cap.csv --once
pantheon monitor-status --format text
```

## Repository layout

| Path | Contents |
| --- | --- |
| [pantheon/](pantheon/) | Python runtime shared by every master: evidence, research, financial analysis, screening, monitoring, and storage |
| [pantheon/skill_resources/masters/](pantheon/skill_resources/masters/) | One directory per investment master. `buffett/` and `munger/` hold the `buffett-investing` and `munger-investing` skills; `marks/` is reserved |
| [pantheon/skill_resources/specialists/](pantheon/skill_resources/specialists/) | Specialist skills every master can call: moats, financial forensics, and valuation |
| [examples/](examples/) | Public sample list of large US-listed companies |
| [plugins/pantheon/](plugins/pantheon/) | Shared Codex and Claude Code plugin |
| [tests/](tests/) | Offline tests and synthetic fixtures |
| [docs/](docs/) | Usage, development, and packaging guides |
| [acceptance/](acceptance/) | Blind review tooling, SEC fixture manifests, and synthetic samples |

## Documentation

- [Codex installation guide](docs/codex-installation.md) covers Marketplace installation, updates, and removal.
- [Usage guide](docs/usage.md) covers SEC synchronization, Codex research, valuation, and monitoring.
- [Development guide](docs/development.md) covers tests, clean release builds, and offline installation.
- [Changelog](CHANGELOG.md) covers version history. See the [security policy](SECURITY.md) for private vulnerability reporting.

## Contributing

We welcome bug reports and pull requests. Before merging an external contribution, we ask its rights holder to grant AI Investment Pantheon permission to distribute it under the AGPL and separate commercial terms. The contributor retains copyright. See the [contribution and signing instructions](CONTRIBUTING.md) and the [Contributor License Agreement](CLA.md).

## License

Copyright © 2026 Pei Xianfeng.

The public edition of AI Investment Pantheon is licensed under the [GNU Affero General Public License, version 3 only](LICENSE) (`AGPL-3.0-only`). The AGPL permits commercial use under its terms. A [separate commercial license](COMMERCIAL-LICENSING.md) is available by written agreement. See [third-party references](THIRD_PARTY_NOTICES.md) for the materials cited by the project.
