# Changelog

## Unreleased

## 2.2.0 · 2026-12-03

- Add the evidence review (`evidence-review` 0.1). After a memo passes its preflight and before it is saved, or before the committee chair compares the members, a reviewer that sees only the conclusions and the evidence they cite gives each conclusion one verdict: supported, partly supported, not supported or irrelevant evidence, with a reason and, when it relies on a passage, the sentence quoted word for word. It covers the thesis, the strongest counterevidence, the impact of new disclosures, the findings, the business check and each master's own sections; financial claims and quoted figures stay with the Python checks. New commands: `review-prepare` writes the review materials and a brief for the reviewer, and `review-validate` lets the reviewer check its own JSON without the database. `codex-validate` and `codex-save` take `--review`, and the committee reads `reviews/<member>.json` automatically.
- Tie each review to the evidence, the exact draft and how it was run (`--isolation subagent` for a separate agent, `same-chat` for the chat that wrote the memo). A changed draft makes the review stale, and chair materials go stale when a member's review changes. A conclusion the review does not support lowers the memo to limited evidence, heads its list of gaps and cannot enter the committee's consensus, even through evidence another member also cites. Memos saved without a review say so; their completeness is unchanged. Reports add an evidence review section and the committee table a review column, and `pantheon audit` counts reviewed memos and unsupported conclusions.
- The `pantheon` research entry runs the review on every memo: Claude Code opens a fresh subagent for each review, and Codex reviews in the same chat and reports that its independence rests on the workflow. AGENTS.md, the entry and the READMEs now name the signed-in Codex or Claude Code session, and the READMEs show a version badge.
- Add a synthetic acceptance set of mismatched citations (`acceptance/evidence_review.py`): a reversed direction, the wrong segment, a plan written as done, the wrong period, an added cause, a company claim taken as fact, a counterevidence that is not one and a filing index used as support, plus two controls that must be supported.
- Add `docs/roadmap.md` with the order of the next steps and the decisions taken.
- License the project under MIT, including the Python package and Marketplace plugin distributions. Accept new contributions under the same license and retire the CLA workflow.

## 2.1.0 · 2026-12-01

- Add the investment committee. Without a named master, the `pantheon` research entry convenes every master that supports the research mode; `--members` picks at least two. Python prepares one evidence package for all members, including any extra evidence a member asks for, such as Munger's proxy statements, so the conclusions can be compared. Each member writes its own memo with its own skill and checked sections, without seeing the others: Claude Code runs one subagent per member in parallel, and Codex writes the members one after another in the same chat, where independence rests on the order of the steps. Python then extracts each member's research status, confidence, conclusion, strongest counterevidence and what would change the view, counts the votes, and gives them to a chair, who explains the consensus and the disagreements. The chair cites only evidence the members cited, must record a disagreement whenever the members' statuses differ, and does not issue a status of its own. New commands: `committee-prepare`, `committee-validate`, `committee-chair`, `committee-save` and `committee-show`.
- Save each committee with its member memos in one transaction (database schema 8 adds the `committee` and `committee_member` tables). Member memos use the `committee` backend, so they never join a master's own research chain, monitoring baseline, screening review or `audit` summary. A later committee with the same members takes the previous one as its baseline, and each member compares against its own memo there. Chair materials are tied to the exact member drafts, so a member draft changed afterwards is reported as stale.
- Route requests without overlap. Unnamed company research and investment questions go to the `pantheon` research entry, which convenes the committee; the Buffett and Munger skills now describe themselves as the method to use when the user names that master. Batch screening, watchlists and monitoring jobs keep the single-master flow, with Buffett as the default. The Buffett method moves to 0.4.3 (its trigger phrases no longer claim the generic project name) and the Munger method to 0.1.1 (description only).
- Credit Xianfeng Pei as the author in the Claude Code and Codex plugin manifests and the Claude Code marketplace, and add the homepage and repository links. Codex also shows the developer name and website.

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
