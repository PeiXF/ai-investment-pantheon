<p align="center">
  <img src="assets/pantheon-logo.png" alt="AI Investment Pantheon logo" width="148">
</p>
<h1 align="center">AI Investment Pantheon</h1>
<p align="center"><strong>Many perspectives. One evidence-driven investment process.</strong></p>
<p align="center">An AI investment committee inspired by the published investment methods of Warren Buffett, Charlie Munger, and other great investors.<br>Grounded in SEC filings and reproducible financial analysis.</p>
<p align="center">
  <a href="CHANGELOG.md"><img alt="Version 2.6.1" src="https://img.shields.io/badge/Version-2.6.1-CFA15B"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-142821"></a>
  <a href="#python-cli"><img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-CFA15B"></a>
  <a href="#codex-marketplace"><img alt="Codex" src="https://img.shields.io/badge/Codex-plugin-142821"></a>
  <a href="#claude-code-marketplace"><img alt="Claude Code" src="https://img.shields.io/badge/Claude%20Code-plugin-BB8253"></a>
</p>
<p align="center"><a href="#quick-start"><strong>Quick start</strong></a> · <a href="#investment-committee">Investment committee</a> · <a href="#how-it-works">How it works</a> · <a href="#documentation">Docs</a></p>
<p align="center">English · <a href="README.zh-CN.md">简体中文</a> · <a href="CHANGELOG.md">Changelog</a> · <a href="https://github.com/PeiXF/ai-investment-pantheon/issues">Issues</a></p>

---

## Why Pantheon?

Pantheon researches US-listed non-financial companies. Rather than relying on a single investment persona, it brings distinct investment perspectives together on a shared evidence base, evaluates business quality and capital allocation, and calculates scenario valuations when the evidence supports them.

| Capability | What you get |
| :--- | :--- |
| Investment committee | Independent master memos, a chair's synthesis, and explicit disagreements |
| Evidence-first research | SEC EDGAR disclosures, source citations, evidence tiers and validation |
| Financial analysis | Competitive advantages, earnings quality, normalized cash and obligations |
| Intrinsic valuation | DCF, scenario and sensitivity analysis, margin of safety |
| Persistent research | Local memos, watchlists, batch screening and monitoring queues |

## Quick start

The easiest way is to ask your agent. In a Codex or Claude Code session, say:

```text
Install this plugin: https://github.com/PeiXF/ai-investment-pantheon
```

The agent adds the marketplace and installs `pantheon`, the same as the commands below. Approve the commands when it asks, then start a new session.

To install it yourself, choose your environment. The bundled Python tools require **Python 3.10+**. The CLI installation also requires Git.

