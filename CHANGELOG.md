# Changelog

## [2.0.0](https://github.com/PeiXF/ai-investment-pantheon/releases/tag/v2.0.0) · 2026-12-01

- Rename the project from Pondux to AI Investment Pantheon. The Python package is now `ai-investment-pantheon`, the CLI and Python module are `pantheon`, the plugin is `pantheon@pantheon`, and the repository is `PeiXF/ai-investment-pantheon`. The `pondux` and `buffett` commands and `python -m pondux` and `python -m buffett` are removed; use `pantheon` instead. The `PONDUX_*` and `BUFFETT_*` variables and data in `~/.pondux/` keep working. New installations store data in `~/.pantheon/`.
- Organize research methods for multiple investment masters. Master skills live under `pantheon/skill_resources/masters/<master>/`, starting with `buffett/`, and the shared specialist skills live under `specialists/`. Reserve a directory for Howard Marks. The plugin layout is unchanged apart from the new name.
- Make research master-aware. `pantheon/masters.py` registers each master's skill, supported modes and master-specific draft sections; the evidence pipeline, the core draft fields and the specialist skills are shared. Memo chains, baselines and monitoring jobs are kept per master (database schema 7 adds a `master` column, and existing research is recorded as Buffett's). Research commands accept `--master`, `pantheon masters` lists the registered masters, and memos show their master. Buffett's prompts, method resources, draft fields and memo layout are unchanged apart from the new master label.
- Add the Charlie Munger master (`munger-investing` 0.1, `--master munger`). It sorts companies into yes, no and too hard, checks permanent-loss paths by inversion and the incentives of management and other key parties, and runs a misjudgment self-check before concluding. Its memos add two checked sections, `inversion` and `incentives`. Principles cite Munger’s talks in *Poor Charlie’s Almanack* and his 2014 Berkshire letter, with search phrases for verification.
- Read definitive proxy statements for the masters that ask for them. SEC sync now records DEF 14A filings, and a master can declare extra evidence per research mode. The Munger master collects the newest proxy statement in `financial` and `full` research and cites its passages on performance metrics, annual and long-term incentives, ownership and clawback rules, and related-person transactions in `incentives`. `filing-text --master munger` fetches it ahead of time. Buffett's evidence is unchanged.
- Grade evidence in three tiers and audit every memo. Tier 1 is SEC filings and official government data, including figures computed from them; tier 2 is material the company publishes itself, such as 8-K press releases; tier 3 is third-party data and must record its license. Memos store an `evidence_audit`, mark the tiers behind each conclusion, and count as partial when the core thesis rests only on tier 2. `pantheon audit` summarizes memo quality and evidence tiers by master. The Buffett method moves to 0.4.2 to state the tier rule.
- Grade blind review pairs by master. The rubric comes from the master registry: the business mechanism, the strongest counterevidence and the action for every master, plus one criterion and one `unsupported_<section>` critical error per master section (owner earnings for Buffett; inversion and incentives for Munger). The pass mark scales with the number of criteria, packets show the rubric, archived pairs must share one master and include capital checks and evidence tiers, and memos render each master's own sections for reviewers. Buffett pairs are graded exactly as before.
- Remove the standalone Codex Skill (`skills/pondux/`) and its builder. Install through the Codex or Claude Code marketplace; the plugin ships the same `pantheon` research entry.
- Add GitHub issue forms and a private vulnerability reporting policy.

## 1.0.3 · 2026-11-30

Available from `main` without a tagged GitHub release.

- On the first live SEC lookup, interactive users can save their own contact email or continue with the shared Pondux contact. Noninteractive runs continue without prompting, and `SEC_USER_AGENT` still takes precedence.
- Add `pondux sec-contact` to change the contact and `pondux sec-contact --status` to show the active source without printing the address.
- Make English the default README and keep a linked Simplified Chinese edition.
- Add the contributor guide, Pondux CLA v1.0 and the automated signature check. [PR #3](https://github.com/PeiXF/pondux/pull/3)

## [1.0.2](https://github.com/PeiXF/pondux/releases/tag/v1.0.2) · 2026-11-28

- Publish Pondux under GNU AGPL v3 only and document the separate commercial licensing option and third-party notices. Include the licensing documents in the release packages and plugin bundles. [PR #2](https://github.com/PeiXF/pondux/pull/2)
- Document updates for Codex, Claude Code, managed workspaces and standalone skills, including how to verify the installed version and preserve local research data. [PR #1](https://github.com/PeiXF/pondux/pull/1)

## 1.0.1 · 2026-11-28

- Add a default SEC contact while keeping support for a custom contact. [Source commit](https://github.com/PeiXF/pondux/commit/229d875)

## 1.0.0 · 2026-11-27

- Add the initial Pondux source for SEC EDGAR research, screening, valuation and monitoring, with local research storage and installation through the CLI, Codex and Claude Code. [Source commit](https://github.com/PeiXF/pondux/commit/2fb3f18)
