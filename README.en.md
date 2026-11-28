# Pondux

[简体中文](README.md)

Pondux researches US-listed non-financial companies using SEC EDGAR disclosures. It examines how a business generates cash, evaluates competitive advantages and capital allocation, calculates scenario valuations when the evidence supports them, and keeps local research memo and watchlist history.

The project includes a Python CLI, a Codex research entry, and four research skills. Its research methods draw on the business-owner perspective in Berkshire Hathaway shareholder letters. Pondux is independent of Warren Buffett and Berkshire Hathaway and has no affiliation with or endorsement from either. Research outputs are for informational use. Users are responsible for their investment decisions.

## Installation

| Install in | Use it for |
| --- | --- |
| [Codex Marketplace](#codex-marketplace) | Check evidence, write memos, and update research in a signed-in Codex session |
| [Claude Code Marketplace](#claude-code-marketplace) | Use the four research skills and bundled Python tools |
| [Python CLI](#python-cli) | Run SEC synchronization, screening, valuation, and storage independently |

The release source is the `PeiXF/pondux` GitHub repository. The following commands apply once the repository is published. The Python tools require Python 3.10 or later. [GitHub release repository](https://github.com/PeiXF/pondux)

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

The private Marketplace build includes a default SEC contact. Set `SEC_USER_AGENT` or add a project name and a contact email or URL to the `sec_contact_file` shown by `pondux storage` to supply your own contact. Public builds require one of these settings. The commands below access live SEC data. Run the final two from the root of a downloaded source tree or release snapshot to use the public sample list.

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