| [Codex](#codex-marketplace) | [Claude Code](#claude-code-marketplace) | [Python CLI](#python-cli) |
| :--- | :--- | :--- |
| Interactive research and memos | Master and specialist skills | SEC data, screening and valuation |

### Codex Marketplace

```sh
codex plugin marketplace add PeiXF/ai-investment-pantheon --ref main
codex plugin add pantheon@pantheon
```

Use a Codex CLI supporting Marketplace commands. In the ChatGPT desktop app, installation may also be available through **Plugins**, depending on client and workspace settings. [Detailed installation guide](docs/codex-installation.md)

### Claude Code Marketplace

```sh
claude plugin marketplace add PeiXF/ai-investment-pantheon
claude plugin install pantheon@pantheon
claude plugin list
```

Start a new session and type `/` to find `pantheon:` entries. The bundled Python tools provide SEC synchronization, screening, valuation and memo checks; the signed-in Claude Code session writes and reviews memos, running committee members and evidence reviewers as subagents. [Plugin management](https://code.claude.com/docs/en/plugins/install)

### Python CLI

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install 'git+https://github.com/PeiXF/ai-investment-pantheon.git'
pantheon doctor
pantheon storage
```

[Local development and installation](docs/development.md#本地开发) · [SEC contact setup](#choose-your-sec-contact) · [Update or migrate](#update-to-the-latest-version)

## Try your first research

In the ChatGPT desktop app use `@`, or in Codex CLI use `/skills`, to select `pantheon`. Try these prompts:

```text
Research NVIDIA using SEC filings.
```

```text
Research NVIDIA the way Charlie Munger would.
```

```text
Update my last NVIDIA memo.
```

The first uses the committee by default, the second selects one master, and the third resumes prior research. Reasoning in Codex uses your signed-in account allowance. [Usage guide](docs/usage.md)

## Investment committee

| Investment perspective | Focus | Status |
| :--- | :--- | :--- |
| **Warren Buffett** | Business ownership, cash generation, capital allocation | Available |
| **Charlie Munger** | Circle of competence, inversion, incentives and misjudgment | Available |
| **Howard Marks** | Second-level thinking, risk as permanent loss, asymmetry and the company's own cycle position | Available; joins the default committee when a verified quote is supplied |

The masters draw on published investment methods; they are not the investors themselves. The masters load these shared specialist skills by research mode:

| Skill | Responsibility |
| :--- | :--- |
| [`business-moat`](pantheon/skill_resources/specialists/) | Durability of competitive advantages and counterevidence |
| [`financial-forensics`](pantheon/skill_resources/specialists/) | Earnings quality, normalized cash and obligations |
| [`intrinsic-valuation`](pantheon/skill_resources/specialists/) | DCF, sensitivity and margin of safety |
| [`market-expectations`](pantheon/skill_resources/specialists/) | What the price implies, against past growth and the growth range |
| [`growth-runway`](pantheon/skill_resources/specialists/) | Where growth comes from, returns on reinvestment and three growth cases for valuation |

[Master skills](pantheon/skill_resources/masters/) · [Committee workflow](docs/usage.md#投资委员会)

## How it works

```mermaid
flowchart TD
    A[Research request] --> B[Shared SEC evidence]
    B --> C[Buffett master]
    B --> D[Munger master]
    B --> M[Marks master]
    C --> R[Evidence review]
    D --> R
    M --> R
    R --> E[Chair synthesis]
    E --> F[Validated research memo]
    F --> G[Local research history]
```

Without a named master, the committee compares independent memos, confidence, strongest counterevidence and conditions that would change each conclusion. Claude Code uses parallel subagents; Codex runs the masters sequentially in one chat, relying on workflow order for independence. Before the chair compares them, a separate reviewer checks every conclusion against the evidence it cites; unsupported conclusions lower the memo's completeness and stay out of the consensus. Python fetches evidence, validates data, recalculates valuations and saves research. Conclusions cite evidence tiers: official filings and government data, company publications, or third-party sources.

[Resume and validate research](docs/usage.md#断点续写与预检) · [Persistent research storage](docs/usage.md#持久数据与恢复研究)

## Documentation

| Guide | Purpose |
| :--- | :--- |
| [Installation](docs/codex-installation.md) | Codex setup, updates and removal |
| [Usage](docs/usage.md) | Research, valuation, storage, screening and monitoring |
| [Development](docs/development.md) | Tests, local setup, clean release builds and offline installation |
| [Changelog](CHANGELOG.md) | Release history |
| [Security](SECURITY.md) | Private vulnerability reporting |
| [Contributing](CONTRIBUTING.md) | Contribution process and CLA |

### Choose your SEC contact

On first live SEC access, enter your email or continue with the maintainer's shared contact. Your choice is saved in the active data directory. Using your own email identifies your requests to the SEC; all users must comply with fair-access limits. In a terminal, press Enter on an empty prompt to continue with the shared contact. Noninteractive scripts continue without prompting. `SEC_USER_AGENT` overrides the local contact file.

```sh
pantheon sec-contact
pantheon sec-contact --status
```

[SEC access guidance](https://www.sec.gov/about/developer-resources)

### Update to the latest version

In a Codex or Claude Code session, you can also just say:

```text
Update the pantheon plugin to the latest version.
```

<details>
<summary><strong>Codex update commands</strong></summary>

```sh
codex plugin marketplace upgrade pantheon
codex plugin add pantheon@pantheon
codex plugin list --marketplace pantheon --json
```

Check the version and start a new chat. Restart the desktop app if needed. If pinned to a tag or commit, first switch to the new tag or `main`.

</details>

<details>
<summary><strong>Claude Code update commands</strong></summary>

```sh
claude plugin marketplace update pantheon
claude plugin update pantheon@pantheon
```

Restart Claude Code. Automatic updates can be enabled in `/plugin` under **Marketplaces**; third-party marketplaces default to off.

</details>

[Codex updates and removal](docs/codex-installation.md#更新和卸载) · [Claude Code updates](https://code.claude.com/docs/en/plugins/install#keep-plugins-updated)

For workspace-managed installation, ask your admin to sync the marketplace; local marketplace users should update their original source directory. The old standalone Codex Skill should be removed. Keep your existing data directory when updating.

### Migrate from Pondux

<details>
<summary><strong>Migration commands for existing users</strong></summary>

The plugin and marketplace have been renamed to `pantheon`; `pondux@pondux` will not automatically update to the new name.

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

For the CLI, use a fresh virtual environment or uninstall the old package (`pondux` or `ai-buffett-agent`) before installing the new one. Replace old `pondux` or `buffett` commands with `pantheon`.

</details>

New installs use `~/.pantheon/` (source-tree runs use `.pantheon/`). If the new directory has no data, existing `~/.pondux/` or `~/.ai-buffett/` data can be reused. Run `pantheon storage` to confirm your path, or select one using `PANTHEON_DATA_DIR` or `--data-dir`. Legacy `PONDUX_*` and `BUFFETT_*` variables remain supported. [Data recovery](docs/usage.md#持久数据与恢复研究)

<details>
<summary><strong>Advanced CLI examples: live SEC data, screening and monitoring</strong></summary>

```sh
pantheon resolve NVDA
pantheon sync 1045810
pantheon filings 1045810 --as-of "$(date +%F)"
pantheon masters
pantheon audit
```

Run the following from the root of a source checkout or release snapshot:

```sh
pantheon screen examples/us-large-cap.csv --as-of "$(date +%F)" --sync-sec --output screening.json --format text
pantheon screen-review screening.json --promotions-template choices.json
pantheon monitor examples/us-large-cap.csv --once
pantheon monitor-status --format text
```

The [sample list](examples/us-large-cap.csv) is a snapshot from November 23, 2026. `committee-prepare` convenes a committee; `codex-prepare --master munger` selects one master; `codex-prepare --job <id>` accepts a queued task. `codex-validate` checks fields and citations; `codex-save` checks the evidence version before saving.

[Batch screening](docs/usage.md#批量筛查) · [Monitoring queue](docs/usage.md#定时监测和研究队列)

</details>

<details>
<summary><strong>Repository layout</strong></summary>

| Path | Contents |
| :--- | :--- |
| [pantheon/](pantheon/) | Shared Python runtime |
| [pantheon/skill_resources/masters/](pantheon/skill_resources/masters/) | Buffett, Munger and Marks master skills |
| [pantheon/skill_resources/specialists/](pantheon/skill_resources/specialists/) | Shared specialist skills |
| [plugins/pantheon/](plugins/pantheon/) | Codex and Claude Code plugin |
| [examples/](examples/) | Public sample list |
| [tests/](tests/) | Offline tests and synthetic fixtures |
| [acceptance/](acceptance/) | Blind review tooling and fixture manifests |
| [docs/](docs/) | Guides |

</details>

## Contributing and license

Bug reports and pull requests are welcome. See the [contribution guide](CONTRIBUTING.md) for how to submit changes under the MIT License.

Copyright © 2026 Pei Xianfeng. This version is available under the [MIT License](LICENSE). Earlier releases retain the licenses included with those releases. See the [third-party notices](THIRD_PARTY_NOTICES.md).

> AI Investment Pantheon is independent of the investors and organizations whose published methods it studies. It is not affiliated with or endorsed by them. Outputs are informational, not personalized investment advice. Users are responsible for their investment decisions.
