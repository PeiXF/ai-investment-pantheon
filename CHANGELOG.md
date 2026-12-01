# Changelog

## Unreleased

- Rename the project from Pondux to AI Investment Pantheon. The Python package is now `ai-investment-pantheon`, the CLI and Python module are `pantheon`, the plugin is `pantheon@pantheon`, and the repository is `PeiXF/ai-investment-pantheon`. The `pondux` and `buffett` commands, `python -m pondux`, `python -m buffett`, the `PONDUX_*` and `BUFFETT_*` variables, and data in `~/.pondux/` keep working. New installations store data in `~/.pantheon/`.
- Organize research methods for multiple investment masters. Master skills live under `pantheon/skill_resources/masters/<master>/`, starting with `buffett/`, and the shared specialist skills live under `specialists/`. Reserve directories for Charlie Munger, Philip Fisher, Benjamin Graham, Peter Lynch, and Howard Marks. Plugin and standalone skill layouts are unchanged apart from the new name.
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
